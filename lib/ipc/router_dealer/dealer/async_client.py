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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import asyncio
import itertools
from typing import Callable, Dict, Optional

import msgspec
import zmq
import zmq.asyncio

from lib.event_counter import EventCounter
from lib.logger import PngLogger, get_null_logger

from ._wire import _NO_REPLY, _REPLY_REQUIRED, ACK_SENTINEL

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class IpcDealerAsync:
    """
    Async ZeroMQ DEALER client — bidirectional.

    Connects to an IpcRouter with a fixed ZMQ identity. ZMQ handles TCP
    reconnection internally — no reconnect loop is needed.

    Outbound modes:

    **Fire-and-forget** — send and return immediately::

        await dealer.fire("hud", "udp-action", {"code": 3})

    **Request-response** — send and await reply::

        stats = await dealer.request("hud", "get-stats", {})

    Inbound (optional): register handlers via ``route(topic)``.

    ``start()`` is the blocking receive loop. The caller is responsible for
    scheduling it as a task::

        task = asyncio.create_task(dealer.start(), name="Dealer Recv")

    ``start()`` must be called (and its task scheduled) before ``request()`` or
    any inbound routing will work.

    Notes:
      - Multiple ``request()`` calls may be in flight concurrently — each gets its
        own correlation ID and is matched to its reply independently.
      - Async handlers should be ``async def``; sync handlers must be fast —
        anything that blocks stalls the recv loop.
      - Every handler **must** accept exactly two positional arguments:
        ``(data: dict, sender: str)``, where ``sender`` is the ZMQ identity
        string of the peer that sent the message.

    Usage::

        dealer = IpcDealerAsync(port=53836, identity="backend")

        @dealer.route("ping")
        async def on_ping(data: dict, sender: str) -> dict:
            return {"status": "ok", "echo": data, "from": sender}

        task = asyncio.create_task(dealer.start(), name="Dealer Recv")

        await dealer.fire("hud", "udp-action", {"code": 3})
        stats = await dealer.request("hud", "get-stats", {})

        await dealer.close()
    """

    ACK_TIMEOUT = 2.0  # seconds to wait for a reply before giving up

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: Optional[int] = None,
        identity: str = "",
        logger: Optional[PngLogger] = None,
    ):
        assert port is not None
        assert identity

        self.host = host
        self.port = port
        self.identity = identity

        self.logger: PngLogger = logger if logger is not None else get_null_logger()

        self._ctx = zmq.asyncio.Context()
        self.socket: Optional[zmq.asyncio.Socket] = None
        # Guards every socket.send_multipart() call (outbound request()/fire(),
        # and inbound-triggered _send_reply()/_send_ack() from the recv loop).
        # These run as independently scheduled coroutines on the same event loop;
        # send_multipart() awaits between frames, so without this lock two
        # concurrent sends can interleave frames of separate messages on the wire.
        self._send_lock = asyncio.Lock()
        self.stats = EventCounter()

        self._routes: Dict[str, Callable[[dict, str], object]] = {}
        self._pending_replies: Dict[bytes, asyncio.Future] = {}
        self._recv_task: Optional[asyncio.Task] = None
        # Monotonic per-instance counter for req_id — only needs to be unique among
        # this dealer's own in-flight requests, not globally.
        self._req_counter = itertools.count(1)

        self._connect()

    # ---------------------------------------------------------
    # Socket setup — ZMQ handles reconnection internally
    # ---------------------------------------------------------
    def _connect(self) -> None:
        if self.socket:
            try:
                self.socket.close(linger=0)
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        self.socket = self._ctx.socket(zmq.DEALER)
        self.socket.setsockopt(zmq.LINGER, 0)
        self.socket.setsockopt(zmq.IDENTITY, self.identity.encode())
        endpoint = f"tcp://{self.host}:{self.port}"
        self.socket.connect(endpoint)
        self.logger.debug("IpcDealerAsync [%s] connected to %s", self.identity, endpoint)

    # ---------------------------------------------------------
    # Inbound routing
    # ---------------------------------------------------------
    def route(self, topic: str):
        """Decorator to register a handler for a topic string.

        The decorated function must accept two positional arguments:
        ``(data: dict, sender: str)`` where ``sender`` is the ZMQ identity of
        the message origin.
        """
        def decorator(func: Callable[[dict, str], object]):
            self._routes[topic] = func
            return func
        return decorator

    async def start(self) -> None:
        """
        Blocking receive loop. The caller is responsible for scheduling this
        as a task::

            task = asyncio.create_task(dealer.start(), name="Dealer Recv")

        Must be called before ``request()`` or any inbound routing will work.

        Single reader for the DEALER socket. Demuxes by frame count:
          - 2 frames → ack (fire() receipt) if the sentinel matches
          - 3 frames → reply to a pending outbound request(), matched by req_id
          - 5 frames → unsolicited inbound command → dispatch to handler
        """
        self._recv_task = asyncio.current_task()
        try:
            while True:
                try:
                    frames = await self.socket.recv_multipart()
                except zmq.ZMQError as e:
                    self.stats.track_event("__ERROR__", "recv_failed")
                    self.logger.warning("IpcDealerAsync [%s] recv error: %s", self.identity, e)
                    continue

                if len(frames) == 2 and frames[1] == ACK_SENTINEL:
                    sender = frames[0].decode("utf-8", errors="replace")
                    self.stats.track_event("__ACK__", sender)
                    self.logger.silent("IpcDealerAsync [%s] fire ack from %r", self.identity, sender)
                    continue

                if len(frames) == 3:
                    req_id = frames[1]
                    pending = self._pending_replies.pop(req_id, None)
                    if pending is not None and not pending.done():
                        pending.set_result(frames)
                    else:
                        self.stats.track_event("__DROP__", "unexpected_reply")
                        self.logger.debug("IpcDealerAsync [%s] dropped reply for unknown/late req_id=%d",
                                          self.identity, int.from_bytes(req_id, "big"))
                    continue

                if len(frames) >= 5:
                    await self._handle_inbound(frames)
                    continue

                self.stats.track_event("__DROP__", "short_frame")
        except asyncio.CancelledError:
            return

    async def _handle_inbound(self, frames: list) -> None:
        sender_id, reply_flag, req_id, topic_bytes, payload_bytes = \
            frames[0], frames[1], frames[2], frames[3], frames[4]
        wants_reply = (reply_flag == _REPLY_REQUIRED)
        topic = topic_bytes.decode("utf-8", errors="replace")
        self.stats.track_packet("__INCOMING__", topic, sum(len(f) for f in frames))

        try:
            data = msgspec.json.decode(payload_bytes)
        except (ValueError, TypeError):
            self.stats.track_event("__DROP__", "invalid_json")
            if wants_reply:
                await self._send_reply(sender_id, req_id, {"status": "error", "reason": "invalid payload"})
            return

        handler = self._routes.get(topic)
        if handler is None:
            self.stats.track_event("__DROP__", f"unrouted_{topic}")
            if wants_reply:
                await self._send_reply(sender_id, req_id, {"status": "error", "reason": f"unknown topic: {topic}"})
            return

        # Fire-and-forget: confirm receipt with a bare ack before running the handler.
        # (request() gets its confirmation from the reply, so it is not acked here.)
        if not wants_reply:
            await self._send_ack(sender_id)

        sender_str = sender_id.decode("utf-8", errors="replace")
        try:
            result = handler(data, sender_str)
            if asyncio.iscoroutine(result):
                result = await result
            self.stats.track_event("__HANDLER_OK__", topic)
            if wants_reply:
                await self._send_reply(sender_id, req_id, result if isinstance(result, dict) else {"status": "ok"})
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.stats.track_event("__HANDLER_ERR__", topic)
            self.logger.exception("Handler error for topic %r: %s", topic, e)
            if wants_reply:
                await self._send_reply(sender_id, req_id, {"status": "error", "reason": str(e)})

    async def _send_ack(self, sender_id: bytes) -> None:
        try:
            async with self._send_lock:
                await self.socket.send_multipart([sender_id, ACK_SENTINEL])
            self.stats.track_event("__ACK_SENT__", sender_id.decode("utf-8", errors="replace"))
        except zmq.ZMQError as e:
            self.stats.track_event("__ERROR__", "ack_send_failed")
            self.logger.warning("IpcDealerAsync [%s] failed to send ack: %s", self.identity, e)

    async def _send_reply(self, sender_id: bytes, req_id: bytes, reply: dict) -> None:
        try:
            async with self._send_lock:
                await self.socket.send_multipart([sender_id, req_id, msgspec.json.encode(reply)])
            self.stats.track_event("__REPLY__", reply.get("status", "data"))
        except zmq.ZMQError as e:
            self.stats.track_event("__ERROR__", "reply_send_failed")
            self.logger.warning("IpcDealerAsync [%s] failed to send reply: %s", self.identity, e)

    # ---------------------------------------------------------
    # Fire-and-forget
    # ---------------------------------------------------------
    async def fire(self, dest_identity: str, topic: str, data: dict) -> None:
        """
        Send a command and return immediately — no reply is awaited.

        Args:
            dest_identity: ZMQ identity of the target DEALER (e.g. ``"hud"``).
            topic: Command topic string.
            data: Payload dict (JSON-serialisable).
        """
        assert self._recv_task is not None, \
            "IpcDealerAsync.start() must be running before fire() — schedule it as a task first"
        payload = msgspec.json.encode(data)
        try:
            async with self._send_lock:
                await self.socket.send_multipart([dest_identity.encode(), _NO_REPLY, b"", topic.encode(), payload])
            self.stats.track_packet("__FIRE__", topic, len(dest_identity) + len(topic) + len(payload))
        except zmq.ZMQError as e:
            self.stats.track_event("__ERROR__", "fire_failed")
            self.logger.warning("IpcDealerAsync [%s] fire error to %r: %s", self.identity, dest_identity, e)

    # ---------------------------------------------------------
    # Request-response (awaits reply)
    # ---------------------------------------------------------
    async def request(self, dest_identity: str, topic: str, data: dict) -> dict:
        """
        Send a command and await a reply from the recipient.

        Multiple ``request()`` calls may be in flight concurrently — each is
        tagged with its own correlation ID and matched to its reply independently.

        Args:
            dest_identity: ZMQ identity of the target DEALER (e.g. ``"hud"``).
            topic: Command topic string.
            data: Payload dict (JSON-serialisable).

        Returns:
            Reply dict from the handler, e.g. ``{"status": "ok"}`` or rich data.
            Returns an error dict without raising on timeout or send failure.
        """
        assert self._recv_task is not None, \
            "IpcDealerAsync.start() must be running before request() — schedule it as a task first"
        payload = msgspec.json.encode(data)
        req_id = next(self._req_counter).to_bytes(8, "big")

        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_replies[req_id] = future

        try:
            try:
                async with self._send_lock:
                    await self.socket.send_multipart(
                        [dest_identity.encode(), _REPLY_REQUIRED, req_id, topic.encode(), payload]
                    )
                self.stats.track_packet("__OUTGOING__", topic, len(dest_identity) + len(topic) + len(payload))
            except zmq.ZMQError as e:  # pragma: no cover - needs a socket faulted mid-send
                self.stats.track_event("__ERROR__", "send_failed")
                self.logger.warning("IpcDealerAsync [%s] send error (req_id=%d) to %r: %s",
                                    self.identity, int.from_bytes(req_id, "big"), dest_identity, e)
                return {"status": "error", "reason": str(e)}

            try:
                frames = await asyncio.wait_for(future, timeout=self.ACK_TIMEOUT)
            except asyncio.TimeoutError:
                self.stats.track_event("__ERROR__", "reply_timeout")
                self.logger.warning("IpcDealerAsync [%s] reply timeout (req_id=%d) for topic %r to %r",
                                    self.identity, int.from_bytes(req_id, "big"), topic, dest_identity)
                return {"status": "error", "reason": "ack timeout"}
            except asyncio.CancelledError:
                return {"status": "error", "reason": "cancelled"}
        finally:
            self._pending_replies.pop(req_id, None)

        if not frames:
            return {"status": "error", "reason": "empty reply"}

        try:
            reply = msgspec.json.decode(frames[-1])
            self.stats.track_event("__REPLY__", reply.get("status", "data"))
            return reply
        except (ValueError, TypeError):
            self.stats.track_event("__ERROR__", "invalid_reply")
            return {"status": "error", "reason": "invalid reply payload"}

    # ---------------------------------------------------------
    # Shutdown / stats
    # ---------------------------------------------------------
    async def close(self) -> None:
        for pending in self._pending_replies.values():
            if not pending.done():
                pending.set_exception(asyncio.CancelledError("dealer closed"))
        self._pending_replies.clear()

        # Best-effort teardown from here down: the task and sockets are being discarded either
        # way, so these handlers have nothing to assert. Excluded rather than reached by
        # mocking each call into raising.
        if self._recv_task is not None:
            self._recv_task.cancel()
            try:
                await self._recv_task
            except (asyncio.CancelledError, Exception):  # pragma: no cover  # pylint: disable=broad-exception-caught
                pass
            self._recv_task = None

        if self.socket:
            try:
                self.socket.close(linger=0)
            except Exception:  # pragma: no cover  # pylint: disable=broad-exception-caught
                pass

        try:
            self._ctx.term()
        except Exception:  # pragma: no cover  # pylint: disable=broad-exception-caught
            pass

        self.logger.debug("IpcDealerAsync [%s] closed", self.identity)

    def get_stats(self) -> dict:
        return self.stats.get_stats()
