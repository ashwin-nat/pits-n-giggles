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

import logging
import random
from typing import Union

import allure
import pytest

from lib.f1_types import (F1PacketBase, F1PacketType, PacketEventData,
                          PacketHeader, UnsupportedValueError)
from lib.f1_types.base_pkt import F1SubPacketBase
from lib.telemetry_manager.factory import PacketParserFactory
from tests.f1_types.tests_parser_base import F1TypesTest, assert_all_slots_set

pytestmark = [allure.epic("F1 types"), allure.feature("Event packet")]

Buttons = PacketEventData.Buttons
Collision = PacketEventData.Collision
CollisionSeverity = PacketEventData.Collision.CollisionSeverity


# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _make_event_header(game_year: int) -> PacketHeader:
    num_players = 24 if game_year >= 2026 else 22
    return F1TypesTest.getRandomHeader(F1PacketType.EVENT, game_year, num_players)


def _roundtrip(header: PacketHeader, collision: Collision) -> PacketEventData:
    """Serialize a Collision event to bytes and parse it back."""
    generated = PacketEventData.from_values(header, PacketEventData.EventPacketType.COLLISION, collision)
    raw = generated.to_bytes(include_header=True)
    parsed_header = PacketHeader(raw[:PacketHeader.PACKET_LEN])
    return PacketEventData(parsed_header, raw[PacketHeader.PACKET_LEN:])


# -------------------------------------- COLLISION (COLL) --------------------------------------------------------------

@allure.story("Collision")
@allure.title("A pre-2026 collision round-trips without a severity")
def test_collision_pre2026_roundtrip():
    """A 2025 collision is serialised and parsed back.

    Expected: both vehicle indices survive and the severity is None.
    """
    header = _make_event_header(game_year=25)
    v1 = random.randint(0, 21)
    v2 = random.randint(0, 21)

    collision = Collision.from_values(v1, v2, packet_format=2025)
    parsed = _roundtrip(header, collision)

    assert parsed.m_eventCode == PacketEventData.EventPacketType.COLLISION
    assert parsed.mEventDetails.m_vehicle_1_index == v1
    assert parsed.mEventDetails.m_vehicle_2_index == v2
    assert parsed.mEventDetails.m_severity is None
    assert parsed.toJSON() == {
        "event-string-code": "COLL",
        "event-details": {
            "vehicle-1-index": v1,
            "vehicle-2-index": v2,
            "severity": None,
        },
    }
    assert not hasattr(parsed, "__dict__")


@allure.story("Collision")
@allure.title("A 2026 collision round-trips with severity {severity}")
@pytest.mark.parametrize("severity", list(CollisionSeverity))
def test_collision_2026_roundtrip(severity: CollisionSeverity):
    """A 2026 collision is serialised and parsed back.

    Expected: both vehicle indices and the severity survive.
    """
    header = _make_event_header(game_year=26)
    v1 = random.randint(0, 23)
    v2 = random.randint(0, 23)

    collision = Collision.from_values(v1, v2, severity=severity, packet_format=2026)
    parsed = _roundtrip(header, collision)

    assert parsed.m_eventCode == PacketEventData.EventPacketType.COLLISION
    assert parsed.mEventDetails.m_vehicle_1_index == v1
    assert parsed.mEventDetails.m_vehicle_2_index == v2
    assert parsed.mEventDetails.m_severity == severity
    assert parsed.toJSON() == {
        "event-string-code": "COLL",
        "event-details": {
            "vehicle-1-index": v1,
            "vehicle-2-index": v2,
            "severity": str(severity),
        },
    }
    assert not hasattr(parsed, "__dict__")


# -------------------------------------- UNKNOWN EVENT CODES -----------------------------------------------------------

def _parse_event_code(code: bytes, game_year: int = 25) -> PacketEventData:
    """Build a raw event packet carrying an arbitrary 4-byte event code and parse it."""
    header = _make_event_header(game_year)
    return PacketEventData(header, code + b"\x00" * 32)


# str params: allure-pytest shows every bytes value as "<class 'bytes'>", so Allure 3 merges the cases as retries
@allure.story("Event codes")
@allure.title("Undeclared event code {code} is rejected")
@pytest.mark.parametrize("code", ["ZZZZ", "XYZW", "1234"])
def test_unknown_event_code_is_rejected(code):
    """An event packet carries an undeclared code.

    Expected: UnsupportedValueError, so no object is constructed.
    """
    # A PacketEventData is only meaningful if it identifies an event. An undeclared code
    # leaves nothing to act on, so the object must not be constructed at all
    with pytest.raises(UnsupportedValueError):
        _parse_event_code(code.encode("ascii"))


@allure.story("Event codes")
@allure.title("The rejection of event code {code} names the code")
@pytest.mark.parametrize("code", ["ZZZZ", "XYZW"])
def test_unknown_event_code_is_named_in_the_error(code):
    """An event packet carries an undeclared code.

    Expected: the error carries the code.
    """
    # The offending code has to reach the log, otherwise a newly added game event is
    # indistinguishable from silence
    with pytest.raises(UnsupportedValueError) as exc_info:
        _parse_event_code(code.encode("ascii"))

    assert exc_info.value.m_value == code
    assert code in str(exc_info.value)


@allure.story("Event codes")
@allure.title("A non-ASCII event code is rejected as unknown")
def test_non_ascii_event_code_is_rejected():
    """An event packet carries a corrupt, non-ASCII code.

    Expected: UnsupportedValueError, not UnicodeDecodeError.
    """
    # Decoded with errors='replace', so a corrupt code arrives as an ordinary unknown code
    # and is rejected the same way, rather than as a UnicodeDecodeError
    with pytest.raises(UnsupportedValueError):
        _parse_event_code(b"\xff\xfe\xfd\xfc")


@allure.story("Event codes")
@allure.title("The parser factory drops an unknown event code")
def test_unknown_event_code_does_not_pass_the_parser_factory():
    """An unknown event code is fed to the parser factory.

    Expected: None, with the code in the failure reason and nothing raised.
    """
    # The factory has to swallow it: an exception escaping here would kill the receive loop
    logger = logging.getLogger("tests_event_types")
    logger.addHandler(logging.NullHandler())
    factory = PacketParserFactory(set(F1PacketType), logger)

    header = _make_event_header(game_year=25)
    raw = header.to_bytes() + b"XYZW" + b"\x00" * 32

    assert factory.parse(raw) is None
    assert "XYZW" in factory.last_failure_reason


@allure.story("Event codes")
@allure.title("A declared event code parses")
def test_known_event_codes_are_unaffected():
    """An SSTA event is parsed.

    Expected: the session-started event type.
    """
    parsed = _parse_event_code(b"SSTA")

    assert parsed.m_eventCode == PacketEventData.EventPacketType.SESSION_STARTED
    assert not parsed.m_eventCode.is_unknown()


# -------------------------------------- PARTIAL AERO MODE ENABLED -----------------------------------------------------

PartialAeroModeEnabled = PacketEventData.PartialAeroModeEnabled
PartialAeroModeReason = PacketEventData.PartialAeroModeEnabled.Reason


def _roundtrip_partial_aero_mode(header: PacketHeader, reason_byte: int) -> PacketEventData:
    """Serialize a PartialAeroModeEnabled event to bytes and parse it back."""
    details = PartialAeroModeEnabled(bytes([reason_byte]), header.m_packetFormat)
    generated = PacketEventData.from_values(
        header, PacketEventData.EventPacketType.PARTIAL_AERO_MODE_ENABLED, details)
    raw = generated.to_bytes(include_header=True)
    parsed_header = PacketHeader(raw[:PacketHeader.PACKET_LEN])
    return PacketEventData(parsed_header, raw[PacketHeader.PACKET_LEN:])


@allure.story("Partial aero mode")
@allure.title("Partial aero mode reason {reason} round-trips")
@pytest.mark.parametrize("reason", [
    PartialAeroModeReason.WET_TRACK,
    PartialAeroModeReason.SAFETY_CAR_DEPLOYED,
    PartialAeroModeReason.RED_FLAG,
])
def test_partial_aero_mode_enabled_roundtrip(reason):
    """A partial aero mode event is serialised and parsed back.

    Expected: the declared reason survives.
    """
    parsed = _roundtrip_partial_aero_mode(_make_event_header(game_year=25), reason.value)

    assert parsed.m_eventCode == PacketEventData.EventPacketType.PARTIAL_AERO_MODE_ENABLED
    assert parsed.mEventDetails.m_reason == reason
    assert not parsed.mEventDetails.m_reason.is_unknown()
    assert parsed.toJSON() == {
        "event-string-code": "PMEN",
        "event-details": {"reason": str(reason)},
    }
    assert not hasattr(parsed, "__dict__")


@allure.story("Partial aero mode")
@allure.title("Undeclared partial aero mode reason {reason_byte} round-trips")
@pytest.mark.parametrize("reason_byte", [3, 9, 200])
def test_partial_aero_mode_enabled_unknown_reason_roundtrips(reason_byte):
    """A partial aero mode event carries an undeclared reason.

    Expected: UNKNOWN, which serialises back to the original byte.
    """
    # An undeclared reason must survive the round trip as the byte that arrived, not
    # collapse onto the UNKNOWN sentinel's own value
    parsed = _roundtrip_partial_aero_mode(_make_event_header(game_year=25), reason_byte)

    assert parsed.mEventDetails.m_reason == PartialAeroModeReason.UNKNOWN
    assert parsed.mEventDetails.m_reason.is_unknown()
    assert parsed.mEventDetails.m_reason.raw_value == reason_byte
    assert parsed.mEventDetails.to_bytes(2025) == bytes([reason_byte])


@allure.story("Event codes")
@allure.title("Event {code} parses with no payload")
@pytest.mark.parametrize("code, event_type", [
    ("PMDI", PacketEventData.EventPacketType.PARTIAL_AERO_MODE_DISABLED),
    ("OVEN", PacketEventData.EventPacketType.OVERTAKE_MODE_ENABLED),
    ("OVDI", PacketEventData.EventPacketType.OVERTAKE_MODE_DISABLED),
])
def test_new_no_payload_events_parse(code, event_type):
    """An event without a payload is parsed.

    Expected: its event type, with no details.
    """
    header = _make_event_header(game_year=25)
    parsed = PacketEventData(header, code.encode("ascii") + b"\x00" * 32)

    assert parsed.m_eventCode == event_type
    assert not parsed.m_eventCode.is_unknown()
    assert parsed.mEventDetails is None
    assert parsed.toJSON() == {"event-string-code": code, "event-details": None}


# -------------------------------------- from_values -------------------------------------------------------------------

def _assert_fully_built(obj: Union[F1SubPacketBase, F1PacketBase]):
    assert_all_slots_set(obj)
    obj.toJSON()


@allure.story("from_values")
@allure.title("Flashback.from_values builds a complete object")
def test_flashback_from_values():
    """A flashback is built from a frame identifier.

    Expected: every slot set, with session time 0.
    """
    flashback = PacketEventData.Flashback.from_values(frame_identifier=4321)

    assert flashback.flashbackFrameIdentifier == 4321
    assert flashback.flashbackSessionTime == 0.0
    _assert_fully_built(flashback)


@allure.story("from_values")
@allure.title("Overtake.from_values builds a complete object")
def test_overtake_from_values():
    """An overtake is built from two vehicle indices.

    Expected: every slot set, with the given indices.
    """
    overtake = PacketEventData.Overtake.from_values(overtaking_vehicle_idx=3, being_overtaken_vehicle_idx=7)

    assert (overtake.overtakingVehicleIdx, overtake.beingOvertakenVehicleIdx) == (3, 7)
    _assert_fully_built(overtake)


@allure.story("from_values")
@allure.title("SpeedTrap.from_values builds a complete object")
def test_speed_trap_from_values():
    """A speed trap is built from a vehicle index and a speed.

    Expected: every slot set, with neutral defaults.
    """
    speed_trap = PacketEventData.SpeedTrap.from_values(vehicle_idx=5, speed=321.5)

    assert (speed_trap.vehicleIdx, speed_trap.speed) == (5, 321.5)
    assert speed_trap.isOverallFastestInSession is False
    assert speed_trap.isDriverFastestInSession is False
    assert speed_trap.fastestVehicleIdxInSession == 255
    _assert_fully_built(speed_trap)


@allure.story("from_values")
@allure.title("SpeedTrap.from_values stores the speed as float32")
def test_speed_trap_from_values_reads_speed_back_as_float32():
    """A speed with no exact float32 form is used.

    Expected: the object equals one parsed from the same wire bytes.
    """
    # The same value a parsed packet carries, so from_values objects compare equal to parsed ones
    speed_trap = PacketEventData.SpeedTrap.from_values(vehicle_idx=5, speed=321.7)

    wire = PacketEventData.SpeedTrap.COMPILED_PACKET_STRUCT.pack(5, 321.7, 0, 0, 255, 0.0)
    assert speed_trap == PacketEventData.SpeedTrap(wire, 2025)
    assert speed_trap.speed != 321.7


@allure.story("from_values")
@allure.title("Retirement.from_values builds a complete object for format {packet_format}")
@pytest.mark.parametrize("packet_format", [2024, 2025])
def test_retirement_from_values(packet_format):
    """A retirement is built from a vehicle index.

    Expected: every slot set, with reason INVALID.
    """
    retirement = PacketEventData.Retirement.from_values(vehicle_idx=9, packet_format=packet_format)

    assert retirement.vehicleIdx == 9
    assert retirement.m_reason == PacketEventData.Retirement.Reason.INVALID
    _assert_fully_built(retirement)


# -------------------------------------- BUTTONS (BUTN) ----------------------------------------------------------------

ALL_UDP_STATUS = 0xFFF00000
NON_UDP_STATUS = 0x000FFFFF


@allure.story("Buttons")
@allure.title("A button status round-trips for game year {game_year}")
@pytest.mark.parametrize("game_year", [23, 24, 25, 26])
def test_buttons_from_status_roundtrip(game_year):
    """A status with a UDP action bit and a pad button is serialised and parsed back.

    Expected: the same status.
    """
    header = _make_event_header(game_year)
    status = Buttons.udp_action_flag(5) | Buttons.ButtonFlag.CROSS_A.value
    generated = PacketEventData.from_values(header, PacketEventData.EventPacketType.BUTTON_STATUS,
                                            Buttons.from_status(status))

    raw = generated.to_bytes(include_header=True)
    parsed = PacketEventData(PacketHeader(raw[:PacketHeader.PACKET_LEN]), raw[PacketHeader.PACKET_LEN:])

    assert parsed.m_eventCode == PacketEventData.EventPacketType.BUTTON_STATUS
    assert parsed.mEventDetails == generated.mEventDetails
    assert parsed.mEventDetails.isUDPActionPressed(5)


@allure.story("Buttons")
@allure.title("Status {status} presses UDP actions {expected}")
@pytest.mark.parametrize("status, expected", [
    (0, []),
    (0x01000000, [5]),
    (0x80100001, [1, 12]),
    (0x12400000, [3, 6, 9]),
    (ALL_UDP_STATUS, list(range(1, 13))),
    (NON_UDP_STATUS, []),
])
def test_pressed_udp_actions(status, expected):
    """The UDP action codes are read from a button status.

    Expected: only the codes whose bits are set, lowest first.
    """
    assert list(Buttons.from_status(status).pressed_udp_actions()) == expected


@allure.story("Buttons")
@allure.title("Status {status} lists pressed buttons {expected}")
@pytest.mark.parametrize("status, expected", [
    (0, []),
    (0x00000004, ["CIRCLE_B"]),
    (0x01000001, ["CROSS_A", "UDP_ACTION_5"]),
    (0x80080000, ["SPECIAL", "UDP_ACTION_12"]),
])
def test_pressed_matches_str(status, expected):
    """The pressed buttons are listed and printed.

    Expected: pressed_buttons() yields them lowest bit first, and str() names exactly those.
    """
    buttons = Buttons.from_status(status)

    assert [button.name for button in buttons.pressed_buttons()] == expected
    assert str(buttons) == f"Pressed Buttons: [{', '.join(expected)}] Raw = (0x{status:08X})"


@allure.story("Buttons")
@allure.title("UDP action {code} has the same bit in udp_action_flag and ButtonFlag")
@pytest.mark.parametrize("code", list(range(1, 13)))
def test_udp_action_flag_matches_enum(code):
    """The computed UDP action bit is compared with the declared one.

    Expected: they are equal.
    """
    assert Buttons.udp_action_flag(code) == Buttons.ButtonFlag[f"UDP_ACTION_{code}"].value


@allure.story("Buttons")
@allure.title("UDP action code {code} is out of range")
@pytest.mark.parametrize("code", [-1, 0, 13])
def test_udp_action_code_out_of_range(code):
    """A code outside 1-12 is turned into a flag and checked for a press.

    Expected: ValueError from both.
    """
    with pytest.raises(ValueError):
        Buttons.udp_action_flag(code)
    with pytest.raises(ValueError):
        Buttons.from_status(ALL_UDP_STATUS).isUDPActionPressed(code)
