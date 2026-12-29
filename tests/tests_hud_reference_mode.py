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

"""Input overlay reference lap: the mode cycle, and when the HUD fetches the lap."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from typing import Any, Dict, Optional

import allure
import pytest

from apps.common.constants import ReferenceMode
from apps.hud.common import next_reference_mode
from apps.hud.reference_tracker import ReferenceFetch, ReferenceTracker

pytestmark = allure.feature("Input overlay reference lap")

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

PLAYER = {"driver-index": 0, "lap-number": 5, "lap-time-ms": 89_500}
NORRIS = {"driver-index": 1, "lap-number": 5, "lap-time-ms": 89_000}
VERSTAPPEN = {"driver-index": 2, "lap-number": 8, "lap-time-ms": 88_500}
LAP_ERROR = {"ok": False, "error_code": "LAP_INCOMPLETE"}
NO_REPLY = {"status": "error", "reason": "timeout"}

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _laps(sb: Optional[Dict[str, int]], pb: Optional[Dict[str, int]] = None) -> Dict[str, Optional[Dict[str, int]]]:
    """A reference-laps-update message."""
    return {"pb": pb, "sb": sb}

def _reply(lap: Dict[str, int]) -> Dict[str, Any]:
    """A successful reference-lap-request reply."""
    return {"ok": True, "data": {**lap, "throttle": [0.0, 100.0]}}

def _press_to_sb(tracker: ReferenceTracker) -> ReferenceFetch:
    """Press the button from off to session best, leaving its fetch running."""
    with allure.step("Press to session best"):
        tracker.next_mode()
        fetch = tracker.next_mode()
        assert fetch.mode == ReferenceMode.SB
        return fetch

def _showing(lap: Dict[str, int]) -> ReferenceTracker:
    """A tracker in session best mode, showing lap."""
    tracker = ReferenceTracker()
    fetch = _press_to_sb(tracker)
    with allure.step(f"The reply has {lap}"):
        assert tracker.finish(fetch, _reply(lap))
    return tracker

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Mode cycle")
@allure.title("mode={mode}, time trial={is_tt} -> {expected}")
@pytest.mark.parametrize("mode, is_tt, expected", [
    ("off", False, "pb"),
    ("pb", False, "sb"),
    ("sb", False, "off"),
    ("off", True, "sb"),
    ("sb", True, "off"),
])
def test_next_reference_mode(mode: str, is_tt: bool, expected: str):
    """Pressing the cycle button goes off, PB, SB, off. In Time Trial there is no PB, so off goes to SB."""
    assert next_reference_mode(ReferenceMode(mode), is_tt) == ReferenceMode(expected)


@allure.story("Auto-update")
@allure.title("A new session best is fetched once and replaces the old one")
def test_new_session_best_is_fetched_once():
    """Norris's lap is shown as the session best. The updates then name Verstappen's lap, twice before the reply and
    once after.

    Expected: nothing is fetched while Norris holds it. Verstappen's lap is fetched once, with the same seq, and goes to
    the overlay."""
    tracker = _showing(NORRIS)

    with allure.step("Norris still holds it: no fetch"):
        assert tracker.check_laps(_laps(NORRIS)) is None

    with allure.step("Verstappen beats it: one fetch"):
        fetch = tracker.check_laps(_laps(VERSTAPPEN))
        assert fetch == ReferenceFetch(ReferenceMode.SB, 2, VERSTAPPEN)
        assert tracker.check_laps(_laps(VERSTAPPEN)) is None

    with allure.step("The reply is shown, and nothing more is fetched"):
        assert tracker.finish(fetch, _reply(VERSTAPPEN))
        assert tracker.check_laps(_laps(VERSTAPPEN)) is None


@allure.story("Auto-update")
@allure.title("Only the selected mode's lap counts")
def test_other_mode_is_ignored():
    """The session best is selected and shown, and the player sets a new personal best. The button then goes to off.

    Expected: neither the personal best, nor any lap while the mode is off, is fetched."""
    tracker = _showing(NORRIS)

    with allure.step("New personal best: no fetch"):
        assert tracker.check_laps(_laps(NORRIS, pb=PLAYER)) is None

    with allure.step("Mode off, new session best: no fetch"):
        assert tracker.next_mode().mode == ReferenceMode.OFF
        assert tracker.check_laps(_laps(VERSTAPPEN, pb=PLAYER)) is None


@allure.story("Auto-update")
@pytest.mark.parametrize("changed", [{"lap-time-ms": 89_700}, {"lap-number": 6}, {"driver-index": 3}])
@allure.title("A change in {changed} is a new lap, even a slower one")
def test_any_difference_is_a_new_lap(changed: Dict[str, int]):
    """The session best's time, lap number or car changes, as after a flashback or a deleted lap.

    Expected: the new lap is fetched."""
    tracker = _showing(NORRIS)
    lap = {**NORRIS, **changed}

    with allure.step(f"The session best is now {lap}"):
        assert tracker.check_laps(_laps(lap)).lap == lap


@allure.story("Auto-update")
@allure.title("With no best lap named, the shown one stays")
def test_no_best_lap_keeps_the_shown_one():
    """The update has null for the session best, as while a flashback into it is being driven again. The same lap is
    then named again.

    Expected: nothing is fetched either time."""
    tracker = _showing(NORRIS)

    with allure.step("null, then the same lap: no fetch"):
        assert tracker.check_laps(_laps(None)) is None
        assert tracker.check_laps(_laps(NORRIS)) is None


@allure.story("Auto-update")
@allure.title("A mode selected before there is a lap loads it once set")
def test_lap_set_after_selecting_the_mode():
    """The session best is selected with no lap set yet, so the reply is an error. A lap is set later.

    Expected: the overlay gets the error, and the lap is fetched once it is named."""
    tracker = ReferenceTracker()
    fetch = _press_to_sb(tracker)

    with allure.step("The reply says there is no best lap: the overlay shows that"):
        assert tracker.finish(fetch, {"ok": False, "error_code": "NO_BEST_LAP"})
        assert tracker.check_laps(_laps(None)) is None

    with allure.step("A lap is set: it is fetched"):
        assert tracker.check_laps(_laps(NORRIS)).lap == NORRIS


@allure.story("Failed fetch")
@allure.title("A lap the backend can't serve keeps the old one and isn't asked for again")
def test_unusable_lap_is_not_retried():
    """Norris's lap is shown. Verstappen's new session best was not fully recorded, so the reply is an error. The player
    then beats it.

    Expected: the overlay doesn't get the error, Verstappen's lap is not fetched again, and the player's is."""
    tracker = _showing(NORRIS)

    with allure.step("Verstappen's lap can't be served: the overlay keeps Norris's"):
        assert not tracker.finish(tracker.check_laps(_laps(VERSTAPPEN)), LAP_ERROR)

    with allure.step("Still Verstappen's lap: no fetch"):
        assert tracker.check_laps(_laps(VERSTAPPEN)) is None

    with allure.step("The player beats it: fetched"):
        assert tracker.check_laps(_laps(PLAYER)).lap == PLAYER


@allure.story("Failed fetch")
@pytest.mark.parametrize("rsp", [
    NO_REPLY,
    {},
    {"ok": False, "error_code": "RECORDING_OFF"},
    {"ok": False, "error_code": "NO_BEST_LAP"},
    {"ok": False, "error_code": "LAP_NOT_RECORDED"},
])
@allure.title("A failure that can clear up is tried again on the next update ({rsp})")
def test_passing_failure_is_retried(rsp: Dict[str, Any]):
    """Norris's lap is shown and the fetch of Verstappen's times out, raises, or gets an error about the backend's state
    at that moment, such as the lap analyzer being off.

    Expected: the overlay keeps Norris's lap, and the next update fetches Verstappen's again."""
    tracker = _showing(NORRIS)

    with allure.step("The fetch fails: the overlay keeps Norris's lap"):
        assert not tracker.finish(tracker.check_laps(_laps(VERSTAPPEN)), rsp)

    with allure.step("Next update: fetched again"):
        assert tracker.check_laps(_laps(VERSTAPPEN)).lap == VERSTAPPEN


@allure.story("Stale fetch")
@pytest.mark.parametrize("change", ["press", "new session"])
@allure.title("A {change} during a fetch drops its reply")
def test_reply_after_a_change_is_dropped(change: str):
    """Verstappen's lap is being fetched when the button is pressed three times, back round to session best, or a new
    session starts and the session best is selected again.

    Expected: the old reply is dropped and does not count as the new fetch's. The new one's reply is shown."""
    tracker = _showing(NORRIS)
    old_fetch = tracker.check_laps(_laps(VERSTAPPEN))

    with allure.step(f"During the fetch: {change}"):
        if change == "press":
            assert tracker.next_mode().mode == ReferenceMode.OFF
        else:
            assert tracker.reset(is_tt=False) > old_fetch.seq
        new_fetch = _press_to_sb(tracker)

    with allure.step("The old reply arrives: dropped, and the new fetch is still running"):
        assert not tracker.finish(old_fetch, _reply(VERSTAPPEN))
        assert tracker.check_laps(_laps(VERSTAPPEN)) is None

    with allure.step("The new reply arrives: shown"):
        assert tracker.finish(new_fetch, _reply(VERSTAPPEN))
