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

import asyncio
import logging
import os
import struct
import sys
from unittest.mock import AsyncMock

import allure
import pytest

# Add the parent directory to the Python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from tests_base import F1TelemetryUnitTestsBase

from apps.mcp_server.mcp_server.tools.get_session_events_for_driver import \
    get_session_events_for_driver
from lib.f1_types import PacketEventData, PacketHeader
from lib.race_ctrl import (DriverRaceControlManager, MessageType,
                           RaceCtrlMsgBase, SessionRaceControlManager)
from lib.race_ctrl.factory import race_ctrl_event_msg_factory
from lib.race_ctrl.messages import (OvertakeModeDisabledRaceCtrlMsg,
                                    OvertakeModeEnabledRaceCtrlMsg,
                                    PartialAeroModeDisabledRaceCtrlMsg,
                                    PartialAeroModeEnabledRaceCtrlMsg)
from lib.race_ctrl.messages.driver_event_messages import (
    FastestLapRaceCtrlMsg, OvertakeRaceCtrlMsg)
from lib.race_ctrl.messages.driver_status_messages import (
    DriverPittingRaceCtrlMsg
)

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@allure.epic("Session state")
@allure.feature("Race control messages")
@allure.story("Session and driver lists")
class TestRaceControlMessages(F1TelemetryUnitTestsBase):

    def setUp(self) -> None:
        self.session_mgr = SessionRaceControlManager()
        self.driver1_mgr = DriverRaceControlManager(driver_index=1)
        self.driver2_mgr = DriverRaceControlManager(driver_index=2)
        self.session_mgr.register_driver(1, self.driver1_mgr)
        self.session_mgr.register_driver(2, self.driver2_mgr)
        self.assertEqual(len(self.session_mgr.drivers), 2)
        self.assertEqual(self.session_mgr.drivers[1], self.driver1_mgr)
        self.assertEqual(self.session_mgr.drivers[2], self.driver2_mgr)
        self.assertEqual(self.driver1_mgr.session_mgr, self.session_mgr)
        self.assertEqual(self.driver2_mgr.session_mgr, self.session_mgr)

        self.driver_info_dict = {
            1: {"name": "Driver One", "team": "Alpha", "driver-number": 1},
            2: {"name": "Driver Two", "team": "Beta", "driver-number": 2},
        }

    async def test_message_stored_in_driver_refs(self):
        msg = RaceCtrlMsgBase(
            timestamp=2.34,
            message_type=MessageType.SESSION_END,
            involved_drivers=[1, 2],
        )
        self.session_mgr.add_message(msg)

        self.assertIn(msg, self.driver1_mgr.messages)
        self.assertIn(msg, self.driver2_mgr.messages)
        self.assertIs(self.driver1_mgr.messages[0], msg)  # reference, not copy
        self.assertIs(self.driver2_mgr.messages[0], msg)

    async def test_message_with_no_driver_involvement(self):
        msg = RaceCtrlMsgBase(
            timestamp=3.45,
            message_type=MessageType.FASTEST_LAP,
            involved_drivers=[],
        )
        self.session_mgr.add_message(msg)

        self.assertEqual(len(self.driver1_mgr.messages), 0)
        self.assertEqual(len(self.driver2_mgr.messages), 0)

    async def test_clear_resets_session_and_drivers(self):
        msg = RaceCtrlMsgBase(
            timestamp=4.56,
            message_type=MessageType.RETIREMENT,
            involved_drivers=[1],
        )
        self.session_mgr.add_message(msg)

        self.assertTrue(self.session_mgr.messages)
        self.assertTrue(self.driver1_mgr.messages)

        self.session_mgr.clear()

        self.assertEqual(len(self.session_mgr.messages), 0)
        self.assertEqual(len(self.driver1_mgr.messages), 0)
        self.assertEqual(len(self.driver2_mgr.messages), 0)
        self.assertEqual(len(self.session_mgr.drivers), 0)

    async def test_to_json_exports_ids_and_data(self):
        msg1 = RaceCtrlMsgBase(
            timestamp=5.0,
            message_type=MessageType.SESSION_START,
            involved_drivers=[1],
        )
        msg2 = RaceCtrlMsgBase(
            timestamp=6.0,
            message_type=MessageType.FASTEST_LAP,
            involved_drivers=[2],
        )
        self.session_mgr.add_message(msg1)
        self.session_mgr.add_message(msg2)

        exported = self.session_mgr.toJSON()

        self.assertEqual(exported[0]["id"], 0)
        self.assertEqual(exported[0]["message-type"], "SESSION_START")
        self.assertEqual(exported[1]["id"], 1)
        self.assertEqual(exported[1]["message-type"], "FASTEST_LAP")

    async def test_message_with_single_driver(self):
        msg = RaceCtrlMsgBase(
            timestamp=8.88,
            message_type=MessageType.SESSION_END,
            involved_drivers=[1],
        )
        self.session_mgr.add_message(msg)

        # Stored in session
        self.assertIn(msg, self.session_mgr.messages)
        # Stored only in driver 1 manager
        self.assertIn(msg, self.driver1_mgr.messages)
        self.assertEqual(len(self.driver1_mgr.messages), 1)
        # Not stored in driver 2 manager
        self.assertEqual(len(self.driver2_mgr.messages), 0)

    async def test_to_json_exports_ids_and_data(self):
        msg1 = FastestLapRaceCtrlMsg(
            timestamp=5.0,
            driver_index=1,
            lap_time_ms=60000,
            lap_number=1,)
        self.session_mgr.add_message(msg1)
        exported = self.session_mgr.toJSON()

        self.assertEqual(exported[0]["id"], 0)
        self.assertEqual(exported[0]["message-type"], "FASTEST_LAP")

    async def test_to_json_with_driver_info_dict(self):
        msg1 = OvertakeRaceCtrlMsg(
            timestamp=9.0,
            overtaker_index=1,
            overtaken_index=2,
            lap_number=1)

        self.session_mgr.add_message(msg1)
        exported = self.session_mgr.toJSON(driver_info_dict=self.driver_info_dict)

        self.assertEqual(exported[0]["overtaker-info"]["name"], "Driver One")
        self.assertEqual(exported[0]["overtaker-info"]["team"], "Alpha")
        self.assertEqual(exported[0]["overtaker-info"]["driver-number"], 1)
        self.assertEqual(exported[0]["overtaken-info"]["name"], "Driver Two")
        self.assertEqual(exported[0]["overtaken-info"]["team"], "Beta")
        self.assertEqual(exported[0]["overtaken-info"]["driver-number"], 2)

    async def test_driver_message(self):
        msg = DriverPittingRaceCtrlMsg(
            timestamp=9.0,
            driver_index=1,
            lap_number=10,
            frame_id=100,
            car_laps=[10])
        self.driver1_mgr.add_message(msg)
        exported = self.session_mgr.toJSON(self.driver_info_dict)

        self.assertEqual(exported[0]["id"], 0)
        self.assertEqual(exported[0]["message-type"], "PITTING")
        self.assertEqual(exported[0]["lap-number"], 10)
        self.assertEqual(exported[0]["driver-info"]["name"], "Driver One")
        self.assertEqual(exported[0]["driver-info"]["team"], "Alpha")
        self.assertEqual(exported[0]["driver-info"]["driver-number"], 1)
        self.assertEqual(len(self.driver1_mgr.messages), 1)
        self.assertEqual(len(self.session_mgr.messages), 1)
        self.assertEqual(self.driver1_mgr.messages[0], self.session_mgr.messages[0])

    async def test_location_fields_absent_when_not_set(self):
        msg = DriverPittingRaceCtrlMsg(timestamp=1.0, driver_index=1, lap_number=5, frame_id=100, car_laps=[5])
        self.session_mgr.add_message(msg)
        exported = self.session_mgr.toJSON()[0]

        self.assertNotIn("lap-distance", exported)
        self.assertNotIn("segment-info", exported)
        self.assertNotIn("sector", exported)

    async def test_location_fields_present_when_lap_distance_set(self):
        msg = OvertakeRaceCtrlMsg(timestamp=2.0, overtaker_index=1, overtaken_index=2, lap_number=3)
        msg.lap_distance = 512.5
        msg.sector = "S2"
        # segment_info left as None — partial population still triggers the block
        self.session_mgr.add_message(msg)
        exported = self.session_mgr.toJSON()[0]

        self.assertIn("lap-distance", exported)
        self.assertIn("segment-info", exported)
        self.assertIn("sector", exported)
        self.assertAlmostEqual(exported["lap-distance"], 512.5)
        self.assertEqual(exported["sector"], "S2")
        self.assertIsNone(exported["segment-info"])


# -------------------------------------- MESSAGE IDS -------------------------------------------------------------------

@allure.epic("Session state")
@allure.feature("Race control messages")
@allure.story("Session and driver lists")
@allure.title("Message IDs start at 0 and go up by 1")
def test_message_ids_count_up_from_zero():
    """Two messages are added to an empty session.

    Expected: add_message() returns 0, then 1, and the messages are listed in that order."""
    session_mgr = SessionRaceControlManager()
    messages = [RaceCtrlMsgBase(timestamp=1.23, message_type=message_type, involved_drivers=[])
                for message_type in (MessageType.SESSION_START, MessageType.SESSION_END)]

    assert [session_mgr.add_message(message) for message in messages] == [0, 1]
    assert session_mgr.messages == messages

# -------------------------------------- FRAME AND CAR LAPS ------------------------------------------------------------

@allure.epic("Session state")
@allure.feature("Race control messages")
@allure.story("JSON")
@allure.title("toJSON() has the frame, and a lap per involved car")
def test_frame_and_car_laps_in_json():
    """An overtake on frame 108342 by car 4, on lap 12, on car 16, whose lap isn't known.

    Expected: frame-id, and car-laps in the same order as involved-drivers, with null for the unknown lap."""
    msg = OvertakeRaceCtrlMsg(timestamp=1.0, overtaker_index=4, overtaken_index=16, lap_number=12)
    msg.frame_id = 108342
    msg.car_laps = [12, None]

    exported = msg.toJSON()
    assert exported["frame-id"] == 108342
    assert exported["involved-drivers"] == [4, 16]
    assert exported["car-laps"] == [12, None]


# -------------------------------------- DRIVER'S OWN LAP --------------------------------------------------------------

@allure.epic("Session state")
@allure.feature("Race control messages")
@allure.story("MCP driver events")
@allure.title("MCP lap_num for car {driver_index}, car-laps {car_laps}: {expected}")
@pytest.mark.parametrize("driver_index, car_laps, expected", [
    (4, [12, 11], 12),
    (16, [12, 11], 11),
    (16, [12, None], 13),
    (16, None, 13),
])
async def test_mcp_driver_events_show_own_lap(driver_index, car_laps, expected):
    """Car 4 overtakes car 16 while the race leader is on lap 13. The MCP tool lists one driver's events.

    Expected: that driver's own lap, or the leader's lap if car-laps is missing or has no lap for the driver."""
    message = {"message-type": "OVERTAKE", "lap-number": 13, "involved-drivers": [4, 16]}
    if car_laps is not None:
        message["car-laps"] = car_laps
    dealer = AsyncMock()
    dealer.request.return_value = {"ok": True, "data": {"race-control": [message]}}

    rsp = await get_session_events_for_driver(dealer, logging.getLogger(__name__), driver_index)

    assert [msg["lap_num"] for msg in rsp["race_ctrl_msgs"]] == [expected]


# -------------------------------------- 2026 SEASON PACK EVENTS -------------------------------------------------------

_EVENT_HDR = struct.Struct("<HBBBBBQfIIBB")


def _event_packet(code: bytes, payload: bytes = b"") -> PacketEventData:
    """Build a parsed event packet carrying the given 4-byte code."""
    header = PacketHeader(_EVENT_HDR.pack(2025, 25, 1, 0, 1, 3, 42, 1.0, 7, 7, 0, 255))
    return PacketEventData(header, code + payload + b"\x00" * 32)


@pytest.mark.parametrize("code, expected_cls, expected_type", [
    (b"PMDI", PartialAeroModeDisabledRaceCtrlMsg, MessageType.PARTIAL_AERO_MODE_DISABLED),
    (b"OVEN", OvertakeModeEnabledRaceCtrlMsg, MessageType.OVERTAKE_MODE_ENABLED),
    (b"OVDI", OvertakeModeDisabledRaceCtrlMsg, MessageType.OVERTAKE_MODE_DISABLED),
])
def test_season8_no_payload_events_map_to_race_ctrl_messages(code, expected_cls, expected_type):
    msg = race_ctrl_event_msg_factory(_event_packet(code), lap_number=12)

    assert isinstance(msg, expected_cls)
    assert msg.message_type is expected_type
    # The frontend keys its detail renderers off this exact string
    assert msg.toJSON({})["message-type"] == str(expected_type)


@pytest.mark.parametrize("reason_byte, expected_reason", [
    (0, "Wet Track"),
    (1, "Safety Car Deployed"),
    (2, "Red Flag"),
])
def test_partial_aero_mode_enabled_maps_with_its_reason(reason_byte, expected_reason):
    msg = race_ctrl_event_msg_factory(_event_packet(b"PMEN", bytes([reason_byte])), lap_number=5)

    assert isinstance(msg, PartialAeroModeEnabledRaceCtrlMsg)
    assert msg.message_type is MessageType.PARTIAL_AERO_MODE_ENABLED
    assert msg.toJSON({})["reason"] == expected_reason


def test_partial_aero_mode_enabled_undeclared_reason_reaches_the_ui():
    # An undeclared reason must still render something meaningful rather than vanishing
    msg = race_ctrl_event_msg_factory(_event_packet(b"PMEN", b"\x63"), lap_number=5)

    assert msg.toJSON({})["reason"] == "Unknown (99)"


def test_overtake_mode_is_distinct_from_an_overtake():
    # OVERTAKE is one car passing another; OVERTAKE_MODE_* are session-wide toggles
    msg = race_ctrl_event_msg_factory(_event_packet(b"OVEN"), lap_number=1)

    assert msg.message_type is not MessageType.OVERTAKE
    assert msg.message_type is MessageType.OVERTAKE_MODE_ENABLED
