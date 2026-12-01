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
The forwarding tests are strict xfails until the backend does so.
"""

# Fixtures that take other fixtures as arguments are how pytest works, not shadowing
# pylint: disable=redefined-outer-name

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import ANY

import allure
import pytest

from apps.backend.intf_layer.ipc import handleUdpActionCodesChange
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib import button_debouncer
from lib.config import PngSettings
from lib.f1_types import TrackID, VisualTyreCompound
from lib.logger import PngLogger

from .harness import FakeSubsystem, InjectingTelemetryManager
from .packet_helpers import ALL_FORMATS, FIRST_SOFT_IDX, Packets, player

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
TYRE_DELTA_FIELD = "Network.udp_tyre_delta_action_code"
TYRE_DELTA_CODE = 3
DEBOUNCE_MS = 100

HUD_CODE = 7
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

# raises=AssertionError, so a crash or a missing fixture is still an error
FORWARDED_LATER = pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="HUD actions are still mapped in the backend, not forwarded as udp-action codes")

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
def debounce_ms(request: pytest.FixtureRequest) -> int:
    """0 unless a test passes @pytest.mark.parametrize("debounce_ms", [DEBOUNCE_MS], indirect=True)."""
    return getattr(request, "param", 0)


@pytest.fixture
def settings(bindings: Dict[str, int], debounce_ms: int) -> PngSettings:
    """Default settings with only the codes in bindings bound, and the button debounce set to debounce_ms."""
    sections: Dict[str, Dict[str, int]] = {"Network": {"udp_action_button_debounce_ms": debounce_ms}}
    for key, code in bindings.items():
        section, field = key.split(".")
        sections.setdefault(section, {})[field] = code
    return PngSettings(**sections)


class Clock:
    """The debouncer's clock, moved by hand."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Well above the window: the debouncer treats a code never pressed as last pressed at 0
        self.now = 1000.0
        monkeypatch.setattr(button_debouncer, "time", SimpleNamespace(time=lambda: self.now))

    def advance(self, ms: int) -> None:
        """Move the clock forward by ms."""
        self.now += ms / 1000.0


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replaces the debouncer's clock for the test."""
    return Clock(monkeypatch)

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


async def _press(manager: InjectingTelemetryManager, packets: Packets, *codes: int) -> None:
    """One BUTTON_STATUS event with codes pressed."""
    with allure.step(f"press UDP action codes {list(codes)}"):
        await manager.inject(packets.buttons(*codes, session_uid=UID))


def _forwarded(code: int) -> Tuple[str, str, Dict[str, Any]]:
    """The dealer fire that forwards code to the HUD. sent_ns only has to be present."""
    return ("hud", "udp-action", {"code": code, "sent_ns": ANY})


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


@allure.story("Debounce")
@allure.title("Two presses {gap_ms} ms apart, with a 100 ms debounce, send {expected_fires} tyre delta(s) "
              "(format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("debounce_ms", [DEBOUNCE_MS], indirect=True)
@pytest.mark.parametrize(("gap_ms", "expected_fires"), [(50, 1), (150, 2)])
async def test_debounce_window(manager: InjectingTelemetryManager, packets: Packets,
                               fake_subsystem: FakeSubsystem, clock: Clock,
                               gap_ms: int, expected_fires: int) -> None:
    """The tyre delta code is pressed twice, gap_ms apart, with a 100 ms debounce.

    Expected: inside the window the second press is dropped, so one fire. Past it, both presses fire.
    """
    await _player_on_softs(manager, packets)
    await _press(manager, packets, TYRE_DELTA_CODE)
    clock.advance(gap_ms)
    await _press(manager, packets, TYRE_DELTA_CODE)

    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE] * expected_fires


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


@FORWARDED_LATER
@allure.story("HUD forward")
@allure.title("{hud_field} on code 7 is forwarded to the HUD (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("hud_field", HUD_FIELDS, indirect=True)
async def test_hud_code_is_forwarded(manager: InjectingTelemetryManager, packets: Packets,
                                     fake_subsystem: FakeSubsystem) -> None:
    """A HUD action is bound to code 7, and code 7 is pressed.

    Expected: exactly one dealer fire, udp-action to the HUD with the code and a send time. No hud-*-notification
    fire, since the HUD maps the code to its action.
    """
    await _player_in_session(manager, packets)
    await _press(manager, packets, HUD_CODE)

    assert fake_subsystem.dealer.fires == [_forwarded(HUD_CODE)]


@FORWARDED_LATER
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


@FORWARDED_LATER
@allure.story("HUD forward")
@allure.title("A forwarded press is timed on perf_counter_ns (format {packet_format})")
@FORMAT_SWEEP
async def test_forward_send_time_uses_perf_counter(manager: InjectingTelemetryManager, packets: Packets,
                                                   fake_subsystem: FakeSubsystem) -> None:
    """Code 7 is pressed between two time.perf_counter_ns() readings.

    Expected: one dealer fire, whose sent_ns lies between the two readings. The HUD subtracts it from its own
    perf_counter_ns() to drop stale presses, so no other clock will do.
    """
    await _player_in_session(manager, packets)
    before = time.perf_counter_ns()
    await _press(manager, packets, HUD_CODE)
    after = time.perf_counter_ns()

    # Asserted first: unpacking an empty list raises ValueError, which the xfail does not accept
    assert len(fake_subsystem.dealer.fires) == 1
    [(_, _, payload)] = fake_subsystem.dealer.fires
    assert before <= payload["sent_ns"] <= after


@FORWARDED_LATER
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


@FORWARDED_LATER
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


@FORWARDED_LATER
@allure.story("Debounce")
@allure.title("A forwarded code pressed twice inside the debounce window is forwarded once (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("debounce_ms", [DEBOUNCE_MS], indirect=True)
async def test_forwarded_code_is_debounced(manager: InjectingTelemetryManager, packets: Packets,
                                           fake_subsystem: FakeSubsystem, clock: Clock) -> None:
    """Code 7 is pressed twice, 50 ms apart, with a 100 ms debounce.

    Expected: the second press is dropped, so exactly one udp-action fire to the HUD.
    """
    await _player_in_session(manager, packets)
    await _press(manager, packets, HUD_CODE)
    clock.advance(DEBOUNCE_MS // 2)
    await _press(manager, packets, HUD_CODE)

    assert fake_subsystem.dealer.fires == [_forwarded(HUD_CODE)]


@FORWARDED_LATER
@allure.story("Debounce")
@allure.title("The debounce is per code: tyre delta and a HUD code each get through once (format {packet_format})")
@FORMAT_SWEEP
@pytest.mark.parametrize("debounce_ms", [DEBOUNCE_MS], indirect=True)
@pytest.mark.parametrize("bindings", [TYRE_DELTA_AND_HUD], indirect=True)
async def test_debounce_is_per_code(manager: InjectingTelemetryManager, packets: Packets,
                                    fake_subsystem: FakeSubsystem, clock: Clock) -> None:
    """Tyre delta (code 3) and then the MFD toggle (code 7) are pressed in separate packets, and both again 50 ms
    later, with a 100 ms debounce.

    Expected: one tyre delta to the web app and one forward to the HUD. Code 3 does not debounce code 7, and each
    repeat is dropped.
    """
    await _player_on_softs(manager, packets)
    await _press(manager, packets, TYRE_DELTA_CODE)
    await _press(manager, packets, HUD_CODE)
    clock.advance(DEBOUNCE_MS // 2)
    await _press(manager, packets, TYRE_DELTA_CODE)
    await _press(manager, packets, HUD_CODE)

    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE, _forwarded(HUD_CODE)]
