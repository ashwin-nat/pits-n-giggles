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
ghost helpers."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import math
from typing import Optional

import allure
import pytest

from apps.common.constants import ReferenceMode
from apps.hud.ui.hf_types import InputTelemetryData
from apps.hud.ui.overlays.input_telemetry.input_telemetry import _is_new_sample
from apps.hud.ui.overlays.input_telemetry.reference import (build_reference, failure_tag, ghost_at,
                                                            mode_tag)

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
@allure.title("from_json reads frame id, lap distance and pit lane flag")
def test_from_json_reads_new_fields():
    """The three new stream keys land on the matching dataclass fields."""
    data = InputTelemetryData.from_json({
        "car-telemetry": {"throttle": 50, "brake": 0, "steering": -10, "rev-lights-percent": 1,
                          "frame-id": 42},
        "hud": {"circuit-position": 123.5, "in-pit-lane": True},
    })
    assert data.frame_id == 42
    assert data.lap_distance == 123.5
    assert data.in_pit_lane is True


# -------------------------------------- REFERENCE LAP -----------------------------------------------------------------

def _reply(mode: str = "pb", is_ref: bool = True, name: str = "VERSTAPPEN", n: int = 5) -> dict:
    """A reference-lap-request success `data` with n samples, 2 m apart."""
    return {
        "mode": mode, "driver-index": 0 if is_ref else 3, "driver-name": name, "is-ref-driver": is_ref,
        "lap-number": 4, "lap-time-ms": 89123, "track-length-m": 2.0 * n, "step-m": 2.0,
        "time-ms": [i * 10.0 for i in range(n)],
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
    assert build_reference(_reply(mode, is_ref, name)).tag == expected


@allure.story("Reference lap")
@allure.title("build_reference keeps the reply's grid and channels")
def test_build_reference_channels():
    """The grid step and the four channels are taken over from the reply as they are."""
    data = _reply(n=7)
    ref = build_reference(data)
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
    assert ghost_at(build_reference(_reply(n=5)), d, False) == pytest.approx((throttle, brake, steering))


@allure.story("Reference lap")
@allure.title("No ghost when {case}")
@pytest.mark.parametrize("case", ["no reference", "no lap distance", "in pit lane"])
def test_ghost_at_nan(case: str):
    """Without a reference, a lap distance, or with the car in the pit lane, all three ghost values are NaN."""
    ref = None if case == "no reference" else build_reference(_reply())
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
