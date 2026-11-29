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

"""UDP action buttons the backend handles itself.

A BUTTON_STATUS event carries the pressed UDP action codes. Tyre delta is bound to a code in the Network
settings, and a press sends the deltas to the web app. These rows hold for every later dispatch change.
"""

# Fixtures that take other fixtures as arguments are how pytest works, not shadowing
# pylint: disable=redefined-outer-name

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from types import SimpleNamespace
from typing import Any, Dict, Tuple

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
def bindings(request: pytest.FixtureRequest) -> Dict[str, int]:
    """{"<section>.<field>": code}. Tyre delta on TYRE_DELTA_CODE unless a test passes its own, indirect."""
    return getattr(request, "param", {TYRE_DELTA_FIELD: TYRE_DELTA_CODE})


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


@allure.story("Live rebind")
@allure.title("Tyre delta rebound to code 9 fires on code 9 and no longer on code 3 (format {packet_format})")
@FORMAT_SWEEP
async def test_live_rebind_takes_effect(manager: InjectingTelemetryManager, packets: Packets, logger: PngLogger,
                                        handler: F1TelemetryHandler, fake_subsystem: FakeSubsystem) -> None:
    """Tyre delta starts on code 3 and is rebound to code 9 by a udp-action-codes-change command, as the launcher
    sends on a settings change. Then code 3 and code 9 are pressed, in separate packets.

    Expected: a success reply. Code 3 is released, so its press sends nothing, and code 9 then sends one tyre delta
    to the web app, without a restart.
    """
    await _player_on_softs(manager, packets)
    rsp = await handleUdpActionCodesChange({"changes": {"udp_tyre_delta_action_code": 9}}, logger, handler)
    assert rsp == {"status": "success"}

    await _press(manager, packets, TYRE_DELTA_CODE)
    assert not fake_subsystem.dealer.fires
    await _press(manager, packets, 9)
    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE]


@allure.story("Live rebind")
@allure.title("A rebind naming an unknown field is refused and changes nothing (format {packet_format})")
@FORMAT_SWEEP
async def test_rebind_with_unknown_field_changes_nothing(manager: InjectingTelemetryManager, packets: Packets,
                                                         logger: PngLogger, handler: F1TelemetryHandler,
                                                         fake_subsystem: FakeSubsystem) -> None:
    """A udp-action-codes-change command moves tyre delta to code 9 and also names a field the backend does not
    have. Then code 3 and code 9 are pressed, in separate packets.

    Expected: a failure reply, and tyre delta still on code 3. Its press sends one tyre delta, and code 9 then sends
    nothing.
    """
    await _player_on_softs(manager, packets)
    rsp = await handleUdpActionCodesChange(
        {"changes": {"udp_tyre_delta_action_code": 9, "no_such_udp_action_code": 5}}, logger, handler)
    assert rsp["status"] == "failure"

    await _press(manager, packets, TYRE_DELTA_CODE)
    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE]
    await _press(manager, packets, 9)
    assert fake_subsystem.dealer.fires == [TYRE_DELTA_FIRE]
