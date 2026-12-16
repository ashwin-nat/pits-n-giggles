# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import asyncio
import socket
import struct
from typing import Awaitable, Callable, Optional, Set

from .base_receiver import TelemetryTransport

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class TcpTransport(TelemetryTransport):
    """TCP server transport that serves any number of connections, delivering one packet at a time.

    Attributes:
        m_buffer_size (int): The buffer size being used.
        m_port (int): The TCP port that this server is bound to.
        m_bind_ip (str): The IP address this TCP server is bound to.
        m_socket (socket.socket): The socket object handle associated with this server.
    """

    def __init__(self, port: int, bind_ip: str, buffer_size: int = 16384) -> None:
        """
        Args:
            port (int): The port number to initialise this server to.
            bind_ip (str): The IP address this server must be bound to.
            buffer_size (int, optional): The buffer size to be specified. Defaults to 16 kb.
        """
        self.m_buffer_size = buffer_size
        self.m_port = port
        self.m_bind_ip = bind_ip

        self.m_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.m_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.m_socket.bind((self.m_bind_ip, self.m_port))
        self.m_socket.listen(1)
        self.m_socket.setblocking(False)

        self._server: Optional[asyncio.AbstractServer] = None
        self._connections: Set[asyncio.Task] = set()
        self._callback_lock = asyncio.Lock()
        self._stopped: Optional[asyncio.Future] = None
        self._callback: Optional[Callable[[bytes], Awaitable[None]]] = None
        self._closed = False

    def on_packet(self, callback: Callable[[bytes], Awaitable[None]]) -> Callable[[bytes], Awaitable[None]]:
        """Decorator to register the packet callback."""
        self._callback = callback
        return callback

    async def run(self) -> None:
        """Run until close() is called, delivering packets to the registered callback.

        An exception raised by the callback ends the run and is raised from here.
        """
        if self._callback is None:
            raise RuntimeError(
                "TcpTransport.run() called before a packet callback was registered. "
                "Use `on_packet` to register an async callback before calling `run`."
            )
        if self._closed:
            return
        self._stopped = asyncio.get_running_loop().create_future()
        try:
            self._server = await asyncio.start_server(self._on_connect, sock=self.m_socket)
            await self._stopped
        finally:
            await self.close()

    def _on_connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Start the read loop for a new connection, keeping its task so close() can cancel it."""
        task = asyncio.create_task(self._read_packets(reader, writer))
        self._connections.add(task)
        task.add_done_callback(self._connections.discard)

    async def _read_packets(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Deliver one connection's length-prefixed packets until it ends."""
        try:
            while True:
                length_bytes = await reader.readexactly(4)
                message_length = struct.unpack('!I', length_bytes)[0]
                message = await reader.readexactly(message_length)
                # The callback is not reentrant, so connections take turns (the lock is FIFO)
                async with self._callback_lock:
                    await self._callback(message)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as e: # pylint: disable=broad-exception-caught
            if not self._stopped.done():
                self._stopped.set_exception(e)
        finally:
            writer.close()

    async def close(self) -> None:
        """Close the transport and every active connection, causing run() to return."""
        self._closed = True
        if self._stopped and not self._stopped.done():
            self._stopped.set_result(None)
        if self._server:
            self._server.close()
            self._server = None
        if self.m_socket:
            self.m_socket.close()
            self.m_socket = None
        connections = list(self._connections)
        for task in connections:
            task.cancel()
        await asyncio.gather(*connections, return_exceptions=True)

    def get_stats(self) -> dict:
        return {}
