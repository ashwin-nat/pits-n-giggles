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

"""UDP action buttons.

A BUTTON_STATUS event carries the pressed UDP action codes. Tyre delta is bound to a code in the Network
settings, and a press sends the deltas to the web app. The backend forwards every other pressed code to the HUD.
"""

# Fixtures that take other fixtures as arguments are how pytest works, not shadowing
# pylint: disable=redefined-outer-name

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Any, Dict, List, Optional, Tuple

import allure
import pytest

from apps.backend.intf_layer.ipc import handleUdpActionCodesChange
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib.config import PngSettings
from lib.f1_types import PacketEventData, TrackID, VisualTyreCompound
from lib.logger import PngLogger

from .harness import FakeSubsystem, InjectingTelemetryManager
from .packet_helpers import ALL_FORMATS, FIRST_SOFT_IDX, Packets, player

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

Buttons = PacketEventData.Buttons

UID = 100
TYRE_DELTA_FIELD = "Network.udp_tyre_delta_action_code"
TYRE_DELTA_CODE = 3

HUD_CODE = 7
# F1 25/26 report UDP action 1 as pressed in almost every BUTTON_STATUS event
STUCK_CODE = 1
# A face button going down and up, which sends a BUTTON_STATUS event each time
FACE_CHURN = [0, Buttons.ButtonFlag.CROSS_A.value, 0, Buttons.ButtonFlag.CROSS_A.value]
TYRE_DELTA_AND_HUD = pytest.param(
    {TYRE_DELTA_FIELD: TYRE_DELTA_CODE, "HUD.mfd_toggle_udp_action_code": HUD_CODE}, id="tyre-delta-and-mfd-toggle")

HUD_FIELDS = [
    "toggle_overlays_udp_action_code",
    "cycle_mfd_udp_action_code",
    "prev_mfd_page_udp_action_code",
    "mfd_interaction_udp_action_code",
    "lap_timer_toggle_udp_action_code",
    "timing_tower_toggle_udp_action_code",
    "mfd_toggle_udp_action_code",
    "track_radar_overlay_toggle_udp_action_code",
    "input_overlay_toggle_udp_action_code",
    "input_overlay_ref_cycle_udp_action_code",
    "hud_overlay_toggle_udp_action_code",
    "circuit_info_toggle_udp_action_code",
    "pu_toggle_udp_action_code",
]

# A distinct delta per compound, so the payload shows which sets were picked
LAP_DELTAS_MS = {
    VisualTyreCompound.SOFT: 0,
    VisualTyreCompound.MEDIUM: 300,
    VisualTyreCompound.HARD: 600,
    VisualTyreCompound.INTER: 1700,
    VisualTyreCompound.WET: 4200,
}

# Soft fitted: the deltas to the wet and inter sets, in that order
TYRE_DELTA_FIRE: Tuple[str, str, Dict[str, Any]] = ("web", "frontend-update", {
    "message-type": "tyre-delta-v2",
    "message": {
        "curr-tyre-type": "Slick",
        "tyre-delta-messages": [
            {"curr-tyre-type": "Slick", "other-tyre-type": "Wet", "tyre-delta": 4.2},
            {"curr-tyre-type": "Slick", "other-tyre-type": "Intermediate", "tyre-delta": 1.7},
        ],
    },
})

FORMAT_SWEEP = pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)

pytestmark = allure.feature("UDP actions")

# ------------------------- FIXTURES -----------------------------------------------------------------------------------

@pytest.fixture
def hud_field(request: pytest.FixtureRequest) -> Optional[str]:
    """None unless a test passes HUD settings field names, indirect."""
    return getattr(request, "param", None)


@pytest.fixture
def bindings(request: pytest.FixtureRequest, hud_field: Optional[str]) -> Dict[str, int]:
    """{"<section>.<field>": code}. A test's own bindings (indirect), else hud_field on HUD_CODE, else tyre delta
    on TYRE_DELTA_CODE."""
    if hasattr(request, "param"):
        return request.param
    if hud_field:
        return {f"HUD.{hud_field}": HUD_CODE}
    return {TYRE_DELTA_FIELD: TYRE_DELTA_CODE}


@pytest.fixture
def settings(bindings: Dict[str, int]) -> PngSettings:
    """Default settings with only the codes in bindings bound."""
    sections: Dict[str, Dict[str, int]] = {}
    for key, code in bindings.items():
        section, field = key.split(".")
        sections.setdefault(section, {})[field] = code
    return PngSettings(**sections)

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def _player_in_session(manager: InjectingTelemetryManager, packets: Packets,
                             session_type: str = "RACE") -> None:
    """A session_type session with the player in car 0, no tyre sets yet."""
    await manager.inject(packets.session(session_uid=UID, session_type=session_type, track=TrackID.Silverstone,
                                         total_laps=5, track_length=5891))
    await manager.inject(packets.participants(player("Player"), session_uid=UID))


async def _player_on_softs(manager: InjectingTelemetryManager, packets: Packets,
                           session_type: str = "RACE") -> None:
    """The player in a session_type session, with a soft set fitted and LAP_DELTAS_MS to the other sets."""
    await _player_in_session(manager, packets, session_type)
    await manager.inject(packets.tyre_sets(car_idx=0, fitted_idx=FIRST_SOFT_IDX, lap_deltas_ms=LAP_DELTAS_MS,
                                           session_uid=UID))


async def _press(manager: InjectingTelemetryManager, packets: Packets, *codes: int, pad_status: int = 0) -> None:
    """One BUTTON_STATUS event with codes pressed, plus the non-UDP bits in pad_status."""
    with allure.step(f"press UDP action codes {list(codes)}, pad status {pad_status:#x}"):
        await manager.inject(packets.buttons(*codes, session_uid=UID, pad_status=pad_status))


def _forwarded(code: int) -> Tuple[str, str, Dict[str, Any]]:
    """The dealer fire that forwards code to the HUD."""
    return ("hud", "udp-action", {"code": code})


def _dispatch(code: int) -> Tuple[str, str, Dict[str, Any]]:
    """The dealer fire one press of code makes: the tyre delta to the web app, anything else to the HUD."""
    return TYRE_DELTA_FIRE if code == TYRE_DELTA_CODE else _forwarded(code)


def _web_fires(fake_subsystem: FakeSubsystem) -> List[Tuple[str, str, Dict[str, Any]]]:
    """The dealer fires that went to the web app, in order."""
    return [fire for fire in fake_subsystem.dealer.fires if fire[0] == "web"]

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Tyre delta")
@allure.title("Tyre delta in {session_type} sends the deltas to the web app (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("session_type", ["PRACTICE_1", "QUALIFYING_1", "RACE"])
async def test_tyre_delta_sends_deltas_to_web(manager: InjectingTelemetryManager, packets: Packets,
                                              fake_subsystem: FakeSubsystem, session_type: str) -> None:
    """The player is on softs, and the tyre delta code is pressed.

    Expected: exactly one dealer fire, to the web app, carrying the deltas to the wet and inter sets. No fire
    goes to the HUD.
    """
    await _player_on_softs(manager, packets, session_type)
    await _press(manager, packets, TYRE_DELTA_CODE)

    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE]


@allure.story("Tyre delta")
@allure.title("Tyre delta in time trial sends nothing (format {packet_format})")
@FORMAT_SWEEP
async def test_tyre_delta_in_time_trial_sends_nothing(manager: InjectingTelemetryManager, packets: Packets,
                                                      fake_subsystem: FakeSubsystem) -> None:
    """The player is on softs in time trial, and the tyre delta code is pressed.

    Expected: no dealer fire. Tyre deltas do not apply in time trial.
    """
    await _player_on_softs(manager, packets, "TIME_TRIAL")
    await _press(manager, packets, TYRE_DELTA_CODE)

    assert not fake_subsystem.dealer.fires


@allure.story("Tyre delta")
@allure.title("Tyre delta before any tyre sets packet sends nothing (format {packet_format})")
@FORMAT_SWEEP
async def test_tyre_delta_before_tyre_sets_sends_nothing(manager: InjectingTelemetryManager, packets: Packets,
                                                         fake_subsystem: FakeSubsystem) -> None:
    """The player is in a race but no TYRE_SETS packet has arrived, and the tyre delta code is pressed.

    Expected: no dealer fire, since there are no deltas to send.
    """
    await _player_in_session(manager, packets)
    await _press(manager, packets, TYRE_DELTA_CODE)

    assert not fake_subsystem.dealer.fires


@allure.story("Live config change")
@allure.title("Tyre delta rebound to code 9 fires on code 9 and no longer on code 3 (format {packet_format})")
@FORMAT_SWEEP
async def test_live_rebind_takes_effect(manager: InjectingTelemetryManager, packets: Packets, logger: PngLogger,
                                        handler: F1TelemetryHandler, fake_subsystem: FakeSubsystem) -> None:
    """Tyre delta starts on code 3 and is rebound to code 9 by a udp-action-codes-change command, as the launcher
    sends on a settings change. Then code 3 and code 9 are pressed, in separate packets.

    Expected: a success reply. Code 3 is released, so its press sends nothing to the web app, and code 9 then sends
    one tyre delta there, without a restart.
    """
    await _player_on_softs(manager, packets)
    rsp = await handleUdpActionCodesChange({"changes": {"udp_tyre_delta_action_code": 9}}, logger, handler)
    assert rsp == {"status": "success"}

    await _press(manager, packets, TYRE_DELTA_CODE)
    assert not _web_fires(fake_subsystem)
    await _press(manager, packets, 9)
    assert _web_fires(fake_subsystem) == [TYRE_DELTA_FIRE]


@allure.story("Live config change")
@allure.title("A rebind naming an unknown field is refused and changes nothing (format {packet_format})")
@FORMAT_SWEEP
async def test_rebind_with_unknown_field_changes_nothing(manager: InjectingTelemetryManager, packets: Packets,
                                                         logger: PngLogger, handler: F1TelemetryHandler,
                                                         fake_subsystem: FakeSubsystem) -> None:
    """A udp-action-codes-change command moves tyre delta to code 9 and also names a field the backend does not
    have. Then code 3 and code 9 are pressed, in separate packets.

    Expected: a failure reply, and tyre delta still on code 3. Its press sends one tyre delta to the web app, and
    code 9 then sends it nothing more.
    """
    await _player_on_softs(manager, packets)
    rsp = await handleUdpActionCodesChange(
        {"changes": {"udp_tyre_delta_action_code": 9, "no_such_udp_action_code": 5}}, logger, handler)
    assert rsp["status"] == "failure"

    await _press(manager, packets, TYRE_DELTA_CODE)
    assert _web_fires(fake_subsystem) == [TYRE_DELTA_FIRE]
    await _press(manager, packets, 9)
    assert _web_fires(fake_subsystem) == [TYRE_DELTA_FIRE]


@allure.story("HUD forward")
@allure.title("{hud_field} on code 7 is forwarded to the HUD (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("hud_field", HUD_FIELDS, indirect=True)
async def test_hud_code_is_forwarded(manager: InjectingTelemetryManager, packets: Packets,
                                     fake_subsystem: FakeSubsystem) -> None:
    """A HUD action is bound to code 7, and code 7 is pressed.

    Expected: exactly one dealer fire, udp-action to the HUD with the code. No hud-*-notification
    fire, since the HUD maps the code to its action.
    """
    await _player_in_session(manager, packets)
    await _press(manager, packets, HUD_CODE)

    assert fake_subsystem.dealer.fires == [_forwarded(HUD_CODE)]


@allure.story("HUD forward")
@allure.title("A code bound to nothing is forwarded to the HUD (format {packet_format})")
@FORMAT_SWEEP
async def test_unbound_code_is_forwarded(manager: InjectingTelemetryManager, packets: Packets,
                                         fake_subsystem: FakeSubsystem) -> None:
    """Only tyre delta is bound, on code 3, and code 7 is pressed.

    Expected: exactly one dealer fire, udp-action to the HUD. The backend does not know the HUD's bindings.
    """
    await _player_in_session(manager, packets)
    await _press(manager, packets, HUD_CODE)

    assert fake_subsystem.dealer.fires == [_forwarded(HUD_CODE)]


@allure.story("Multi-bit")
@allure.title("Tyre delta and a HUD code in one packet are both handled (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("bindings", [TYRE_DELTA_AND_HUD], indirect=True)
async def test_local_and_hud_codes_in_one_packet(manager: InjectingTelemetryManager, packets: Packets,
                                                 fake_subsystem: FakeSubsystem) -> None:
    """Tyre delta is on code 3 and the MFD toggle on code 7, and one packet has both pressed.

    Expected: the tyre delta goes to the web app and code 7 is forwarded to the HUD, in code order.
    """
    await _player_on_softs(manager, packets)
    await _press(manager, packets, TYRE_DELTA_CODE, HUD_CODE)

    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE, _forwarded(HUD_CODE)]


@allure.story("Live config change")
@allure.title("The code tyre delta was moved off is forwarded to the HUD (format {packet_format})")
@FORMAT_SWEEP
async def test_released_code_is_forwarded(manager: InjectingTelemetryManager, packets: Packets, logger: PngLogger,
                                          handler: F1TelemetryHandler, fake_subsystem: FakeSubsystem) -> None:
    """Tyre delta starts on code 3, is rebound to code 9 by a udp-action-codes-change command, and code 3 is
    pressed.

    Expected: exactly one dealer fire, udp-action to the HUD with code 3.
    """
    await _player_on_softs(manager, packets)
    await handleUdpActionCodesChange({"changes": {"udp_tyre_delta_action_code": 9}}, logger, handler)
    await _press(manager, packets, TYRE_DELTA_CODE)

    assert fake_subsystem.dealer.fires == [_forwarded(TYRE_DELTA_CODE)]


@allure.story("Rising edge")
@allure.title("Code 1 stuck on across face-button churn is forwarded once (format {packet_format})")
@FORMAT_SWEEP
async def test_stuck_code_is_forwarded_once(manager: InjectingTelemetryManager, packets: Packets,
                                            fake_subsystem: FakeSubsystem) -> None:
    """Code 1 stays set in four BUTTON_STATUS events while CROSS goes down and up, as F1 25 and F1 26 send it.

    Expected: one udp-action forward of code 1, on the first event. A code that stays set is not pressed again.
    """
    await _player_in_session(manager, packets)
    for pad_status in FACE_CHURN:
        await _press(manager, packets, STUCK_CODE, pad_status=pad_status)

    assert fake_subsystem.dealer.fires == [_forwarded(STUCK_CODE)]


@allure.story("Rising edge")
@allure.title("Code {code} held across three events dispatches once (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("bindings", [TYRE_DELTA_AND_HUD], indirect=True)
@pytest.mark.parametrize("code", [TYRE_DELTA_CODE, HUD_CODE])
async def test_held_code_dispatches_once(manager: InjectingTelemetryManager, packets: Packets,
                                         fake_subsystem: FakeSubsystem, code: int) -> None:
    """Tyre delta is on code 3 and the MFD toggle on code 7. code stays set in three BUTTON_STATUS events while
    CROSS goes down and up.

    Expected: one dispatch, on the first event: the tyre delta to the web app for code 3, a forward to the HUD
    for code 7.
    """
    await _player_on_softs(manager, packets)
    for pad_status in FACE_CHURN[:3]:
        await _press(manager, packets, code, pad_status=pad_status)

    assert fake_subsystem.dealer.fires == [_dispatch(code)]


@allure.story("Rising edge")
@allure.title("Code {code} pressed, released and pressed again dispatches twice (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("bindings", [TYRE_DELTA_AND_HUD], indirect=True)
@pytest.mark.parametrize("code", [TYRE_DELTA_CODE, HUD_CODE])
async def test_press_release_press_dispatches_twice(manager: InjectingTelemetryManager, packets: Packets,
                                                    fake_subsystem: FakeSubsystem, code: int) -> None:
    """Tyre delta is on code 3 and the MFD toggle on code 7. code is pressed, released (an event with no UDP
    action set) and pressed again.

    Expected: two dispatches, one per press.
    """
    await _player_on_softs(manager, packets)
    await _press(manager, packets, code)
    await _press(manager, packets)
    await _press(manager, packets, code)

    assert fake_subsystem.dealer.fires == [_dispatch(code)] * 2


@allure.story("Rising edge")
@allure.title("A HUD code pressed while tyre delta is held is forwarded (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("bindings", [TYRE_DELTA_AND_HUD], indirect=True)
async def test_held_code_does_not_block_another(manager: InjectingTelemetryManager, packets: Packets,
                                                fake_subsystem: FakeSubsystem) -> None:
    """Tyre delta is on code 3 and the MFD toggle on code 7. Code 3 is pressed, then code 7 goes down while code 3
    is still held.

    Expected: one tyre delta to the web app, then one forward of code 7 to the HUD. The held code 3 is not sent
    again.
    """
    await _player_on_softs(manager, packets)
    await _press(manager, packets, TYRE_DELTA_CODE)
    await _press(manager, packets, TYRE_DELTA_CODE, HUD_CODE)

    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE, _forwarded(HUD_CODE)]
