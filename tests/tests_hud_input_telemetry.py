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

"""Input telemetry overlay: freshness gate, the extra fields it reads from the data stream, and the reference lap
ghost and look-ahead helpers."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import math
from typing import Optional

import allure
import pytest

from apps.common.constants import ReferenceMode
from apps.hud.common import format_delta, is_safety_car
from apps.hud.ui.hf_types import InputTelemetryData
from apps.hud.ui.overlays.input_telemetry.input_telemetry import _delta_display, _is_new_sample
from apps.hud.ui.overlays.input_telemetry.reference import (ahead_index, build_reference, delta_ms,
                                                            failure_tag, ghost_at, mode_tag)

pytestmark = allure.feature("Input telemetry overlay")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Freshness gate")
@allure.title("prev={prev}, curr={curr} -> new sample: {expected}")
@pytest.mark.parametrize("prev, curr, expected", [
    (None, 10, True),    # first packet
    (10, 10, False),     # repeat of the last packet (game paused)
    (10, 11, True),      # normal progress
    (10, 5, True),       # flashback: frame ids go backwards
    (10, None, True),    # no id available: never freeze the trace
    (None, None, True),
])
def test_is_new_sample(prev: Optional[int], curr: Optional[int], expected: bool):
    """Only a repeat of the previous frame id is dropped; everything else is drawn."""
    assert _is_new_sample(prev, curr) is expected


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
