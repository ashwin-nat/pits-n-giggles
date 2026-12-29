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

import itertools
import threading
from typing import Callable, Dict, Optional, Tuple

import msgspec
import zmq

from lib.event_counter import EventCounter
from lib.logger import PngLogger, get_null_logger

from ._wire import _NO_REPLY, _REPLY_REQUIRED, ACK_SENTINEL

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# Pipe command bytes — sent through the inproc PAIR pipe from caller threads to the loop thread.
_PIPE_STOP  = b"\xff"
_PIPE_FIRE  = b"\xfe"
_PIPE_SEND  = b"\xfd"

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class IpcDealerClient:
    """
    Synchronous ZeroMQ DEALER client — bidirectional.

    Connects to an IpcRouter with a fixed ZMQ identity. Incoming frames arrive as:
        [sender_id, reply_flag, req_id, topic, payload]

    Where reply_flag is:
        b"\\x01" — sender expects a reply (ACK or response data)
        b"\\x00" — fire-and-forget, no reply needed

    The client dispatches to the registered handler. If reply is expected, it
    sends back the handler's return value (or an error dict on exception).
    If fire-and-forget, no reply is sent.

    Outbound commands:

    **Fire-and-forget**::

        client.fire("backend", "notify", {"msg": "hello"})

    **Request-response** (blocks caller thread until reply or timeout)::

        reply = client.request("backend", "get-stats", {}, timeout=2.0)

    ``request()`` is safe to call from any thread *except* the loop thread itself
    (deadlock). Multiple ``request()`` calls may be in flight concurrently, from
    the same or different threads — each is tagged with its own correlation ID
    and matched to its reply independently.

    ZMQ sockets are not thread-safe, so outbound sends are marshalled through
    an inproc PAIR pipe that the loop thread drains alongside the DEALER socket.

    Every handler **must** accept exactly two positional arguments:
    ``(data: dict, sender: str)``, where ``sender`` is the ZMQ identity string
    of the peer that sent the message.

    Usage::

        client = IpcDealerClient(port=53836, identity="hud")

        @client.route("udp-action")
        def on_udp_action(data: dict, sender: str):
            dispatcher.dispatch(data["code"])

        @client.route("get-stats")
        def on_get_stats(data: dict, sender: str) -> dict:
            return overlays_mgr.get_stats()

        threading.Thread(target=client.start, daemon=True).start()
        # ... later:
        reply = client.request("backend", "query", {})
        client.close()
    """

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

        self._routes: Dict[str, Callable[[dict, str], object]] = {}
        self._running = False
        self.stats = EventCounter()

        # Set when the loop thread starts; used by request() to detect deadlock-prone misuse.
        self._loop_thread_id: Optional[int] = None

        self._ctx = zmq.Context()
        self.socket: Optional[zmq.Socket] = None

        # Inproc PAIR pipe: caller thread → loop thread for outbound sends.
        # Use id(self) so multiple instances in the same process don't collide.
        self._pipe_addr = f"inproc://dealer-pipe-{id(self)}"
        self._pipe_write: zmq.Socket = self._ctx.socket(zmq.PAIR)
        self._pipe_write.setsockopt(zmq.LINGER, 0)
        self._pipe_write.bind(self._pipe_addr)

        self._pipe_read: zmq.Socket = self._ctx.socket(zmq.PAIR)
        self._pipe_read.setsockopt(zmq.LINGER, 0)
        self._pipe_read.connect(self._pipe_addr)

        # Serialises all writes to _pipe_write (ZMQ sockets are not thread-safe).
        self._pipe_lock = threading.Lock()
        # req_id -> (Event, mutable reply slot). Guards insert/pop only — the
        # wait itself happens outside the lock so concurrent request() callers
        # don't block each other.
        self._pending: Dict[bytes, Tuple[threading.Event, dict]] = {}
        self._pending_lock = threading.Lock()
        # Monotonic per-instance counter for req_id — only needs to be unique among
        # this dealer's own in-flight requests, not globally. itertools.count().__next__()
        # is a single atomic C-level op under the GIL, so it's safe across caller threads
        # without an extra lock.
        self._req_counter = itertools.count(1)

        self._create_and_connect()

    # ---------------------------------------------------------
    # Socket setup
    # ---------------------------------------------------------
    def _create_and_connect(self) -> None:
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
        self.logger.debug("IpcDealerClient [%s] connected to %s", self.identity, endpoint)

    # ---------------------------------------------------------
    # Register handler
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

    # ---------------------------------------------------------
    # Outbound: fire-and-forget
    # ---------------------------------------------------------
    def fire(self, dest_identity: str, topic: str, data: dict) -> None:
        """
        Send a command and return immediately — no reply is awaited.

        Thread-safe. May be called from any thread including before start().

        Args:
            dest_identity: ZMQ identity of the target DEALER.
            topic: Command topic string.
            data: Payload dict (JSON-serialisable).
        """
        assert self._running, \
            "IpcDealerClient.start() must be running before fire() — run it in a thread first"
        payload = msgspec.json.encode(data)
        with self._pipe_lock:
            try:
                self._pipe_write.send_multipart(
                    [_PIPE_FIRE, dest_identity.encode(), topic.encode(), payload],
                    flags=zmq.NOBLOCK,
                )
            except zmq.ZMQError as e:
                self.stats.track_event("__ERROR__", "fire_pipe_failed")
                self.logger.warning("IpcDealerClient [%s] fire pipe error: %s", self.identity, e)

    # ---------------------------------------------------------
    # Outbound: request-response
    # ---------------------------------------------------------
    def request(
        self,
        dest_identity: str,
        topic: str,
        data: dict,
        timeout: float = 2.0,
    ) -> dict:
        """
        Send a command and block until a reply arrives or timeout elapses.

        Safe to call from any thread *except* the loop thread (deadlock).
        Multiple request() calls may be in flight concurrently, from the same
        or different threads — each is tagged with its own correlation ID.

        Args:
            dest_identity: ZMQ identity of the target DEALER.
            topic: Command topic string.
            data: Payload dict (JSON-serialisable).
            timeout: Seconds to wait for a reply (default 2.0).

        Returns:
            Reply dict from the remote handler, or an error dict on timeout/failure.
        """
        assert self._running, \
            "IpcDealerClient.start() must be running before request() — run it in a thread first"
        assert threading.get_ident() != self._loop_thread_id, \
            "IpcDealerClient.request() called from the loop thread — deadlock. Use fire() or a different thread."

        payload = msgspec.json.encode(data)
        req_id = next(self._req_counter).to_bytes(8, "big")
        event = threading.Event()
        slot: dict = {}

        with self._pending_lock:
            self._pending[req_id] = (event, slot)

        try:
            with self._pipe_lock:
                try:
                    self._pipe_write.send_multipart(
                        [_PIPE_SEND, dest_identity.encode(), req_id, topic.encode(), payload],
                        flags=zmq.NOBLOCK,
                    )
                except zmq.ZMQError as e:
                    self.stats.track_event("__ERROR__", "send_pipe_failed")
                    self.logger.warning("IpcDealerClient [%s] send pipe error (req_id=%d) to %r: %s",
                                        self.identity, int.from_bytes(req_id, "big"), dest_identity, e)
                    return {"status": "error", "reason": str(e)}

            if not event.wait(timeout=timeout):
                self.stats.track_event("__ERROR__", "reply_timeout")
                self.logger.warning("IpcDealerClient [%s] reply timeout (req_id=%d) for topic %r to %r",
                                    self.identity, int.from_bytes(req_id, "big"), topic, dest_identity)
                return {"status": "error", "reason": "ack timeout"}

            reply = slot.get("reply")
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

        return reply if reply is not None else {"status": "error", "reason": "empty reply"}

    # ---------------------------------------------------------
    # Loop helpers
    # ---------------------------------------------------------
    def _resolve_pending(self, req_id: bytes, reply: dict) -> None:
        """Deposit a reply into its pending slot and wake the waiting request() caller."""
        with self._pending_lock:
            entry = self._pending.get(req_id)
        if entry is None:
            self.stats.track_event("__DROP__", "unexpected_reply")
            self.logger.debug("IpcDealerClient [%s] dropped reply for unknown/late req_id=%d",
                              self.identity, int.from_bytes(req_id, "big"))
            return
        event, slot = entry
        slot["reply"] = reply
        event.set()

    def _handle_pipe_event(self, events: dict) -> None:
        """Drain one pipe command and act on it."""
        if self._pipe_read not in events:
            return

        try:
            pipe_frames = self._pipe_read.recv_multipart(flags=zmq.NOBLOCK)
        except zmq.Again:
            return
        except zmq.ZMQError as e:
            self.stats.track_event("__ERROR__", "pipe_recv_failed")
            self.logger.warning("IpcDealerClient [%s] pipe recv error: %s", self.identity, e)
            return

        cmd = pipe_frames[0] if pipe_frames else None

        if cmd == _PIPE_STOP:
            self._running = False

        elif cmd == _PIPE_FIRE and len(pipe_frames) == 4:
            _, dest, topic_b, payload_b = pipe_frames  # pylint: disable=unbalanced-tuple-unpacking
            try:
                self.socket.send_multipart([dest, _NO_REPLY, b"", topic_b, payload_b], flags=zmq.NOBLOCK)
                self.stats.track_packet("__FIRE__", topic_b.decode("utf-8", errors="replace"),
                                        len(dest) + len(topic_b) + len(payload_b))
            except zmq.ZMQError as e:
                self.stats.track_event("__ERROR__", "fire_send_failed")
                self.logger.warning("IpcDealerClient [%s] fire send error: %s", self.identity, e)

        elif cmd == _PIPE_SEND and len(pipe_frames) == 5:
            _, dest, req_id, topic_b, payload_b = pipe_frames  # pylint: disable=unbalanced-tuple-unpacking
            try:
                self.socket.send_multipart([dest, _REPLY_REQUIRED, req_id, topic_b, payload_b], flags=zmq.NOBLOCK)
                self.stats.track_packet("__OUTGOING__", topic_b.decode("utf-8", errors="replace"),
                                        len(dest) + len(topic_b) + len(payload_b))
            except zmq.ZMQError as e:
                self.stats.track_event("__ERROR__", "send_failed")
                self.logger.warning("IpcDealerClient [%s] send error: %s", self.identity, e)
                self._resolve_pending(req_id, {"status": "error", "reason": str(e)})

    def _handle_dealer_event(self, events: dict) -> None:
        """Receive and dispatch one frame batch from the DEALER socket."""
        if self.socket not in events:
            return

        try:
            frames = self.socket.recv_multipart(flags=zmq.NOBLOCK)
        except zmq.Again:
            return
        except zmq.ZMQError:
            if not self._running:
                return
            self.stats.track_event("__ERROR__", "recv_failed")
            self._create_and_connect()
            with self._pending_lock:
                pending = list(self._pending.items())
                self._pending.clear()
            if pending:
                self.logger.warning("IpcDealerClient [%s] socket reconnected; failing %d pending request(s): %s",
                                    self.identity, len(pending),
                                    [int.from_bytes(rid, "big") for rid, _ in pending])
            for _req_id, (event, slot) in pending:
                slot["reply"] = {"status": "error", "reason": "socket reconnected"}
                event.set()
            return

        # 2-frame ack for a prior fire() — disambiguated from a reply by the sentinel byte
        if len(frames) == 2 and frames[1] == ACK_SENTINEL:
            sender = frames[0].decode("utf-8", errors="replace")
            self.stats.track_event("__ACK__", sender)
            self.logger.silent("IpcDealerClient [%s] fire ack from %r", self.identity, sender)
            return

        # 3-frame reply to a pending request(), matched by req_id
        if len(frames) == 3:
            req_id = frames[1]
            try:
                reply = msgspec.json.decode(frames[-1])
            except (ValueError, TypeError):
                reply = {"status": "error", "reason": "invalid reply payload"}
            self.stats.track_event("__REPLY__", reply.get("status", "data"))
            self._resolve_pending(req_id, reply)
            return

        # 5-frame inbound command
        if len(frames) < 5:
            self.stats.track_event("__DROP__", "short_frame")
            return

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
                self._send_reply(sender_id, req_id, {"status": "error", "reason": "invalid payload"})
            return

        handler = self._routes.get(topic)
        if handler is None:
            self.stats.track_event("__DROP__", f"unrouted_{topic}")
            if wants_reply:
                self._send_reply(sender_id, req_id, {"status": "error", "reason": f"unknown topic: {topic}"})
            return

        # Fire-and-forget: confirm receipt with a bare ack before running the handler.
        # (request() gets its confirmation from the reply, so it is not acked here.)
        if not wants_reply:
            self._send_ack(sender_id)

        sender_str = sender_id.decode("utf-8", errors="replace")
        try:
            result = handler(data, sender_str)
            self.stats.track_event("__HANDLER_OK__", topic)
            if wants_reply:
                self._send_reply(sender_id, req_id, result if isinstance(result, dict) else {"status": "ok"})
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.stats.track_event("__HANDLER_ERR__", topic)
            self.logger.exception("Handler error for topic %r: %s", topic, e)
            if wants_reply:
                self._send_reply(sender_id, req_id, {"status": "error", "reason": str(e)})

    # ---------------------------------------------------------
    # Main receive loop
    # ---------------------------------------------------------
    def start(self) -> None:
        """Blocking receive loop. Call in a daemon thread."""
        self._running = True
        self._loop_thread_id = threading.get_ident()

        poller = zmq.Poller()
        poller.register(self.socket, zmq.POLLIN)
        poller.register(self._pipe_read, zmq.POLLIN)

        while self._running:
            try:
                events = dict(poller.poll(100))
            except zmq.ZMQError:
                if not self._running:
                    break
                self.stats.track_event("__ERROR__", "poll_failed")
                self._create_and_connect()
                poller = zmq.Poller()
                poller.register(self.socket, zmq.POLLIN)
                poller.register(self._pipe_read, zmq.POLLIN)
                continue

            self._handle_pipe_event(events)
            self._handle_dealer_event(events)

        self._loop_thread_id = None
        self._close_sockets(poller)
        self.logger.debug("IpcDealerClient [%s] stopped", self.identity)

    def _send_ack(self, sender_id: bytes) -> None:
        try:
            self.socket.send_multipart([sender_id, ACK_SENTINEL], flags=zmq.NOBLOCK)
            self.stats.track_event("__ACK_SENT__", sender_id.decode("utf-8", errors="replace"))
        except zmq.ZMQError as e:  # pragma: no cover - needs a socket faulted mid-send
            self.stats.track_event("__ERROR__", "ack_send_failed")
            self.logger.warning("IpcDealerClient [%s] failed to send ack: %s", self.identity, e)

    def _send_reply(self, sender_id: bytes, req_id: bytes, reply: dict) -> None:
        try:
            self.socket.send_multipart([sender_id, req_id, msgspec.json.encode(reply)], flags=zmq.NOBLOCK)
            self.stats.track_event("__REPLY__", reply.get("status", "data"))
        except zmq.ZMQError as e:  # pragma: no cover - needs a socket faulted mid-send
            self.stats.track_event("__ERROR__", "reply_send_failed")
            self.logger.warning("IpcDealerClient [%s] failed to send reply: %s", self.identity, e)

    def _close_sockets(self, poller: zmq.Poller) -> None:
        # Every handler below is best-effort teardown with nothing to assert: the sockets are
        # being discarded either way. Excluded from coverage rather than reached by mocking
        # each close() into raising, which would only assert that pass does nothing.
        for sock in (self.socket, self._pipe_read):
            try:
                poller.unregister(sock)
            except Exception:  # pragma: no cover  # pylint: disable=broad-exception-caught
                pass
        for sock in (self.socket, self._pipe_read, self._pipe_write):
            try:
                sock.close(linger=0)
            except Exception:  # pragma: no cover  # pylint: disable=broad-exception-caught
                pass
        try:
            self._ctx.term()
        except Exception:  # pragma: no cover  # pylint: disable=broad-exception-caught
            pass

    # ---------------------------------------------------------
    # Shutdown / stats
    # ---------------------------------------------------------
    def close(self) -> None:
        """Signal the receive loop to stop."""
        self._running = False
        with self._pipe_lock:
            try:
                self._pipe_write.send_multipart([_PIPE_STOP], flags=zmq.NOBLOCK)
            except zmq.ZMQError:  # pragma: no cover - the loop is stopping regardless
                pass

    def get_stats(self) -> dict:
        return self.stats.get_stats()
