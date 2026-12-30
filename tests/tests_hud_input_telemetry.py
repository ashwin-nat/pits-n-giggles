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

"""Input telemetry overlay: trace speed and pause, the extra fields it reads from the data stream, and the reference lap
ghost and look-ahead helpers."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import math
import sys
from typing import Iterator, Optional
from unittest.mock import MagicMock

import allure
import pytest

from apps.hud.common import format_delta, is_safety_car
from apps.hud.ui.hf_types import InputTelemetryData
from apps.hud.ui.overlays.base.overlay_ctx import OverlayCtx
from apps.hud.ui.overlays.input_telemetry import input_telemetry
from apps.hud.ui.overlays.input_telemetry.input_telemetry import (InputTelemetryOverlay, _delta_display,
                                                                  _is_new_frame)
from apps.hud.ui.overlays.input_telemetry.reference import (ahead_index, build_reference, delta_ms,
                                                            failure_tag, ghost_at, mode_tag)
from lib.config import OverlayPosition, PngSettings, ReferenceMode

pytestmark = allure.feature("Input telemetry overlay")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Freshness gate")
@allure.title("prev={prev}, curr={curr} -> new frame: {expected}")
@pytest.mark.parametrize("prev, curr, expected", [
    (None, 10, True),    # first packet
    (10, 10, False),     # repeat of the last packet (slow feed or paused game)
    (10, 11, True),      # normal progress
    (10, 5, True),       # flashback: frame ids go backwards
    (10, None, True),    # no id available: never freeze the trace
    (None, None, True),
])
def test_is_new_frame(prev: Optional[int], curr: Optional[int], expected: bool):
    """Only a repeat of the previous frame id is not new."""
    assert _is_new_frame(prev, curr) is expected


@allure.story("Stream parsing")
@allure.title("from_json reads frame id, lap distances, lap time and pit lane flag")
def test_from_json_reads_new_fields():
    """The stream keys the overlay adds land on the matching dataclass fields."""
    data = InputTelemetryData.from_json({
        "car-telemetry": {"throttle": 50, "brake": 0, "steering": -10, "rev-lights-percent": 1,
                          "frame-id": 42},
        "hud": {"circuit-position": 123.5, "lap-distance-raw": -20.5, "curr-lap-ms": 31234, "in-pit-lane": True},
    })
    assert data.frame_id == 42
    assert data.lap_distance == 123.5
    assert data.lap_distance_raw == -20.5
    assert data.curr_lap_ms == 31234
    assert data.in_pit_lane is True


# -------------------------------------- REFERENCE LAP -----------------------------------------------------------------

_PERIOD_MS = 1000.0 / 60

def _reply(mode: str = "pb", is_ref: bool = True, name: str = "VERSTAPPEN", n: int = 5,
           lap_time_ms: float = 89123, step_time_ms: float = 10.0) -> dict:
    """A reference-lap-request success `data` with n samples, 2 m and `step_time_ms` apart."""
    return {
        "mode": mode, "driver-index": 0 if is_ref else 3, "driver-name": name, "is-ref-driver": is_ref,
        "lap-number": 4, "lap-time-ms": lap_time_ms, "track-length-m": 2.0 * n, "step-m": 2.0,
        "time-ms": [i * step_time_ms for i in range(n)],
        "throttle": [i * 10.0 for i in range(n)],
        "brake": [100.0 - i * 10.0 for i in range(n)],
        "steering": [-20.0 + i * 10.0 for i in range(n)],
    }


@allure.story("Reference lap")
@allure.title("Reference tag for mode={mode}, is ref driver={is_ref}, name={name} -> {expected}")
@pytest.mark.parametrize("mode, is_ref, name, expected", [
    ("pb", True, "Player", "PB | 01:29.123 L4"),
    ("sb", True, "Player", "SB | (you) | 01:29.123 L4"),
    ("sb", False, "VERSTAPPEN", "SB | VER | 01:29.123 L4"),
    ("sb", False, "x", "SB | X | 01:29.123 L4"),
])
def test_build_reference_tag(mode: str, is_ref: bool, name: str, expected: str):
    """The tag names the mode, the lap time and the lap number; an SB lap from another car adds the first three letters of the
    driver's name, upper case, and an SB lap of your own reads `(you)`."""
    assert build_reference(_reply(mode, is_ref, name), _PERIOD_MS).tag == expected


@allure.story("Reference lap")
@allure.title("build_reference keeps the reply's grid and channels")
def test_build_reference_channels():
    """The grid step and the four channels are taken over from the reply as they are."""
    data = _reply(n=7)
    ref = build_reference(data, _PERIOD_MS)
    assert ref.step_m == 2.0
    assert len(ref.time_ms) == len(ref.throttle) == len(ref.brake) == len(ref.steering) == 7
    assert ref.throttle == data["throttle"]


@allure.story("Reference lap")
@allure.title("Ghost at d={d} m -> throttle {throttle}, brake {brake}, steering {steering}")
@pytest.mark.parametrize("d, throttle, brake, steering", [
    (0.0, 0.0, 100.0, -20.0),     # first grid point
    (4.0, 20.0, 80.0, 0.0),       # on a grid point
    (5.0, 25.0, 75.0, 5.0),       # halfway between two grid points
    (8.0, 40.0, 60.0, 20.0),      # last grid point
    (9.5, 40.0, 60.0, 20.0),      # past the last point (up to L): clamped
    (-3.0, 0.0, 100.0, -20.0),    # before 0: clamped
])
def test_ghost_at(d: float, throttle: float, brake: float, steering: float):
    """The ghost is the reference's inputs at the car's lap distance, linearly interpolated between grid points
    and clamped to the ends of the lap."""
    assert ghost_at(build_reference(_reply(n=5), _PERIOD_MS), d, False) == pytest.approx((throttle, brake, steering))


@allure.story("Reference lap")
@allure.title("No ghost when {case}")
@pytest.mark.parametrize("case", ["no reference", "no lap distance", "in pit lane"])
def test_ghost_at_nan(case: str):
    """Without a reference, a lap distance, or with the car in the pit lane, all three ghost values are NaN."""
    ref = None if case == "no reference" else build_reference(_reply(), _PERIOD_MS)
    d = None if case == "no lap distance" else 4.0
    assert all(math.isnan(v) for v in ghost_at(ref, d, case == "in pit lane"))


@allure.story("Reference lap")
@allure.title("Tag on selecting mode={mode} -> {expected}")
@pytest.mark.parametrize("mode, expected", [
    ("off", "Reference off"),
    ("pb", "PB: loading…"),
    ("sb", "SB: loading…"),
])
def test_mode_tag(mode: str, expected: str):
    """Selecting a mode shows at once that a lap is loading, or that the reference is off."""
    assert mode_tag(ReferenceMode(mode)) == expected


@allure.story("Reference lap")
@allure.title("Failed reply for mode={mode}, error={error_code} -> {expected}")
@pytest.mark.parametrize("mode, error_code, expected", [
    ("pb", "RECORDING_OFF", "PB: recording off"),
    ("pb", "NO_BEST_LAP", "PB: no lap yet"),
    ("sb", "NO_BEST_LAP", "SB: no lap yet"),
    ("pb", "LAP_NOT_RECORDED", "PB: lap not recorded"),
    ("sb", "LAP_INCOMPLETE", "SB: incomplete lap"),
    ("pb", "INVALID_PARAM", "PB: no reply"),
    ("pb", None, "PB: no reply"),       # dealer timeout: {"status": "error", ...} with no error_code
])
def test_failure_tag(mode: str, error_code: Optional[str], expected: str):
    """Each backend error code maps to its own tag; a timeout or any other code reads `no reply`."""
    rsp = {"status": "error"} if error_code is None else {"ok": False, "error_code": error_code, "data": None}
    assert failure_tag(ReferenceMode(mode), rsp) == expected


# -------------------------------------- LOOK-AHEAD --------------------------------------------------------------------

# 5 points 2 m / 100 ms apart, closing at 500 ms; throttle 0, 10 .. 40 rises 1 per 10 ms
_AHEAD_PERIOD_MS = 50.0

def _ahead_ref(lap_time_ms: float = 500.0):
    return build_reference(_reply(n=5, lap_time_ms=lap_time_ms, step_time_ms=100.0), _AHEAD_PERIOD_MS)

def _ahead_value(arr: list, idx: float) -> float:
    """What the strip draws at "now": the look-ahead array interpolated at a fractional index, wrapping."""
    i = math.floor(idx)
    frac = idx - i
    return arr[i % len(arr)] + (arr[(i + 1) % len(arr)] - arr[i % len(arr)]) * frac


@allure.story("Look-ahead")
@allure.title("Look-ahead grid holds one sample per period, closing back to the lap's start")
def test_build_reference_look_ahead():
    """The inputs are resampled every `period_ms` over the lap time. Past the last distance sample they blend
    towards the first one, so the strip wraps smoothly at the line."""
    ref = _ahead_ref()
    assert ref.period_ms == _AHEAD_PERIOD_MS
    assert len(ref.ahead_throttle) == len(ref.ahead_brake) == len(ref.ahead_steering) == 10
    # t = 0, 50 .. 400 ms on the lap; 450 ms is halfway from the last sample (40) back to the first (0)
    assert ref.ahead_throttle == pytest.approx([0, 5, 10, 15, 20, 25, 30, 35, 40, 20])
    assert ref.ahead_brake[8] == pytest.approx(60.0)
    assert ref.ahead_steering[2] == pytest.approx(-10.0)


@allure.story("Look-ahead")
@allure.title("Strip at d={d} m starts where the ghost is")
@pytest.mark.parametrize("d", [0.0, 3.0, 5.0, 7.9, 8.0])
def test_ahead_index_continuous_at_now(d: float):
    """At "now" (zero look-ahead), the look-ahead strip draws the same inputs as the past ghost, so the two lines
    join at the "now" line."""
    ref = _ahead_ref()
    idx = ahead_index(ref, d, False)
    ghost = ghost_at(ref, d, False)
    assert _ahead_value(ref.ahead_throttle, idx) == pytest.approx(ghost[0])
    assert _ahead_value(ref.ahead_brake, idx) == pytest.approx(ghost[1])
    assert _ahead_value(ref.ahead_steering, idx) == pytest.approx(ghost[2])


@allure.story("Look-ahead")
@allure.title("Look-ahead index at the line: d={d} m -> {expected}")
@pytest.mark.parametrize("lap_time_ms, d, expected", [
    (500.0, 0.0, 0.0),     # crossing the line: the strip starts at the top of the lap
    (500.0, 9.5, 8.0),     # last metres: held at the last sample, 2 samples before the wrap
    (400.0, 9.5, 0.0),     # last sample's time equals the lap time: wraps to the start
])
def test_ahead_index_wrap(lap_time_ms: float, d: float, expected: float):
    """The index is the reference's lap time at `d`, in look-ahead samples, wrapped to the array length, so the strip
    reads on into the next lap at the line."""
    assert ahead_index(_ahead_ref(lap_time_ms), d, False) == pytest.approx(expected)


@allure.story("Look-ahead")
@allure.title("No look-ahead when {case}")
@pytest.mark.parametrize("case", ["no reference", "no lap distance", "in pit lane"])
def test_ahead_index_nan(case: str):
    """The strip goes blank in the same cases as the ghost."""
    ref = None if case == "no reference" else _ahead_ref()
    d = None if case == "no lap distance" else 4.0
    assert math.isnan(ahead_index(ref, d, case == "in pit lane"))


# -------------------------------------- DELTA -------------------------------------------------------------------------

@allure.story("Delta")
@allure.title("Delta at d={d} m with lap time {lap_ms} ms -> {expected} ms")
@pytest.mark.parametrize("d, lap_ms, expected", [
    (0.0, 0, 0.0),        # on the line
    (4.0, 150, -50.0),    # on a grid point, ahead
    (5.0, 300, 50.0),     # between grid points (ref 250 ms), behind
    (9.0, 450, 0.0),      # past the last grid point: ref runs on to the lap time at the track length
    (10.0, 520, 20.0),    # at the track length the ref is the full lap time
])
def test_delta_ms(d: float, lap_ms: int, expected: float):
    """The delta is the live lap time minus the reference's lap time at the car's lap distance, so positive is
    slower. After the last grid point the reference time closes on the lap time at the line instead of holding."""
    assert delta_ms(_ahead_ref(), d, False, lap_ms, d) == pytest.approx(expected)


@allure.story("Delta")
@allure.title("Past the line before the lap timer resets, the delta is against the full reference lap")
def test_delta_ms_overshoot():
    """The raw lap distance can overshoot the track length while the wrapped distance is already near 0 and the timer
    still holds the full lap. The delta stays the lap time difference instead of jumping by a lap."""
    assert delta_ms(_ahead_ref(), 0.4, False, 520, 10.4) == pytest.approx(20.0)


@allure.story("Delta")
@allure.title("No delta when {case}")
@pytest.mark.parametrize("case", ["no reference", "no lap distance", "in pit lane", "no lap time",
                                  "no raw lap distance", "before the line"])
def test_delta_ms_nan(case: str):
    """No delta without a reference, a lap distance or a lap time, in the pit lane, or before the car crosses the
    line (negative raw lap distance), where the timer runs but the wrapped distance is at the end of the lap."""
    ref = None if case == "no reference" else _ahead_ref()
    d = None if case == "no lap distance" else 4.0
    lap_ms = None if case == "no lap time" else 150
    raw = {"no raw lap distance": None, "before the line": -6.0}.get(case, 4.0)
    assert math.isnan(delta_ms(ref, d, case == "in pit lane", lap_ms, raw))


@allure.story("Delta")
@allure.title("format_delta({delta_sec}, is_sc={is_sc}) -> {text} in {color}")
@pytest.mark.parametrize("delta_sec, is_sc, text, color", [
    (-0.1234, False, "-0.123", "#00FF00"),   # ahead of the reference
    (0.25, False, "+0.250", "#FF5555"),      # behind
    (0.0, False, "+0.000", "#FF5555"),
    (1.5, True, "+1.500", "#00FF00"),        # SC delta: positive is within the limit
    (-0.4, True, "-0.400", "#FF5555"),
])
def test_format_delta(delta_sec: float, is_sc: bool, text: str, color: str):
    """Shared with the lap timer: signed to 3 decimals, green when good. For a lap delta good is negative; for the
    SC delta it is positive or zero."""
    assert format_delta(delta_sec, is_sc) == (text, color)


@allure.story("Delta")
@allure.title("is_safety_car({status}) -> {expected}")
@pytest.mark.parametrize("status, expected", [
    ("FULL_SAFETY_CAR", True),
    ("VIRTUAL_SAFETY_CAR", True),
    ("NO_SAFETY_CAR", False),
    ("FORMATION_LAP", False),
    ("", False),
])
def test_is_safety_car(status: str, expected: bool):
    """Only a full or virtual safety car counts."""
    assert is_safety_car(status) is expected


@allure.story("Delta")
@allure.title("Delta strip for {case} -> {expected}")
@pytest.mark.parametrize("case, ref_delta_ms, is_sc, sc_delta_sec, expected", [
    ("reference delta", 234.0, False, None, ("+0.234", "#FF5555")),
    ("no reference delta", math.nan, False, None, ("---", "#FFFFFF")),
    ("SC with SC delta", math.nan, True, 2.5, ("+2.500", "#00FF00")),
    ("SC without SC delta", math.nan, True, None, ("---", "#FFFFFF")),
    ("SC ignores the reference delta", -100.0, True, -0.5, ("-0.500", "#FF5555")),
])
def test_delta_display(case: str, ref_delta_ms: float, is_sc: bool, sc_delta_sec: Optional[float],
                       expected: tuple):
    """As in the lap timer: the delta to the reference, or under SC/VSC the game's SC delta in its place; `---` in
    white when the one in play is missing."""
    assert _delta_display(ref_delta_ms, is_sc, sc_delta_sec) == expected


# -------------------------------------- WINDOW POSITION ---------------------------------------------------------------

_X, _Y = 700, 400

@pytest.fixture(name="overlay_window", scope="module")
def _overlay_window() -> Iterator[InputTelemetryOverlay]:
    """The real overlay on Qt's offscreen platform. One for the file: Qt crashes if its app is made again and again."""
    if sys.platform != "win32":
        pytest.skip("overlay windows are Windows only")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("QT_QPA_PLATFORM", "offscreen")
        env.setenv("QT_QUICK_BACKEND", "software")
        from PySide6.QtWidgets import QApplication  # pylint: disable=import-outside-toplevel
        app = QApplication.instance() or QApplication([])
        overlay = InputTelemetryOverlay(OverlayCtx(PngSettings(), MagicMock(), MagicMock()))
        overlay.set_window_manager(MagicMock())
        yield overlay
        # Else Qt still calls the filter at exit, on a half torn down overlay
        overlay.root.removeEventFilter(overlay)
        overlay.root.close()
        app.processEvents()

@pytest.fixture(name="overlay")
def _overlay(overlay_window: InputTelemetryOverlay) -> InputTelemetryOverlay:
    """The overlay locked, with no reference, at (_X, _Y) and 1x."""
    overlay_window.set_locked_state(True)
    overlay_window.dispatch_event("session_reset", {"seq": 0})
    _set_config(overlay_window, 1.0)
    return overlay_window

def _set_config(overlay: InputTelemetryOverlay, scale: float):
    overlay.dispatch_event("__set_config__", OverlayPosition(x=_X, y=_Y, scale_factor=scale).toJSON())

def _set_mode(overlay: InputTelemetryOverlay, mode: ReferenceMode):
    overlay.dispatch_event("set_reference_mode", {"mode": mode.value, "seq": 1})

def _saved(overlay: InputTelemetryOverlay) -> tuple:
    info = overlay.get_window_info()
    return info.x, info.y

def _geometry(overlay: InputTelemetryOverlay) -> tuple:
    return overlay.root.x(), overlay.root.y(), overlay.root.width(), overlay.root.height()


@allure.story("Window position")
@allure.title("At {scale}x, expanding by {trigger} keeps the centre and the saved position")
@pytest.mark.parametrize("trigger", ["reference", "unlock", "both"])
@pytest.mark.parametrize("scale, wide", [
    (1.0, (_X - 75, _Y - 24, 600, 166)),
    (2.0, (_X - 150, _Y - 48, 1200, 332)),
])
def test_expand_around_centre(overlay: InputTelemetryOverlay, trigger: str, scale: float, wide: tuple):
    """A reference mode, or unlocking, widens the window equally on both sides, and adds the header above and the footer
    below the chart. The position reported for saving never changes, and undoing the trigger puts the window back exactly where it was."""
    _set_config(overlay, scale)
    narrow = _geometry(overlay)
    if trigger != "unlock":
        _set_mode(overlay, ReferenceMode.PB)
    if trigger != "reference":
        overlay.set_locked_state(False)
    assert _geometry(overlay) == wide
    assert _saved(overlay) == (_X, _Y)

    if trigger == "both":
        overlay.set_locked_state(True)
        assert _geometry(overlay) == wide    # the reference still needs the room
    overlay.set_locked_state(True)
    _set_mode(overlay, ReferenceMode.OFF)
    assert _geometry(overlay) == narrow == (_X, _Y, 450 * scale, 120 * scale)
    assert _saved(overlay) == (_X, _Y)


@allure.story("Window position")
@allure.title("Mode {before} -> {after} while unlocked: no move until the lock, then the size follows {after}")
@pytest.mark.parametrize("before, after, locked_geometry", [
    ("off", "pb", (_X - 75, _Y - 24, 600, 166)),
    ("pb", "sb", (_X - 75, _Y - 24, 600, 166)),
    ("sb", "off", (_X, _Y, 450, 120)),
])
def test_mode_change_while_unlocked(overlay: InputTelemetryOverlay, before: str, after: str, locked_geometry: tuple):
    """Unlocked, the window is already at full size, so a mode change leaves it alone. Locking sizes it for the
    new mode, not the one it was unlocked in, and the saved position never changes."""
    _set_mode(overlay, ReferenceMode(before))
    overlay.set_locked_state(False)
    _set_mode(overlay, ReferenceMode(after))
    assert _geometry(overlay) == (_X - 75, _Y - 24, 600, 166)
    assert overlay.root.property("referenceEnabled") is (after != "off")
    assert _saved(overlay) == (_X, _Y)

    overlay.set_locked_state(True)
    assert _geometry(overlay) == locked_geometry
    assert _saved(overlay) == (_X, _Y)


@allure.story("Window position")
@allure.title("A new session while unlocked leaves the window wide until the lock")
def test_session_reset_while_unlocked(overlay: InputTelemetryOverlay):
    """The session reset turns the reference off, but the window stays at full size while the user places it."""
    _set_mode(overlay, ReferenceMode.PB)
    overlay.set_locked_state(False)
    overlay.dispatch_event("session_reset", {"seq": 2})
    assert _geometry(overlay) == (_X - 75, _Y - 24, 600, 166)
    overlay.set_locked_state(True)
    assert _geometry(overlay) == (_X, _Y, 450, 120)


@allure.story("Window position")
@allure.title("A new session narrows the window back to its saved position")
def test_session_reset_restores_position(overlay: InputTelemetryOverlay):
    """The session reset turns the reference off, so the window returns to its normal width and place."""
    _set_mode(overlay, ReferenceMode.SB)
    overlay.dispatch_event("session_reset", {"seq": 2})
    assert _geometry(overlay) == (_X, _Y, 450, 120)


@allure.story("Window position")
@allure.title("A layout applied while expanded is placed using its own scale")
def test_set_config_while_expanded(overlay: InputTelemetryOverlay):
    """The layout holds the normal-size position. Applied to an expanded window with a new scale, the shift comes from
    the new scale and the saved position reads back unchanged."""
    overlay.set_locked_state(False)
    _set_config(overlay, 2.0)
    assert _geometry(overlay) == (_X - 150, _Y - 48, 1200, 332)
    assert _saved(overlay) == (_X, _Y)


@allure.story("Window position")
@allure.title("Resizing while expanded keeps the centre when the window narrows")
def test_resize_while_expanded(overlay: InputTelemetryOverlay):
    """After a scale change in unlocked mode, locking narrows the window around the centre it was left at."""
    overlay.set_locked_state(False)
    overlay.set_ui_scale(1.5)
    centre = overlay.root.x() + overlay.root.width() / 2
    overlay.set_locked_state(True)
    assert overlay.root.width() == 675
    assert overlay.root.x() + overlay.root.width() / 2 == pytest.approx(centre, abs=1)
    assert _saved(overlay) == (overlay.root.x(), overlay.root.y())


# -------------------------------------- TRACE SPEED -------------------------------------------------------------------

_TICKS_PER_SEC = 64     # a power of two, so the fake clock adds up exactly

def _count_samples(overlay: InputTelemetryOverlay, monkeypatch: pytest.MonkeyPatch, frame_ids: list) -> int:
    """Render one tick per frame id on a fake clock, and return how many samples were added to the trace."""
    samples = []
    clock = iter(100 + tick / _TICKS_PER_SEC for tick in range(len(frame_ids)))
    feed = iter(InputTelemetryData(throttle=50, brake=0, steering=0, rev_pct=0, frame_id=frame_id, lap_distance=None,
                                   lap_distance_raw=None, curr_lap_ms=None, in_pit_lane=False)
                for frame_id in frame_ids)
    monkeypatch.setattr(input_telemetry, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(overlay, "get_latest_hf_data", lambda _cls: next(feed))
    monkeypatch.setattr(overlay, "invoke_qml_method", lambda method, *args: samples.append(method))
    for _ in frame_ids:
        overlay.render_frame()
    return samples.count("updateTelemetry")


@allure.story("Trace speed")
@allure.title("A feed that repeats each packet for {ticks_per_packet} ticks still adds a sample every tick")
@pytest.mark.parametrize("ticks_per_packet", [1, 3, 6])
def test_slow_feed_keeps_trace_speed(overlay: InputTelemetryOverlay, monkeypatch: pytest.MonkeyPatch,
                                     ticks_per_packet: int):
    """Two seconds of ticks with a new packet every 1, 3 or 6 of them, about 60, 20 and 10 Hz.

    Expected: one sample per tick at every rate, so the trace length setting holds in seconds."""
    frame_ids = [tick // ticks_per_packet for tick in range(2 * _TICKS_PER_SEC)]
    assert _count_samples(overlay, monkeypatch, frame_ids) == len(frame_ids)


@allure.story("Trace speed")
@allure.title("A paused game freezes the trace after 250 ms, and it goes on when resumed")
def test_pause_freezes_trace(overlay: InputTelemetryOverlay, monkeypatch: pytest.MonkeyPatch):
    """Ten new packets, two seconds of the last one repeated, then ten new packets.

    Expected: every new packet is a sample, plus only the repeats in the first 250 ms of the pause."""
    frame_ids = [*range(10), *[9] * (2 * _TICKS_PER_SEC), *range(10, 20)]
    repeats = _TICKS_PER_SEC // 4 - 1
    assert _count_samples(overlay, monkeypatch, frame_ids) == 10 + repeats + 10
