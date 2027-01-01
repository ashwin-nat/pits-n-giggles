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
#
"""The backend telling the launcher whether the game is sending data."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import asyncio

import allure

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler

from .harness import TokenRecorder

pytestmark = allure.feature("Receiving data")

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Launcher token")
@allure.title("The launcher is told once when data starts, and once when it stops")
async def test_receiving_is_reported_on_change_only(handler: F1TelemetryHandler, state: SessionState,
                                                    tokens: TokenRecorder) -> None:
    """Three raw packets, then silence for longer than the watchdog's timeout (cut to 50 ms), then another packet.

    Expected: one token each for started, stopped and started again, and the session state follows."""
    handler.m_wdt._timeout, handler.m_wdt._check_interval = 0.05, 0.01
    for _ in range(3):
        await handler.handleRawPacket(b"")
    assert state.m_connected_to_sim is True

    watchdog = asyncio.create_task(handler.getWatchdogTask())
    async with asyncio.timeout(2.0):
        while state.m_connected_to_sim:
            await asyncio.sleep(0.01)
    handler.m_wdt.stop()
    await watchdog
    await handler.handleRawPacket(b"")

    assert tokens.records == [("report_receiving_from_child", active) for active in (True, False, True)]
