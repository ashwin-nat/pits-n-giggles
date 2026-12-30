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

import threading
from typing import Any, Dict, List, Optional, Tuple

import allure
import pytest

from apps.hud.common import next_reference_mode
from apps.hud.reference_tracker import ReferenceFetch, ReferenceTracker
from apps.hud.ui.infra import overlays_mgr
from lib.config import OverlayId, PngSettings, ReferenceMode
from lib.logger import get_null_logger

pytestmark = allure.feature("Input overlay reference lap")

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

PLAYER = {"driver-index": 0, "lap-number": 5, "lap-time-ms": 89_500}
NORRIS = {"driver-index": 1, "lap-number": 5, "lap-time-ms": 89_000}
VERSTAPPEN = {"driver-index": 2, "lap-number": 8, "lap-time-ms": 88_500}
LAP_ERROR = {"ok": False, "error_code": "LAP_INCOMPLETE"}
NO_REPLY = {"status": "error", "reason": "timeout"}

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _laps(sb: Optional[Dict[str, int]], pb: Optional[Dict[str, int]] = None, ref_index: int = 0) -> Dict[str, Any]:
    """A reference-laps-update message."""
    return {"ref-driver-index": ref_index, "pb": pb, "sb": sb}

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

class RecordingWindowManager:
    """Records the events sent to the input overlay. Set default to change the mode, as a popover edit does."""

    def __init__(self, *_args: Any) -> None:
        self.overlays: Dict[OverlayId, Any] = {OverlayId.INPUT_TELEMETRY: None}
        self.events: List[Tuple[str, Dict[str, Any]]] = []
        self.default = "off"

    @property
    def settings(self) -> PngSettings:
        return PngSettings().with_overlay_changes({}, {"input_overlay_default_reference": self.default})

    def unicast_event(self, overlay_id: OverlayId, event: str, data: Dict[str, Any], high_prio: bool = False) -> None:
        assert overlay_id == OverlayId.INPUT_TELEMETRY and high_prio
        self.events.append((event, data))

    def emit_event(self, *_args: Any, **_kwargs: Any) -> None:
        """Events to every overlay are not of interest here."""

@pytest.fixture(name="mgr")
def _mgr(monkeypatch: pytest.MonkeyPatch) -> overlays_mgr.OverlaysMgr:
    """An OverlaysMgr with no Qt windows. mgr.fetched lists the modes it starts a fetch for."""
    monkeypatch.setattr(overlays_mgr, "WindowManager", RecordingWindowManager)
    monkeypatch.setattr(overlays_mgr, "OverlaysIcons", lambda settings: None)
    monkeypatch.setattr(overlays_mgr, "load_fonts", lambda **kwargs: None)
    monkeypatch.setattr(overlays_mgr.OverlaysMgr, "OVERLAY_CLASSES", [])
    monkeypatch.setattr(overlays_mgr.OverlaysMgr, "STANDALONE_PAGE_CLASSES", [])
    mgr = overlays_mgr.OverlaysMgr(get_null_logger(), PngSettings(), dealer=None, on_ready=lambda: None)
    mgr.fetched = []
    monkeypatch.setattr(mgr, "_start_reference_fetch", lambda fetch: mgr.fetched.append(fetch.mode.value))
    return mgr

def _change_session(mgr: overlays_mgr.OverlaysMgr) -> None:
    mgr._handle_session_change({"session-uid": 1, "event-type": "Race"})  # pylint: disable=protected-access

def _start_session(mgr: overlays_mgr.OverlaysMgr, uid: int) -> List[Tuple[str, Dict[str, Any]]]:
    """Start a session, and return the events the input overlay gets for it."""
    mgr.window_manager.events.clear()
    mgr._handle_session_change({"session-uid": uid, "event-type": "Race"})  # pylint: disable=protected-access
    return list(mgr.window_manager.events)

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


@allure.story("Default mode")
@allure.title("default={default}, time trial={is_tt}: starts in {start}, then {after_press}")
@pytest.mark.parametrize("default, is_tt, start, after_press", [
    ("off", False, "off", "pb"),
    ("pb", False, "pb", "sb"),
    ("sb", False, "sb", "off"),
    ("off", True, "off", "sb"),
    ("pb", True, "sb", "off"),
    ("sb", True, "sb", "off"),
])
def test_session_starts_in_the_default_mode(default: str, is_tt: bool, start: str, after_press: str):
    """A session starts with each default mode, then the button is pressed once.

    Expected: it starts in the default, or in SB for a PB default in Time Trial, and the button cycles on from it."""
    tracker = ReferenceTracker()

    with allure.step(f"New session: {start}"):
        assert tracker.reset(is_tt, ReferenceMode(default)).mode == ReferenceMode(start)

    with allure.step(f"Press: {after_press}"):
        assert tracker.next_mode().mode == ReferenceMode(after_press)


@allure.story("Default mode")
@allure.title("A new session goes back to the default mode")
def test_new_session_returns_to_the_default():
    """The default is PB and the button has moved the mode on to SB. A new session starts.

    Expected: the mode is PB again, with a new seq."""
    tracker = ReferenceTracker()
    tracker.reset(is_tt=False, mode=ReferenceMode.PB)
    pressed = tracker.next_mode()
    assert pressed.mode == ReferenceMode.SB

    with allure.step("New session: PB again"):
        fetch = tracker.reset(is_tt=False, mode=ReferenceMode.PB)
        assert fetch.mode == ReferenceMode.PB
        assert fetch.seq > pressed.seq


@allure.story("Default mode")
@allure.title("A default mode loads its lap once one is set")
def test_default_mode_loads_the_first_lap():
    """A session starts in PB with no lap set yet, so the reply is an error. The player then sets a lap.

    Expected: the overlay gets the error, and the lap is fetched without a button press."""
    tracker = ReferenceTracker()
    fetch = tracker.reset(is_tt=False, mode=ReferenceMode.PB)

    with allure.step("No best lap yet: the overlay shows that"):
        assert tracker.finish(fetch, {"ok": False, "error_code": "NO_BEST_LAP"})

    with allure.step("The player sets a lap: it is fetched"):
        assert tracker.check_laps(_laps(None, pb=PLAYER)).lap == PLAYER


@allure.story("Default mode")
@allure.title("A new session with default={default} sets up the overlay and fetches the lap")
@pytest.mark.parametrize("default", ["off", "pb", "sb"])
def test_session_start_events(mgr: overlays_mgr.OverlaysMgr, default: str):
    """A session starts with each default mode.

    Expected: the overlay is reset first, then told the mode with the same seq, and the lap is fetched. With off it is
    only reset, so it shows no "Reference off" tag."""
    mgr.window_manager.default = default

    events = _start_session(mgr, uid=1)

    expected = [("session_reset", {"seq": 1})]
    if default != "off":
        expected.append(("set_reference_mode", {"mode": default, "seq": 1}))
    assert events == expected
    assert mgr.fetched == ([] if default == "off" else [default])


@allure.story("Default mode")
@allure.title("A default changed in the popover applies from the next session")
def test_changed_default_applies_next_session(mgr: overlays_mgr.OverlaysMgr):
    """The default is changed from off to SB during a session.

    Expected: the current session is left alone, and the next one starts in SB."""
    _start_session(mgr, uid=1)

    with allure.step("Change the default: no events in the same session"):
        mgr.window_manager.default = "sb"
        assert not _start_session(mgr, uid=1)

    with allure.step("Next session: SB"):
        assert _start_session(mgr, uid=2)[-1] == ("set_reference_mode", {"mode": "sb", "seq": 2})
        assert mgr.fetched == ["sb"]


@allure.story("Default mode")
@allure.title("With the input overlay disabled, the default fetches nothing")
def test_disabled_overlay_fetches_nothing(mgr: overlays_mgr.OverlaysMgr):
    """The default is SB but the input overlay is disabled. A session starts and a best lap is set.

    Expected: no lap is fetched, at the start or for the best lap."""
    mgr.window_manager.default = "sb"
    mgr.window_manager.overlays.clear()

    _start_session(mgr, uid=1)
    mgr.reference_laps_update(_laps(NORRIS))

    assert not mgr.fetched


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
            assert tracker.reset(is_tt=False, mode=ReferenceMode.OFF).seq > old_fetch.seq
        new_fetch = _press_to_sb(tracker)

    with allure.step("The old reply arrives: dropped, and the new fetch is still running"):
        assert not tracker.finish(old_fetch, _reply(VERSTAPPEN))
        assert tracker.check_laps(_laps(VERSTAPPEN)) is None

    with allure.step("The new reply arrives: shown"):
        assert tracker.finish(new_fetch, _reply(VERSTAPPEN))


@allure.story("Followed car")
@allure.title("Spectating another car in PB clears the old car's lap and fetches the new one's")
@pytest.mark.parametrize("new_lap", [None, NORRIS], ids=["no lap yet", "has a lap"])
def test_followed_car_change_in_pb(mgr: overlays_mgr.OverlaysMgr, new_lap: Optional[Dict[str, int]]):
    """PB is selected and shows the player's lap. The updates then name car 1 as the followed car, with and without a
    best lap of its own.

    Expected: PB starts again once, with a new seq, so the overlay clears the player's lap. A failed reply then reaches
    the overlay instead of the player's lap staying up."""
    mgr.window_manager.default = "pb"
    _start_session(mgr, uid=1)
    tracker = mgr._ref_tracker  # pylint: disable=protected-access
    assert tracker.finish(ReferenceFetch(ReferenceMode.PB, 1), _reply(PLAYER))
    mgr.reference_laps_update(_laps(PLAYER, pb=PLAYER))
    mgr.window_manager.events.clear()
    mgr.fetched.clear()

    with allure.step("Two updates for car 1: PB starts again once"):
        for _ in range(2):
            mgr.reference_laps_update(_laps(PLAYER, pb=new_lap, ref_index=1))
        assert mgr.window_manager.events == [("set_reference_mode", {"mode": "pb", "seq": 2})]
        assert mgr.fetched == ["pb"]

    with allure.step("A late reply for the player's lap is dropped, and an error for car 1 is shown"):
        assert not tracker.finish(ReferenceFetch(ReferenceMode.PB, 1), _reply(PLAYER))
        assert tracker.finish(ReferenceFetch(ReferenceMode.PB, 2), LAP_ERROR)


@allure.story("Followed car")
@allure.title("Spectating another car leaves the session best alone")
def test_followed_car_change_in_sb():
    """Norris's session best is shown when the followed car changes, and then the update names no car.

    Expected: nothing is fetched, as the session best doesn't depend on the followed car."""
    tracker = _showing(NORRIS)

    for ref_index in (0, 1, None):
        with allure.step(f"Followed car: {ref_index}"):
            assert tracker.follow_car(ref_index) is None
            assert tracker.check_laps(_laps(NORRIS)) is None


@allure.story("Event order")
@allure.title("A new session during a button press reaches the overlay after it")
def test_press_and_new_session_keep_their_order(mgr: overlays_mgr.OverlaysMgr, monkeypatch: pytest.MonkeyPatch):
    """The button is pressed, and a new session starts on another thread just before the press's event is sent.

    Expected: the session change waits, so the overlay gets the events in seq order and ends up reset."""
    session = threading.Thread(target=_change_session, args=(mgr,))
    send = mgr.window_manager.unicast_event

    def _send_with_session_change(overlay_id: OverlayId, event: str, data: Dict[str, Any], high_prio: bool = False):
        if event == "set_reference_mode":
            session.start()
            session.join(timeout=0.2)   # without the lock, the session's event gets in here
        send(overlay_id, event, data, high_prio)

    monkeypatch.setattr(mgr.window_manager, "unicast_event", _send_with_session_change)

    mgr.cycle_input_reference()
    session.join(timeout=5)

    assert mgr.window_manager.events == [("set_reference_mode", {"mode": "pb", "seq": 1}), ("session_reset", {"seq": 2})]
