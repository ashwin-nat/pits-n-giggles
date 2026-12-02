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
# pylint: skip-file

import contextlib
import threading
import asyncio
import time
import sys
import os
import zmq
import orjson
from unittest.mock import Mock

# Add the parent directory to the Python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from .base import TestIPC

from lib.ipc import IpcContentType, IpcPubSubBroker, IpcPublisherAsync, IpcSubscriberSync, IpcSubscriberAsync

import allure
import pytest
pytestmark = [pytest.mark.serial, allure.epic("IPC"), allure.feature("Pub/sub")]

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ----------------------------------------------------------------------------------------------------------------------

SEND_REPEATS = 5          # Send N times to guarantee post-subscription delivery
MESSAGE_DELAY = 0.01      # Small delay between sends
PROPAGATION_DELAY = 0.05  # Allow XPUB/XSUB routing tables to sync
WAIT_TIMEOUT = 5.0        # Upper bound for anything a test waits on
# The publisher queues only 3 messages. At 10ms spacing beside an async subscriber it dropped some; at 50ms none
PACED_DELAY = 0.05

SUBSCRIBER_KINDS = ["sync", "async"]


def wait_for_subscription(xpub_port: int, topic: str, timeout: float = 1.0) -> bool:
    ctx = zmq.Context.instance()
    sock = ctx.socket(zmq.SUB)
    sock.setsockopt(zmq.LINGER, 0)

    # XPUB emits subscription messages as plain SUB messages
    sock.setsockopt(zmq.SUBSCRIBE, b"")
    sock.connect(f"tcp://127.0.0.1:{xpub_port}")

    poller = zmq.Poller()
    poller.register(sock, zmq.POLLIN)

    expected = b"\x01" + topic.encode()  # 0x01 = subscribe

    end = time.time() + timeout
    while time.time() < end:
        events = dict(poller.poll(10))
        if sock in events:
            msg = sock.recv()
            if msg == expected:
                sock.close()
                return True

    sock.close()
    return False

# -------------------------------
# Tests
# -------------------------------
class TestIpcPubSub(TestIPC):
    def setUp(self):
        # Start broker with OS-assigned ports
        self.broker = IpcPubSubBroker(xsub_port=0, xpub_port=0)
        self.broker.run_in_thread()
        time.sleep(0.05)

        self.xsub_port = self.broker.xsub_port
        self.xpub_port = self.broker.xpub_port

    def tearDown(self):
        self.broker.close()
        time.sleep(0.05)
        if self.broker._thread:
            self.broker._thread.join(timeout=0.2)

    # ----------------------------------------------------------
    # End-to-end PUB → XSUB → XPUB → SUB test
    # ----------------------------------------------------------
    def test_pubsub_end_to_end(self):
        received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("test")
        def handler(data):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()

        # Allow SUB to connect and send subscription upstream
        time.sleep(0.05)

        async def pub_task():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            # Send multiple times to guarantee delivery
            for _ in range(5):
                await pub.publish("test", {"value": 123})
                await asyncio.sleep(0.01)

            await pub.close()

        asyncio.run(pub_task())

        # Allow subscriber to process
        time.sleep(0.05)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        # At least one message MUST come through
        self.assertIn({"value": 123}, received)

    # ----------------------------------------------------------
    # Subscriber starts before publisher
    # ----------------------------------------------------------
    def test_subscriber_before_broker(self):
        received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("early")
        def handler(data):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()

        time.sleep(0.05)

        async def pub_task():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            # Send multiple times to guarantee delivery
            for _ in range(5):
                await pub.publish("early", {"ok": True})
                await asyncio.sleep(0.01)

            await pub.close()

        asyncio.run(pub_task())

        time.sleep(0.05)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        # Subscriber must have received at least one
        self.assertIn({"ok": True}, received)

    def test_publisher_before_subscriber(self):
        received = []

        async def run_pub():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            # Publisher emits messages BEFORE subscriber exists
            for _ in range(SEND_REPEATS):
                await pub.publish("late", {"late": 1})
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        # Start publisher first
        asyncio.run(run_pub())

        # Now start subscriber
        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("late")
        def handler(data):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()

        time.sleep(PROPAGATION_DELAY)

        async def pub_again():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            for _ in range(SEND_REPEATS):
                await pub.publish("late", {"late": 2})
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        asyncio.run(pub_again())
        time.sleep(PROPAGATION_DELAY)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        # Must receive at least one of the SECOND batch
        self.assertIn({"late": 2}, received)

    # ----------------------------------------------------------
    # One publisher, MANY subscribers
    # ----------------------------------------------------------
    def test_one_publisher_many_subscribers(self):
        results = [[] for _ in range(3)]
        subs = []
        threads = []

        # Create 3 subscribers
        for idx in range(3):
            sub = IpcSubscriberSync(port=self.xpub_port)

            @sub.route("fanout")
            def handler(data, i=idx):
                results[i].append(data)

            subs.append(sub)

            t = threading.Thread(target=sub.start, daemon=True)
            threads.append(t)
            t.start()

        time.sleep(PROPAGATION_DELAY)

        async def run_pub():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            for _ in range(SEND_REPEATS):
                await pub.publish("fanout", {"v": 999})
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        asyncio.run(run_pub())
        time.sleep(PROPAGATION_DELAY)

        # Shutdown subscribers
        for sub in subs:
            sub.close()
            time.sleep(0.05)

        for t in threads:
            t.join(timeout=0.2)

        # All 3 subscribers MUST receive the broadcast at least once
        for r in results:
            self.assertIn({"v": 999}, r)

    # ----------------------------------------------------------
    # Publisher CRASH mid-stream
    # ----------------------------------------------------------
    def test_publisher_crash(self):
        received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("crashpub")
        def handler(data):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()
        time.sleep(PROPAGATION_DELAY)

        # Simulate publisher crash by closing socket abruptly
        async def crash_pub():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            # Ensure reconnect loop has created and marked the PUB socket connected
            # before we begin the pre-crash publish burst.
            deadline = time.time() + 1.0
            while not pub._connected and time.time() < deadline:
                await asyncio.sleep(0.005)
            self.assertTrue(pub._connected, "Publisher did not become connected in time")

            # Send a few messages, then crash before graceful close
            for _ in range(SEND_REPEATS):
                await pub.publish("crashpub", {"alive": True})
                await asyncio.sleep(MESSAGE_DELAY)

            # "Crash" = skip close(), destroy socket immediately
            pub.socket.close(linger=0)

        asyncio.run(crash_pub())
        time.sleep(PROPAGATION_DELAY)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        # Subscriber should have received the pre-crash messages
        self.assertIn({"alive": True}, received)

    # ----------------------------------------------------------
    # Broker lifecycle semantics

    def test_broker_close_terminates_background_thread(self):
        # Broker was started in setUp via run_in_thread()
        self.assertIsNotNone(self.broker._thread)
        self.assertTrue(self.broker._thread.is_alive())

        self.broker.close()
        # Give the steerable proxy time to receive the termination signal
        if self.broker._thread is not None:
            self.broker._thread.join(timeout=1.0)

        # The background thread should have exited
        if self.broker._thread is not None:
            self.assertFalse(self.broker._thread.is_alive())

    def test_route_raw_end_to_end(self):
        received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route_raw("raw-basic")
        def handler(data: bytes):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()
        time.sleep(PROPAGATION_DELAY)

        async def pub_task():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            for _ in range(SEND_REPEATS):
                await pub.publish_raw("raw-basic", b"\x00\x01\x02\x03")
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        asyncio.run(pub_task())
        time.sleep(PROPAGATION_DELAY)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        self.assertIn(b"\x00\x01\x02\x03", received)

    def test_route_raw_custom_content_type(self):
        received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route_raw("raw-ct", content_type=IpcContentType.BINARY)
        def handler(data: bytes):
            received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()
        time.sleep(PROPAGATION_DELAY)

        async def pub_task():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            for _ in range(SEND_REPEATS):
                await pub.publish_raw("raw-ct", b"raw-payload", content_type=IpcContentType.BINARY)
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        asyncio.run(pub_task())
        time.sleep(PROPAGATION_DELAY)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        self.assertIn(b"raw-payload", received)

    def test_route_raw_and_json_coexist(self):
        json_received = []
        raw_received = []

        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("coexist-json")
        def json_handler(data: dict):
            json_received.append(data)

        @sub.route_raw("coexist-raw")
        def raw_handler(data: bytes):
            raw_received.append(data)

        t = threading.Thread(target=sub.start, daemon=True)
        t.start()
        time.sleep(PROPAGATION_DELAY)

        async def pub_task():
            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()
            for _ in range(SEND_REPEATS):
                await pub.publish("coexist-json", {"ok": True})
                await pub.publish_raw("coexist-raw", b"\xff\xfe")
                await asyncio.sleep(MESSAGE_DELAY)
            await pub.close()

        asyncio.run(pub_task())
        time.sleep(PROPAGATION_DELAY)

        sub.close()
        time.sleep(0.05)
        t.join(timeout=0.2)

        self.assertIn({"ok": True}, json_received)
        self.assertIn(b"\xff\xfe", raw_received)

    def test_duplicate_route_registration_raises(self):
        sub = IpcSubscriberSync(port=self.xpub_port)

        @sub.route("dup-topic")
        def json_handler(data: dict):
            pass

        with self.assertRaises(ValueError):
            @sub.route_raw("dup-topic")
            def raw_handler(data: bytes):
                pass

        sub2 = IpcSubscriberSync(port=self.xpub_port)

        @sub2.route_raw("dup-topic2")
        def raw_handler2(data: bytes):
            pass

        with self.assertRaises(ValueError):
            @sub2.route("dup-topic2")
            def json_handler2(data: dict):
                pass

class TestIpcPubSubAsync(TestIPC):
    def setUp(self):
        # Start broker with OS-assigned ports
        self.broker = IpcPubSubBroker(xsub_port=0, xpub_port=0)
        self.broker.run_in_thread()
        time.sleep(0.05)

        self.xsub_port = self.broker.xsub_port
        self.xpub_port = self.broker.xpub_port

    def tearDown(self):
        self.broker.close()
        time.sleep(0.05)
        if self.broker._thread:
            self.broker._thread.join(timeout=0.2)

    def test_async_subscriber_receives_message(self):
        received = []

        async def run_test():
            sub = IpcSubscriberAsync(port=self.xpub_port)

            @sub.route("async-basic")
            async def handler(data):
                received.append(data)

            sub_task = asyncio.create_task(sub.run(), name="AsyncSub")

            # allow subscription propagation
            await asyncio.sleep(PROPAGATION_DELAY)

            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            for _ in range(SEND_REPEATS):
                await pub.publish("async-basic", {"v": 1})
                await asyncio.sleep(MESSAGE_DELAY)

            await pub.close()

            await asyncio.sleep(PROPAGATION_DELAY)

            sub.close()
            sub_task.cancel()
            try:
                await sub_task
            except asyncio.CancelledError:
                pass

        asyncio.run(run_test())

        self.assertIn({"v": 1}, received)

    def test_async_subscriber_before_publisher(self):
        received = []

        async def run_test():
            sub = IpcSubscriberAsync(port=self.xpub_port)

            @sub.route("async-early")
            async def handler(data):
                received.append(data)

            sub_task = asyncio.create_task(sub.run())

            await asyncio.sleep(PROPAGATION_DELAY)

            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            for _ in range(SEND_REPEATS):
                await pub.publish("async-early", {"ok": True})
                await asyncio.sleep(MESSAGE_DELAY)

            await pub.close()
            await asyncio.sleep(PROPAGATION_DELAY)

            sub.close()
            sub_task.cancel()
            try:
                await sub_task
            except asyncio.CancelledError:
                pass

        asyncio.run(run_test())

        self.assertIn({"ok": True}, received)

    def test_async_subscriber_survives_publisher_restart(self):
        received = []

        async def run_test():
            sub = IpcSubscriberAsync(port=self.xpub_port)

            @sub.route("async-restart")
            async def handler(data):
                received.append(data)

            sub_task = asyncio.create_task(sub.run())

            # ---- allow subscription to propagate fully ----
            await asyncio.sleep(PROPAGATION_DELAY)

            # First publisher instance (post-subscription)
            pub1 = IpcPublisherAsync(port=self.xsub_port)
            await pub1.start()

            for _ in range(SEND_REPEATS):
                await pub1.publish("async-restart", {"n": 1})
                await asyncio.sleep(MESSAGE_DELAY)

            await pub1.close()

            await asyncio.sleep(PROPAGATION_DELAY)

            # Second publisher instance (restart)
            pub2 = IpcPublisherAsync(port=self.xsub_port)
            await pub2.start()

            for _ in range(SEND_REPEATS):
                await pub2.publish("async-restart", {"n": 2})
                await asyncio.sleep(MESSAGE_DELAY)

            await pub2.close()

            await asyncio.sleep(PROPAGATION_DELAY)

            sub.close()
            sub_task.cancel()
            try:
                await sub_task
            except asyncio.CancelledError:
                pass

        asyncio.run(run_test())

        # Both batches should now be seen
        self.assertIn({"n": 1}, received)
        self.assertIn({"n": 2}, received)

    def test_async_route_raw_end_to_end(self):
        received = []

        async def run_test():
            sub = IpcSubscriberAsync(port=self.xpub_port)

            @sub.route_raw("async-raw")
            async def handler(data: bytes):
                received.append(data)

            sub_task = asyncio.create_task(sub.run(), name="AsyncSubRaw")
            await asyncio.sleep(PROPAGATION_DELAY)

            pub = IpcPublisherAsync(port=self.xsub_port)
            await pub.start()

            for _ in range(SEND_REPEATS):
                await pub.publish_raw("async-raw", b"\xde\xad\xbe\xef")
                await asyncio.sleep(MESSAGE_DELAY)

            await pub.close()
            await asyncio.sleep(PROPAGATION_DELAY)

            sub.close()
            sub_task.cancel()
            try:
                await sub_task
            except asyncio.CancelledError:
                pass

        asyncio.run(run_test())

        self.assertIn(b"\xde\xad\xbe\xef", received)

    def test_async_duplicate_route_registration_raises(self):
        async def json_handler(data: dict):
            pass

        async def raw_handler(data: bytes):
            pass

        sub = IpcSubscriberAsync(port=self.xpub_port)
        sub.route("async-dup-topic")(json_handler)

        with self.assertRaises(ValueError):
            sub.route_raw("async-dup-topic")(raw_handler)

# -------------------------------
# Helpers
# -------------------------------

@pytest.fixture(name="broker")
def broker_fixture():
    broker = IpcPubSubBroker(xsub_port=0, xpub_port=0)
    broker.run_in_thread()
    yield broker
    broker.close()
    broker._thread.join(timeout=WAIT_TIMEOUT)


def _new_subscriber(kind: str, port: int):
    return IpcSubscriberSync(port=port) if kind == "sync" else IpcSubscriberAsync(port=port)


def _record(sub, topic: str, sink: list, raw: bool = False) -> None:
    """Register a handler on the topic that appends each payload to sink"""
    if isinstance(sub, IpcSubscriberSync):
        def handler(data):
            sink.append(data)
    else:
        async def handler(data):
            sink.append(data)

    register = sub.route_raw if raw else sub.route
    register(topic)(handler)


def _close_socket(sub) -> None:
    # A subscriber loop that crashed leaves its socket open, which hangs the zmq context teardown at exit
    if sub.socket:
        sub.socket.close(linger=0)


@contextlib.asynccontextmanager
async def _running(sub):
    """Run the subscriber for the block: a thread for the sync one, a task for the async one"""
    if isinstance(sub, IpcSubscriberSync):
        thread = threading.Thread(target=sub.start, daemon=True)
        thread.start()
        try:
            yield
        finally:
            sub.close()
            thread.join(timeout=WAIT_TIMEOUT)
            stopped = not thread.is_alive()
            if stopped:
                _close_socket(sub)
            assert stopped, "Sync subscriber did not stop"
    else:
        task = asyncio.create_task(sub.run())
        try:
            yield
        finally:
            sub.close()
            try:
                await asyncio.wait_for(task, timeout=WAIT_TIMEOUT)
            finally:
                _close_socket(sub)


def _drop_count(sub, reason: str) -> int:
    """Only the stats show that a message reached the subscriber and was rejected"""
    return sub.get_stats().get("__DROP__", {}).get(reason, {}).get("count", 0)


async def _wait_until(predicate, what: str) -> None:
    deadline = time.monotonic() + WAIT_TIMEOUT
    while not predicate():
        assert time.monotonic() < deadline, f"Timed out waiting for {what}"
        await asyncio.sleep(0.005)


@contextlib.asynccontextmanager
async def _connected_publisher(port: int):
    """A publisher whose socket exists. Until then publish() drops everything without sending"""
    publisher = IpcPublisherAsync(port=port)
    await publisher.start()
    try:
        await _wait_until(lambda: publisher._connected, "the publisher to connect")
        yield publisher
    finally:
        await publisher.close()


async def _publish_until(publisher: IpcPublisherAsync, topic: str, data: dict, sink: list) -> None:
    """Publish repeatedly until a handler records data, which proves the subscription is in place"""
    deadline = time.monotonic() + WAIT_TIMEOUT
    while data not in sink:
        assert time.monotonic() < deadline, f"Nothing received on {topic}"
        await publisher.publish(topic, data)
        await asyncio.sleep(PACED_DELAY)


# -------------------------------
# Non-blocking
# -------------------------------

@allure.story("Non-blocking")
@allure.title("A burst of publishes is sent without blocking")
async def test_publish_burst_does_not_block(broker):
    """A connected publisher sends 500 messages back to back to a listening subscriber.
    Expected: the burst finishes quickly, and at least one of its messages arrives, so it was really sent."""
    received = []
    sub = _new_subscriber("sync", broker.xpub_port)
    _record(sub, "fast", received)

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "fast", {"ready": True}, received)

        start = time.monotonic()
        for _ in range(500):
            await publisher.publish("fast", {"burst": True})
        elapsed = time.monotonic() - start

        await _wait_until(lambda: {"burst": True} in received, "a message from the burst")
        assert elapsed < 1.0


@allure.story("Non-blocking")
@allure.title("The async subscriber leaves the event loop free")
async def test_async_subscriber_does_not_block_event_loop(broker):
    """Runs a ticker task beside the async subscriber, first while it is idle and then while it handles messages.
    Expected: the ticker keeps running in both phases, and the handler runs."""
    received = []
    ticks = []
    sub = _new_subscriber("async", broker.xpub_port)
    _record(sub, "async-nop", received)

    async def ticker():
        while True:
            ticks.append(None)
            await asyncio.sleep(0.01)

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "async-nop", {"ready": True}, received)
        ticker_task = asyncio.create_task(ticker())
        try:
            await asyncio.sleep(0.5)
            # A blocking 100ms poll would allow about 5 ticks here, a free loop gives 30 or more
            assert len(ticks) >= 15

            ticks_before = len(ticks)
            for n in range(20):
                await publisher.publish("async-nop", {"n": n})
                await asyncio.sleep(PACED_DELAY)
            await _wait_until(lambda: any("n" in data for data in received), "a message to be handled")
            assert len(ticks) - ticks_before >= 15
        finally:
            ticker_task.cancel()


# -------------------------------
# Subscriber failure
# -------------------------------

@allure.story("Subscriber failure")
@allure.title("A crashed subscriber does not affect the others")
async def test_subscriber_crash_does_not_affect_pubsub(broker):
    """Two subscribers share a topic. One has its loop stopped and its socket closed under it.
    Expected: the publisher keeps publishing, and the other subscriber receives messages sent after the crash."""
    victim_received = []
    survivor_received = []
    victim = _new_subscriber("sync", broker.xpub_port)
    survivor = _new_subscriber("sync", broker.xpub_port)
    _record(victim, "crashsub", victim_received)
    _record(survivor, "crashsub", survivor_received)

    victim_thread = threading.Thread(target=victim.start, daemon=True)
    victim_thread.start()

    async with _running(survivor), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "crashsub", {"before": True}, victim_received)

        # Stop the loop and drop the socket, with none of the clean shutdown
        victim._running = False
        victim.socket.close(linger=0)
        victim_thread.join(timeout=WAIT_TIMEOUT)

        await _publish_until(publisher, "crashsub", {"after": True}, survivor_received)


# -------------------------------
# Dropped messages
# -------------------------------

@allure.story("Content type mismatch")
@allure.title("{kind} subscriber drops a message of the wrong content type for a {route} route")
@pytest.mark.parametrize("route", ["json", "raw"])
@pytest.mark.parametrize("kind", SUBSCRIBER_KINDS)
async def test_content_type_mismatch_is_dropped(broker, kind, route):
    """Sends a binary message to a JSON route, or a JSON message to a raw route, then a valid message on another.
    Expected: the valid message arrives, and the mismatched one is counted as dropped without reaching its handler."""
    mismatched = []
    control = []
    sub = _new_subscriber(kind, broker.xpub_port)
    # "mm-bad" matches the "mm" subscription, so once "mm" is live the publisher forwards "mm-bad" too
    _record(sub, "mm", control)
    _record(sub, "mm-bad", mismatched, raw=route == "raw")

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "mm", {"ready": True}, control)

        for _ in range(SEND_REPEATS):
            if route == "json":
                # Valid JSON bytes, so only the content type check can reject them
                await publisher.publish_raw("mm-bad", b'{"a": 1}')
            else:
                await publisher.publish("mm-bad", {"a": 1})
            await asyncio.sleep(PACED_DELAY)

        await _publish_until(publisher, "mm", {"after": True}, control)

    assert _drop_count(sub, f"wrong_content_type_for_{route}_route_mm-bad") > 0
    assert mismatched == []


@allure.story("Unrouted topic")
@allure.title("{kind} subscriber ignores an unrouted topic that matches a subscription prefix")
@pytest.mark.parametrize("kind", SUBSCRIBER_KINDS)
async def test_unrouted_topic_is_ignored(broker, kind):
    """Routes udp-action-1, then publishes udp-action-10, which ZeroMQ also delivers as the prefix matches.
    Expected: it is counted as dropped, the handler never sees it, and later messages are still delivered."""
    received = []
    sub = _new_subscriber(kind, broker.xpub_port)
    _record(sub, "udp-action-1", received)

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "udp-action-1", {"ready": True}, received)

        for _ in range(SEND_REPEATS):
            await publisher.publish("udp-action-10", {"unrouted": True})
            await asyncio.sleep(PACED_DELAY)

        await _publish_until(publisher, "udp-action-1", {"after": True}, received)

    assert _drop_count(sub, "unrouted_topic_udp-action-10") > 0
    assert {"unrouted": True} not in received


@allure.story("Newest only")
@allure.title("Sync subscriber delivers only the newest message of each topic in a batch")
async def test_sync_subscriber_keeps_only_newest_per_topic(broker):
    """Holds the sync subscriber inside a handler while five messages queue on one topic and one on another.
    Expected: on release, the first topic's handler gets only the fifth message and the other topic still gets its own."""
    latest = []
    other = []
    gate_entered = threading.Event()
    gate_release = threading.Event()

    sub = IpcSubscriberSync(port=broker.xpub_port)
    # The other topics extend "latest", so one live subscription means the publisher forwards all three
    _record(sub, "latest", latest)
    _record(sub, "latest-other", other)

    @sub.route("latest-gate")
    def gate(_data):
        gate_entered.set()
        gate_release.wait(WAIT_TIMEOUT)

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "latest", {"ready": True}, latest)
        await asyncio.sleep(PROPAGATION_DELAY)

        await publisher.publish("latest-gate", {})
        await _wait_until(gate_entered.is_set, "the gate handler")
        latest.clear()

        for n in range(1, 6):
            await publisher.publish("latest", {"n": n})
            await asyncio.sleep(PACED_DELAY)
        await publisher.publish("latest-other", {"n": 0})
        # All six must be waiting in the socket before the subscriber reads again
        await asyncio.sleep(0.2)

        gate_release.set()
        await _wait_until(lambda: latest and other, "the queued batch")

    assert latest == [{"n": 5}]
    assert other == [{"n": 0}]


@allure.story("Missed messages")
@allure.title("{kind} subscriber counts a gap in message IDs")
@pytest.mark.parametrize("kind", SUBSCRIBER_KINDS)
async def test_message_id_gap_is_counted(broker, kind):
    """Skips three message IDs on a topic, as three lost messages would, then publishes again.
    Expected: the subscriber counts three missed messages. Only its stats record this."""
    received = []
    sub = _new_subscriber(kind, broker.xpub_port)
    _record(sub, "gap", received)

    async with _running(sub), _connected_publisher(broker.xsub_port) as publisher:
        await _publish_until(publisher, "gap", {"ready": True}, received)

        for _ in range(3):
            publisher._next_message_id("gap")
        await _publish_until(publisher, "gap", {"after": True}, received)

    assert sub.get_stats()["gap"]["__MISSED__"]["count"] == 3
