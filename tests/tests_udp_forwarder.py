# MIT License
#
# Copyright (c) [2024] [Ashwin Natarajan]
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

import asyncio
import os
import random
import sys
from typing import List
from unittest.mock import AsyncMock, MagicMock, patch

# Add the parent directory to the Python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from tests_base import F1TelemetryUnitTestsBase

from apps.backend.telemetry_layer import telemetry_forwarder
from lib.packet_forwarder import AsyncUDPForwarder, AsyncUDPTransport

import allure
import pytest
pytestmark = [pytest.mark.serial, allure.epic("Telemetry manager"), allure.feature("UDP forwarding")]

# ----------------------------------------------------------------------------------------------------------------------

class TestAsyncUDPForwarder(F1TelemetryUnitTestsBase):
    def setUp(self):
        self.forward_addresses = [('127.0.0.1', 21212), ('192.168.1.1', 8080)]
        self.test_data = self._generateRandomData(1200)

    def _generateRandomData(self, length: int) -> bytes:
        return bytes(random.randint(0, 255) for _ in range(length))

    def test_forwarding_data(self):
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder(self.forward_addresses)
                await forwarder.forward(self.test_data)

                # Allow scheduled tasks to run
                await asyncio.sleep(0.01)

                self.assertEqual(mock_send.call_count, len(self.forward_addresses))
                for addr in self.forward_addresses:
                    mock_send.assert_any_call(self.test_data, addr)

        asyncio.run(async_test())

    def test_no_forwarding_on_empty_list(self):
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([])
                await forwarder.forward(self.test_data)

                await asyncio.sleep(0.01)
                mock_send.assert_not_called()

        asyncio.run(async_test())

    def test_transport_error_handling(self):
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                mock_send.side_effect = OSError("Simulated error")
                forwarder = AsyncUDPForwarder(self.forward_addresses)

                # Should not raise despite exception
                try:
                    await forwarder.forward(self.test_data)
                    await asyncio.sleep(0.01)
                except Exception as e:
                    self.fail(f"Unexpected exception: {e}")

                self.assertEqual(mock_send.call_count, len(self.forward_addresses))

        asyncio.run(async_test())

    def test_multiple_forward_calls(self):
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder(self.forward_addresses)

                for _ in range(3):
                    await forwarder.forward(self.test_data)

                await asyncio.sleep(0.05)  # Give time for all tasks

                self.assertEqual(mock_send.call_count, len(self.forward_addresses) * 3)

        asyncio.run(async_test())

    def test_partial_forward_failure(self):
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                # Simulate failure for the second address only
                async def side_effect(data, addr):
                    if addr == self.forward_addresses[1]:
                        raise OSError("Simulated error for one address")
                    await asyncio.sleep(0)

                mock_send.side_effect = side_effect

                forwarder = AsyncUDPForwarder(self.forward_addresses)

                try:
                    await forwarder.forward(self.test_data)
                    await asyncio.sleep(0.01)
                except Exception as e:
                    self.fail(f"Unexpected exception: {e}")

                self.assertEqual(mock_send.call_count, len(self.forward_addresses))
                mock_send.assert_any_call(self.test_data, self.forward_addresses[0])
                mock_send.assert_any_call(self.test_data, self.forward_addresses[1])

        asyncio.run(async_test())

    def test_missing_destination_is_handled(self):
        async def async_test():
            forwarder = AsyncUDPForwarder(self.forward_addresses)
            missing_addr = ('10.0.0.1', 9999)

            try:
                await forwarder._send_to_destination(self.test_data, missing_addr)  # pylint: disable=protected-access
            except Exception as e:
                self.fail(f"Unexpected exception for missing destination: {e}")

        asyncio.run(async_test())

# ----------------------------------------------------------------------------------------------------------------------

class TestAsyncUDPForwarderUpdateTargets(F1TelemetryUnitTestsBase):
    """Tests for runtime target updates via update_targets()."""

    def setUp(self):
        self.addr_a = ('127.0.0.1', 21212)
        self.addr_b = ('127.0.0.1', 21213)
        self.addr_c = ('127.0.0.1', 21214)
        self.test_data = bytes(range(64))

    def test_update_targets_add_to_empty(self):
        """Forwarder starts empty; adding a target makes it forward."""
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([])
                await forwarder.forward(self.test_data)
                mock_send.assert_not_called()

                forwarder.update_targets([self.addr_a])
                await forwarder.forward(self.test_data)
                mock_send.assert_called_once_with(self.test_data, self.addr_a)

        asyncio.run(async_test())

    def test_update_targets_add_to_existing(self):
        """Adding a second target results in both being forwarded to."""
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([self.addr_a])
                forwarder.update_targets([self.addr_a, self.addr_b])
                await forwarder.forward(self.test_data)
                self.assertEqual(mock_send.call_count, 2)
                mock_send.assert_any_call(self.test_data, self.addr_a)
                mock_send.assert_any_call(self.test_data, self.addr_b)

        asyncio.run(async_test())

    def test_update_targets_remove_target(self):
        """Removing a target stops forwarding to it."""
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([self.addr_a, self.addr_b])
                forwarder.update_targets([self.addr_a])
                await forwarder.forward(self.test_data)
                mock_send.assert_called_once_with(self.test_data, self.addr_a)

        asyncio.run(async_test())

    def test_update_targets_replace_all(self):
        """Replacing all targets forwards only to the new set."""
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([self.addr_a])
                forwarder.update_targets([self.addr_b, self.addr_c])
                await forwarder.forward(self.test_data)
                self.assertEqual(mock_send.call_count, 2)
                mock_send.assert_any_call(self.test_data, self.addr_b)
                mock_send.assert_any_call(self.test_data, self.addr_c)

        asyncio.run(async_test())

    def test_update_targets_empty_list_disables_forwarding(self):
        """Setting an empty target list stops all forwarding."""
        async def async_test():
            with patch("lib.packet_forwarder.AsyncUDPTransport.send", new_callable=AsyncMock) as mock_send:
                forwarder = AsyncUDPForwarder([self.addr_a])
                forwarder.update_targets([])
                await forwarder.forward(self.test_data)
                mock_send.assert_not_called()

        asyncio.run(async_test())

    def test_update_targets_unchanged_targets_reuse_socket(self):
        """Targets that remain across an update keep their socket object."""
        async def async_test():
            with patch("lib.packet_forwarder.socket.socket") as mock_sock_cls:
                mock_sock_a = MagicMock()
                mock_sock_a.connect = MagicMock()
                mock_sock_a.setblocking = MagicMock()
                mock_sock_a.close = MagicMock()

                mock_sock_b = MagicMock()
                mock_sock_b.connect = MagicMock()
                mock_sock_b.setblocking = MagicMock()
                mock_sock_b.close = MagicMock()

                mock_sock_cls.side_effect = [mock_sock_a, mock_sock_b]

                forwarder = AsyncUDPForwarder([self.addr_a])
                socket_after_init = forwarder.m_transport.m_sockets[self.addr_a]

                # Update: keep addr_a, add addr_b
                forwarder.update_targets([self.addr_a, self.addr_b])
                socket_after_update = forwarder.m_transport.m_sockets[self.addr_a]

                self.assertIs(socket_after_init, socket_after_update,
                              "Unchanged target should reuse its existing socket")
                self.assertEqual(mock_sock_cls.call_count, 2)
                mock_sock_a.close.assert_not_called()

        asyncio.run(async_test())


class TestAsyncUDPForwarderRaceHandling(F1TelemetryUnitTestsBase):
    """Tests for race-like timing windows between send() and target updates."""

    def setUp(self):
        self.addr_a = ('127.0.0.1', 21212)
        self.test_data = bytes(range(32))

    def test_transport_send_raises_when_target_removed_before_execution(self):
        """If target is removed before send() executes, transport raises ValueError."""
        async def async_test():
            transport = AsyncUDPTransport([self.addr_a], logger=MagicMock())
            try:
                pending_send = transport.send(self.test_data, self.addr_a)
                transport.update_targets([])

                with self.assertRaises(ValueError):
                    await pending_send
            finally:
                transport.close()

        asyncio.run(async_test())

    def test_forwarder_handles_hot_swap_while_send_pending(self):
        """Forwarder swallows ValueError when target disappears during a pending send."""
        async def async_test():
            logger = MagicMock()
            forwarder = AsyncUDPForwarder([self.addr_a], logger=logger)
            try:
                release_send = asyncio.Event()
                original_send = forwarder.m_transport.send

                async def delayed_send(data, destination):
                    await release_send.wait()
                    return await original_send(data, destination)

                forwarder.m_transport.send = delayed_send

                task = asyncio.create_task(forwarder.forward(self.test_data))
                await asyncio.sleep(0)
                forwarder.update_targets([])
                release_send.set()
                await task

                logger.warning.assert_called()
            finally:
                forwarder.close()

        asyncio.run(async_test())

# ------------------------- FORWARDING TASK ----------------------------------------------------------------------------

class RecordingForwarder:
    """Stands in for AsyncUDPForwarder: keeps what it is asked to send."""

    def __init__(self, *_args) -> None:
        self.sent: List[bytes] = []
        self.closed = False

    async def forward(self, data: bytes) -> None:
        """Record the packet."""
        self.sent.append(data)

    def close(self) -> None:
        """Record the close."""
        self.closed = True


class ForwardingRun:
    """setupForwarder()'s tasks, running on a RecordingForwarder."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(telemetry_forwarder, "AsyncUDPForwarder", RecordingForwarder)
        self.queue: asyncio.Queue = asyncio.Queue()
        self.shutdown_event = asyncio.Event()
        self.tasks: List[asyncio.Task] = []
        self.forwarder = telemetry_forwarder.setupForwarder(
            [], self.queue, lambda coro, name=None: self.tasks.append(asyncio.create_task(coro, name=name)),
            self.shutdown_event, MagicMock())

    async def finished(self) -> None:
        """Wait for every task to end by itself."""
        await asyncio.wait_for(asyncio.gather(*self.tasks), timeout=5)


@allure.story("Forwarding task")
@allure.title("Queued packets are forwarded in order")
async def test_forwarding_task_sends_packets_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three packets are queued, the task goes idle, then a fourth is queued.

    Expected: all four are sent, in order, and the forwarder stays open."""
    run = ForwardingRun(monkeypatch)
    for packet in (b"1", b"2", b"3"):
        run.queue.put_nowait(packet)
    await asyncio.sleep(0.01)
    run.queue.put_nowait(b"4")
    await asyncio.sleep(0.01)

    assert run.forwarder.sent == [b"1", b"2", b"3", b"4"]
    assert not run.forwarder.closed
    run.shutdown_event.set()
    await run.finished()


@allure.story("Forwarding task")
@allure.title("Shutdown ends the task while it waits on an empty queue")
async def test_forwarding_task_stops_when_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    """The task is waiting for a packet, none arrives, and shutdown is requested.

    Expected: every task ends, the forwarder is closed, and nothing is sent."""
    run = ForwardingRun(monkeypatch)
    await asyncio.sleep(0.01)
    run.shutdown_event.set()
    await run.finished()

    assert run.forwarder.closed
    assert run.forwarder.sent == []


@allure.story("Forwarding task")
@allure.title("Packets still queued at shutdown are not sent")
async def test_forwarding_task_drops_the_backlog_at_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shutdown is requested with packets already queued, before the task has run.

    Expected: every task ends, the forwarder is closed, and nothing is sent."""
    run = ForwardingRun(monkeypatch)
    for packet in (b"1", b"2"):
        run.queue.put_nowait(packet)
    run.shutdown_event.set()
    await run.finished()

    assert run.forwarder.closed
    assert run.forwarder.sent == []
