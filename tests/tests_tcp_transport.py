# MIT License
#
# Copyright (c) [2026] [Ashwin Natarajan]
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

"""TcpTransport, the replay server's receiver, on a real loopback socket."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import asyncio
import struct

import allure
import pytest

from lib.socket_receiver.tcp_receiver import TcpTransport

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

pytestmark = [pytest.mark.serial, allure.epic("Telemetry manager"), allure.feature("TCP transport")]

# ------------------------- TESTS --------------------------------------------------------------------------------------

def _frame(message: bytes) -> bytes:
    return struct.pack("!I", len(message)) + message

def _make_transport() -> tuple:
    transport = TcpTransport(port=0, bind_ip="127.0.0.1")
    return transport, transport.m_socket.getsockname()[1]

@allure.story("Connection handling")
@allure.title("A second client is served while the first keeps streaming")
async def test_second_client_is_served_during_a_continuous_stream() -> None:
    """One client sends packets without pause, then a second client sends a single packet, as when the action code
    injector runs during a replay.

    Expected: the second client's packet arrives while the first is still streaming."""
    transport, port = _make_transport()
    streaming, injected = asyncio.Event(), asyncio.Event()

    @transport.on_packet
    async def _on_packet(message: bytes) -> None:
        (injected if message == b"inject" else streaming).set()

    async def _flood(writer: asyncio.StreamWriter) -> None:
        while True:
            writer.write(_frame(b"replay") * 1000)
            await writer.drain()

    run_task = asyncio.create_task(transport.run())
    _, replay_writer = await asyncio.open_connection("127.0.0.1", port)
    flood_task = asyncio.create_task(_flood(replay_writer))
    try:
        await asyncio.wait_for(streaming.wait(), timeout=5)
        _, inject_writer = await asyncio.open_connection("127.0.0.1", port)
        inject_writer.write(_frame(b"inject"))
        await asyncio.wait_for(injected.wait(), timeout=5)
        assert not flood_task.done()
        inject_writer.close()
    finally:
        flood_task.cancel()
        replay_writer.close()
        await transport.close()
        await asyncio.gather(flood_task, run_task, return_exceptions=True)

@allure.story("Connection handling")
@allure.title("Callbacks from two clients never overlap")
async def test_callbacks_from_two_clients_do_not_overlap() -> None:
    """Two clients send packets to a callback that yields while running.

    Expected: every packet is delivered, with at most one callback running at any time."""
    transport, port = _make_transport()
    active, peak, count = 0, 0, 0
    done = asyncio.Event()

    @transport.on_packet
    async def _on_packet(_message: bytes) -> None:
        nonlocal active, peak, count
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.001)
        active -= 1
        count += 1
        if count == 20:
            done.set()

    run_task = asyncio.create_task(transport.run())
    try:
        writers = [(await asyncio.open_connection("127.0.0.1", port))[1] for _ in range(2)]
        for writer in writers:
            writer.write(_frame(b"x") * 10)
        await asyncio.wait_for(done.wait(), timeout=5)
        assert peak == 1
        for writer in writers:
            writer.close()
    finally:
        await transport.close()
        await asyncio.gather(run_task, return_exceptions=True)

@allure.story("Shutdown")
@allure.title("close() ends run() and disconnects every client")
async def test_close_disconnects_every_client() -> None:
    """Two clients are connected and have each delivered a packet when the transport is closed.

    Expected: run() returns and both clients see the connection end."""
    transport, port = _make_transport()
    received: asyncio.Queue = asyncio.Queue()
    transport.on_packet(received.put)

    run_task = asyncio.create_task(transport.run())
    clients = [await asyncio.open_connection("127.0.0.1", port) for _ in range(2)]
    for _, writer in clients:
        writer.write(_frame(b"x"))
        await asyncio.wait_for(received.get(), timeout=5)

    await transport.close()
    await asyncio.wait_for(run_task, timeout=5)
    for reader, writer in clients:
        try:
            assert await asyncio.wait_for(reader.read(), timeout=5) == b""
        except ConnectionResetError:
            pass
        writer.close()

@allure.story("Error handling")
@allure.title("A callback exception is raised from run()")
async def test_callback_exception_is_raised_from_run() -> None:
    """The packet callback raises.

    Expected: run() raises that exception instead of swallowing it in the connection's task."""
    transport, port = _make_transport()

    @transport.on_packet
    async def _on_packet(_message: bytes) -> None:
        raise ValueError("boom")

    run_task = asyncio.create_task(transport.run())
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(_frame(b"x"))
    with pytest.raises(ValueError, match="boom"):
        await asyncio.wait_for(run_task, timeout=5)
    writer.close()
