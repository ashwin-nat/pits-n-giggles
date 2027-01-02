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
import time
from typing import Any, Awaitable, Callable, Optional

import zmq
import zmq.asyncio
import logging

from ._errors import reserved_slot_error

# -------------------------------------- TYPES -------------------------------------------------------------------------

RouteCallback = Callable[[dict], Awaitable[dict[str, Any]]]
ShutdownCallback = Callable[[dict], Awaitable[dict[str, Any]]]
GetStatsCallback = Callable[[dict], Awaitable[dict[str, Any]]]
ShutdownCheckCallback = Callable[[dict], Awaitable[dict[str, Any]]]
HeartbeatCallback = Callable[[int], Awaitable[None]]

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class IpcServerAsync:
    """
    Asynchronous ZeroMQ REP socket server.
    Used by child process to handle requests using asyncio.
    Can be run as a background asyncio task.
    Includes optional heartbeat monitoring.
    """

    def __init__(self, port: int | None = None, name: str = "IpcChildAsync",
             max_missed_heartbeats: int = 3, heartbeat_timeout: float = 5.0,
             logger: Optional[logging.Logger] = None):
        """
        :param port: Port to bind to.
        :param name: Name for logging purposes.
        :param max_missed_heartbeats: Number of consecutive missed heartbeats before calling callback.
        :param heartbeat_timeout: Time in seconds to wait for heartbeat before considering it missed.
        :param logger: Logger to use.
        """
        self.name = name
        self.endpoint = f"tcp://127.0.0.1:{port}"
        self.ctx = zmq.asyncio.Context()
        self.sock = self.ctx.socket(zmq.REP)

        # ------------------------------------------------------------------
        # 1. Bind to OS-assigned port when port is None
        # ------------------------------------------------------------------
        if port is None:
            self.sock.bind("tcp://127.0.0.1:*")
            endpoint = self.sock.getsockopt(zmq.LAST_ENDPOINT).decode()
            # endpoint looks like: "tcp://127.0.0.1:52431"
            self.endpoint = endpoint
            self.port = int(endpoint.rsplit(":", 1)[1])
        else:
            self.endpoint = f"tcp://127.0.0.1:{port}"
            self.port = port
            self.sock.bind(self.endpoint)

        self._running = False
        self._shutdown_callback: Optional[ShutdownCallback] = None
        self._get_stats_callback: Optional[GetStatsCallback] = None
        self._shutdown_check_callback: Optional[ShutdownCheckCallback] = None
        self._route_handlers: dict[str, RouteCallback] = {}

        # Heartbeat monitoring (only active if callback is registered)
        self.max_missed_heartbeats = max_missed_heartbeats
        self.heartbeat_timeout = heartbeat_timeout
        self._last_heartbeat = None
        self._missed_heartbeats = 0
        self._heartbeat_missed_callback: HeartbeatCallback = self._def_heartbeat_missed_callback
        self._heartbeat_task = None

        if logger is None:
            logger = logging.getLogger(f"{__name__}")
            logger.addHandler(logging.NullHandler())
            logger.propagate = False
        self.logger = logger

    def register_shutdown_callback(self, callback: ShutdownCallback):
        """
        Registers an async callback to be called before shutdown.
        Callback must return a dict with 'status' and 'message' keys.
        """
        if self._shutdown_callback is not None:
            raise reserved_slot_error(
                self.name, "shutdown", "the parent's shutdown handshake",
                "implement on_shutdown(reason) on your subsystem - the base calls it during "
                "teardown, before it closes the IPC sockets.")
        self._shutdown_callback = callback

    def register_get_stats_callback(self, callback: GetStatsCallback):
        """
        Registers an async callback to be called on get-stats command.
        Callback receives args dict and must return a stats dict.
        """
        if self._get_stats_callback is not None:
            raise reserved_slot_error(
                self.name, "get-stats", "the parent's stats request",
                "implement collect_stats() on your subsystem - the base wraps whatever it "
                "returns in the response envelope the launcher expects.")
        self._get_stats_callback = callback

    def register_shutdown_check_callback(self, callback: ShutdownCheckCallback):
        """
        Registers an async callback that says whether a shutdown now would lose anything.
        Callback receives the args dict ('reason') and must return a dict with 'status' and 'blockers'.
        Without one, the server replies that it is safe.
        """
        if self._shutdown_check_callback is not None:
            raise reserved_slot_error(
                self.name, "shutdown-check", "the parent's question before a shutdown",
                "override get_shutdown_blockers(reason) on your subsystem - the base wraps whatever it "
                "returns in the response envelope the launcher expects.")
        self._shutdown_check_callback = callback

    def register_heartbeat_missed_callback(self, callback: HeartbeatCallback):
        """
        Registers an async callback to be called when max consecutive heartbeats are missed.
        Callback receives the number of missed heartbeats.
        Registering this callback automatically enables heartbeat monitoring.
        """
        # Unlike the other two, this slot starts out holding a default rather than None, so
        # "already registered" means "no longer the default". Compared by equality, not
        # identity: self._def_heartbeat_missed_callback is a bound method, and attribute access
        # builds a fresh object every time, so `is not` would always be True.
        if self._heartbeat_missed_callback != self._def_heartbeat_missed_callback:
            raise reserved_slot_error(
                self.name, "heartbeat-missed", "the parent's liveness check",
                "override handle_heartbeat_missed(count) on your subsystem - the base's "
                "default already logs and exits with PNG_LOST_CONN_TO_PARENT.")
        self._heartbeat_missed_callback = callback

    # -------------------------------------- ROUTING API ----------------------------------------------------------------

    def on(self, cmd_name: str) -> Callable[[RouteCallback], RouteCallback]:
        if not cmd_name:
            raise ValueError("cmd_name cannot be empty")

        def decorator(func: RouteCallback) -> RouteCallback:
            self._route_handlers[cmd_name] = func
            return func

        return decorator

    def on_shutdown(self, func: ShutdownCallback) -> ShutdownCallback:
        self.register_shutdown_callback(func)
        return func

    def on_get_stats(self, func: GetStatsCallback) -> GetStatsCallback:
        self.register_get_stats_callback(func)
        return func

    def on_shutdown_check(self, func: ShutdownCheckCallback) -> ShutdownCheckCallback:
        self.register_shutdown_check_callback(func)
        return func

    def on_heartbeat_missed(self, func: HeartbeatCallback) -> HeartbeatCallback:
        self.register_heartbeat_missed_callback(func)
        return func

    @property
    def is_running(self) -> bool:
        return self._running

    async def _heartbeat_monitor(self) -> None:
        """
        Background task that monitors heartbeats.
        Only runs if a heartbeat callback is registered.
        """
        while self._running:
            try:
                await asyncio.sleep(self.heartbeat_timeout)
            except asyncio.CancelledError:
                break
            except Exception as e: # pylint: disable=broad-exception-caught
                self.logger.exception("%s: Error in heartbeat monitor. %s", self.name, e)
                break

            if not self._running:
                break

            # Check if we've received our first heartbeat
            if self._last_heartbeat is None:
                continue

            # Check if heartbeat is overdue
            current_time = time.time()
            time_since_last = current_time - self._last_heartbeat
            if time_since_last > self.heartbeat_timeout:
                self._missed_heartbeats += 1
                self.logger.debug("%s: Missed heartbeat. count: %d", self.name, self._missed_heartbeats)

                # Check if we've missed too many consecutive heartbeats
                if self._missed_heartbeats >= self.max_missed_heartbeats:
                    try:
                        await self._heartbeat_missed_callback(self._missed_heartbeats)
                        break
                    except Exception as e: # pylint: disable=broad-exception-caught
                        self.logger.exception("%s: Error in heartbeat missed callback. %s", self.name, e)

    def _handle_heartbeat(self) -> dict:
        """
        Handles incoming heartbeat and resets missed counter.
        """
        self._last_heartbeat = time.time()
        self._missed_heartbeats = 0
        return {"status": "success", "reply": "__heartbeat_ack__", "source": self.name}

    async def _dispatch_request(self, msg: dict) -> dict[str, Any]:
        cmd = msg.get("cmd")
        if not cmd:
            return {"status": "error", "message": "Missing command name"}

        handler = self._route_handlers.get(cmd)
        if not handler:
            return {"status": "error", "message": f"Unknown command: {cmd}"}

        args = msg.get("args", {})
        return await handler(args)

    async def run(
        self,
        handler_fn: Optional[Callable[[dict], Awaitable[dict[str, Any]]]] = None,
        timeout: Optional[int] = None,
    ) -> None:
        """
        Starts the async request loop.
        If handler_fn is provided, calls handler_fn(msg) for each request.
        Otherwise uses decorator-registered route handlers via `on`.
        Stops if a 'quit' command is received.
        :param handler_fn: Optional function/coroutine function to handle commands
        :param timeout: Optional timeout for recv in seconds
        """
        self._running = True

        # Start heartbeat monitoring only if callback is registered
        self._last_heartbeat = time.time()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_monitor())

        try:
            while self._running:
                # 1) receive with optional timeout
                try:
                    if timeout:
                        msg = await asyncio.wait_for(self.sock.recv_json(), timeout)
                    else:
                        msg = await self.sock.recv_json()
                except asyncio.TimeoutError:
                    self.logger.warning("%s: Timeout waiting for request", self.name)
                    continue  # go back and recv again

                cmd = msg.get("cmd")

                # 2) dispatch + error handling
                try:
                    if cmd == "__terminate__":
                        break

                    if cmd == "__heartbeat__":
                        response = self._handle_heartbeat()

                    elif cmd == "__ping__":
                        response = {"reply": "__pong__", "source": self.name}

                    elif cmd == "__shutdown__":
                        if self._shutdown_callback:
                            response = await self._shutdown_callback(msg.get("args", {}))
                        else:
                            response = {
                                "status": "success",
                                "message": "default shutdown complete",
                            }
                        self._running = False

                    elif cmd == "__get_stats__":
                        if self._get_stats_callback:
                            response = await self._get_stats_callback(msg.get("args", {}))
                        else:
                            response = {"status": "success", "stats": {}}

                    elif cmd == "__shutdown_check__":
                        if self._shutdown_check_callback:
                            response = await self._shutdown_check_callback(msg.get("args", {}))
                        else:
                            response = {"status": "success", "blockers": []}

                    else:
                        if handler_fn is not None:
                            response = await handler_fn(msg)
                        else:
                            response = await self._dispatch_request(msg)

                except Exception as e: # pylint: disable=broad-except
                    response = {
                        "status" : "error",
                        "message": str(e)
                    }

                # 3) always send back one JSON
                await self.sock.send_json(response)

        finally:
            # Clean up heartbeat monitoring
            if self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
                try:
                    await self._heartbeat_task
                except asyncio.CancelledError:
                    pass

            self.close()
            self._running = False

    async def _def_heartbeat_missed_callback(self, _missed_heartbeats: int) -> None:
        """Default heartbeat missed callback. no-op"""
        return

    def close(self) -> None:
        """Closes the socket."""
        self.logger.debug("%s closing", self.name)
        self._running = False
        self.sock.close()
        self.ctx.term()
