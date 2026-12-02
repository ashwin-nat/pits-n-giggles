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

"""Publisher behaviour when its send queue is full."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import asyncio
import time
from typing import Iterator, Tuple

import allure
import pytest
import zmq

from lib.ipc import IpcPublisherAsync

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

pytestmark = [pytest.mark.serial, allure.epic("IPC"), allure.feature("Pub/sub publisher")]

# Large messages fill the TCP buffers too, so a non-reading peer reaches the HWM on every machine
_PAYLOAD_SIZE = 64 * 1024
_FLOOD_COUNT = 1000
_TIMEOUT_SEC = 5.0

# -------------------------------------- HELPERS -----------------------------------------------------------------------

@pytest.fixture(name="peer")
def peer_fixture() -> Iterator[Tuple[zmq.Socket, int]]:
    """A bound SUB socket standing in for the broker, with its port. It reads only when a test asks it to"""
    context = zmq.Context()
    sock = context.socket(zmq.SUB)
    sock.setsockopt(zmq.LINGER, 0)
    sock.setsockopt(zmq.RCVHWM, 1)
    sock.setsockopt(zmq.SUBSCRIBE, b"")
    port = sock.bind_to_random_port("tcp://127.0.0.1")
    yield sock, port
    sock.close()
    context.term()

def _drain(sock: zmq.Socket) -> list:
    """Read until nothing has arrived for 200ms, and return the topics"""
    topics = []
    while sock.poll(200):
        topics.append(sock.recv_multipart()[0])
    return topics

async def _publish_until_received(publisher: IpcPublisherAsync, sock: zmq.Socket, topic: str) -> None:
    """Publish on the topic until the peer sees it, which proves the subscription is in place"""
    deadline = time.monotonic() + _TIMEOUT_SEC
    while time.monotonic() < deadline:
        await publisher.publish(topic, {})
        await asyncio.sleep(0.01)
        if topic.encode() in _drain(sock):
            return
    pytest.fail(f"Peer never received {topic}")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Queue full")
@allure.title("publish() past a full queue counts every drop and keeps the connection")
async def test_publish_with_full_queue_keeps_the_socket(peer):
    """Floods IpcPublisherAsync while its peer is not reading, then lets the peer catch up.
    Expected: no publish() raises, every message is either delivered or counted as a queue-full drop,
    and the same socket delivers the next message."""
    sub, port = peer
    publisher = IpcPublisherAsync(port=port)
    await publisher.start()

    try:
        await _publish_until_received(publisher, sub, "before")
        socket_before = publisher.socket

        payload = bytes(_PAYLOAD_SIZE)
        for _ in range(_FLOOD_COUNT):
            await publisher.publish_raw("flood", payload)

        delivered = _drain(sub).count(b"flood")
        dropped = publisher.get_stats().get("__DROP_HWM_TOPIC__", {}).get("flood", {}).get("count", 0)
        assert dropped > 0
        assert delivered + dropped == _FLOOD_COUNT
        await _publish_until_received(publisher, sub, "after")
        assert publisher.socket is socket_before
    finally:
        await publisher.close()
