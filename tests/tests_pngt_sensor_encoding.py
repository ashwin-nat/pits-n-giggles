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

import os
import sys

import allure
import numpy as np
import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from apps.dev_tools import pngt_sensor_encoding as tool
from apps.dev_tools.pngt_sensor_encoding import (Candidate, SensorStats,
                                                 collect_stats, evaluate,
                                                 suggest_scale)
from lib.pngt import (DEFAULT_ENCODING, CompletedLap, DriverExportData, DriverRecord,
                      LapMetadata, Sensor, SensorType, SessionMetadata,
                      Track, write_session)
from lib.pngt.reader import decode_array as decode
from lib.pngt.writer import encode_array as encode

pytestmark = [allure.epic("Dev tools"), allure.feature("pngt sensor encoding estimator")]

# ----------------------------------------------------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------------------------------------------------

def _stats(integral=False, max_abs=100.0, typical_step=1.0, discrete=False):
    return SensorStats(key="x", discrete=discrete, samples=10, nan_count=0,
                       integral=integral, max_abs=max_abs, typical_step=typical_step)


def _write_pngt(path, laps):
    """A one-driver .pngt whose laps hold `widget_speed` (continuous) and `gizmo_state` (discrete)."""
    session = SessionMetadata(session_uid=1, session_name="Test", session_type="race", app_version="0.0.1-test",
                              game_year=2026, formula="F1", game_version="1.00",
                              timestamp="2024-06-01T14:32:00Z", track=Track(id=999, name="Fake Circuit"))
    sensors = [Sensor(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS,
                            encoding=DEFAULT_ENCODING),
               Sensor(key="gizmo_state", label="Gizmo State", unit="", type=SensorType.DISCRETE,
                            encoding=DEFAULT_ENCODING)]
    drivers = [DriverRecord(driver_index=1, name="Test Driver A", team="Nullteam",
                            car_number=44, nationality=None, platform=None)]
    completed = [
        CompletedLap(
            metadata=LapMetadata(lap_number=n, lap_time_ms=90000, valid=True, tyre_compound="Soft",
                                 tyre_laps=n, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
            telemetry=telemetry)
        for n, telemetry in enumerate(laps, start=1)
    ]
    write_session(path, session, sensors, drivers,
                  {1: DriverExportData(driver_index=1, completed_laps=completed)})


def _lap_telemetry(samples=200, seed=0):
    rng = np.random.default_rng(seed)
    distance = np.cumsum(rng.uniform(0.5, 1.0, samples))
    return {
        "lap_distance": distance.tolist(),
        "lap_time_ms": (np.arange(samples) * 17.0).tolist(),
        "frame_id": np.arange(samples).tolist(),
        "widget_speed": (150 + 50 * np.sin(distance / 50) + rng.normal(0, 0.01, samples)).tolist(),
        "gizmo_state": np.repeat([1, 2, 3, 4], samples // 4).astype(float).tolist(),
    }

# ----------------------------------------------------------------------------------------------------------------------
# Encode / decode
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Encode and decode")
@allure.title("Round trip at order {order} stays within half a step")
@pytest.mark.parametrize("order", [0, 1, 2])
def test_round_trip_within_half_step(order):
    """Smooth float data encoded at a 0.01 scale decodes to within 0.005 of the original at every order, plus
    the float32 rounding of the decoded value."""
    values = np.linspace(-300.0, 450.0, 1000) + np.sin(np.arange(1000)) * 0.3
    decoded = decode(encode(values, 0.01, order), 0.01, order)
    assert np.all(np.abs(decoded - values) <= 0.005 + np.spacing(np.float32(values)) / 2 + 1e-9)


@allure.story("Encode and decode")
@allure.title("Integer data at scale 1 round-trips exactly at order {order}")
@pytest.mark.parametrize("order", [0, 1, 2])
def test_integer_round_trip_is_exact(order):
    """Integer-valued data (gear, rpm) at scale 1 decodes back to exactly the same values."""
    values = np.array([3, 4, 4, 5, 6, 6, 6, 5, -1, 0], dtype=np.float32)
    decoded = decode(encode(values, 1.0, order), 1.0, order)
    assert np.array_equal(decoded, values.astype(np.float64))


@allure.story("Encode and decode")
@allure.title("NaN samples are forward-filled, with 0 before the first finite sample")
def test_nan_forward_fill():
    """Leading NaNs become 0 and inner NaNs repeat the previous value, so the encoded array has no gaps."""
    values = np.array([np.nan, np.nan, 2.0, np.nan, 5.0])
    assert decode(encode(values, 1.0, 0), 1.0, 0).tolist() == [0.0, 0.0, 2.0, 2.0, 5.0]


@allure.story("Encode and decode")
@allure.title("A value that doesn't fit in int32 makes encode_array() return None")
def test_encode_overflow_returns_none():
    """A value larger than int32 at the given scale is reported as an overflow, not wrapped."""
    assert encode(np.array([3.0e9]), 1.0, 0) is None

# ----------------------------------------------------------------------------------------------------------------------
# Scale suggestion
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Scale suggestion")
@allure.title("Integer-valued data gets scale 1")
def test_integral_gets_scale_one():
    """Data that is already whole numbers is stored losslessly at scale 1."""
    assert suggest_scale(_stats(integral=True, typical_step=25.0)) == 1.0


@allure.story("Scale suggestion")
@allure.title("Typical step {step} at {steps} steps per change suggests scale {expected}")
@pytest.mark.parametrize(("step", "steps", "expected"), [
    (0.53, 20, 0.01),     # world position, metres
    (0.0057, 20, 1e-4),   # yaw, radians
    (2.2, 20, 0.1),       # throttle, %
    (0.53, 100, 0.001),
])
def test_scale_from_typical_step(step, steps, expected):
    """The scale is the power of ten at or below typical_step / steps_per_change."""
    assert suggest_scale(_stats(typical_step=step), steps) == pytest.approx(expected)


@allure.story("Scale suggestion")
@allure.title("The scale is never finer than float32 resolution at the largest value")
def test_scale_floored_at_float32_resolution():
    """At 1e6, float32 values are 0.0625 apart, so a finer scale would only encode rounding noise."""
    assert suggest_scale(_stats(max_abs=1e6, typical_step=1e-4)) == pytest.approx(0.1)


@allure.story("Scale suggestion")
@allure.title("The scale is coarsened until the largest value fits in int32")
def test_scale_coarsened_for_int32():
    """A whole-number value of 1e12 can't be stored at scale 1 in int32, so the scale grows to 1000."""
    assert suggest_scale(_stats(integral=True, max_abs=1e12)) == 1000.0


@allure.story("Scale suggestion")
@allure.title("collect_stats() ignores NaN and doesn't measure steps across laps")
def test_collect_stats_per_lap_steps():
    """The jump from one lap's last sample to the next lap's first is not counted as a step."""
    stats = collect_stats("x", [np.array([0.0, 1.0, np.nan, 2.0]), np.array([100.0, 101.0])], discrete=False)
    assert (stats.samples, stats.nan_count, stats.integral, stats.max_abs) == (6, 1, True, 101.0)
    assert stats.typical_step == 1.0

# ----------------------------------------------------------------------------------------------------------------------
# Order choice
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Order choice")
@allure.title("Smooth motion picks order 2; a stepped signal picks a lower order")
def test_order_follows_signal_shape():
    """A position-like curve compresses best after two differences, a gear-like staircase after at most one."""
    t = np.arange(5000)
    smooth = 500 * np.sin(t / 400)
    steps = np.repeat(np.arange(1, 9), 625).astype(float)
    assert evaluate([smooth], 0.001).best_order == 2
    assert evaluate([steps], 1.0).best_order < 2


@allure.story("Order choice")
@allure.title("On a size tie the lower order wins")
def test_tie_picks_lower_order():
    """Equal sizes resolve to the simpler encoding."""
    assert Candidate(scale=1.0, sizes={0: 10, 1: 10, 2: 10}, max_error=0.0).best_order == 0

# ----------------------------------------------------------------------------------------------------------------------
# End to end
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Command line")
@allure.title("The tool reports every array in a real .pngt, including the mandatory columns")
def test_main_reports_every_array(tmp_path, capsys):
    """Run on a written file, the report has a row per sensor plus lap_distance, lap_time_ms and
    frame_id, and a total."""
    path = tmp_path / "session.pngt"
    _write_pngt(path, [_lap_telemetry(seed=1), _lap_telemetry(seed=2)])
    assert tool.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "2 laps from 1 file(s)" in out
    for key in ("lap_distance", "lap_time_ms", "frame_id", "widget_speed", "gizmo_state", "total"):
        assert key in out


@allure.story("Command line")
@allure.title("--scale overrides the suggestion and --sensor filters the rows")
def test_main_scale_override(tmp_path, capsys):
    """An override is used as given, and only the named sensor is reported."""
    path = tmp_path / "session.pngt"
    _write_pngt(path, [_lap_telemetry()])
    assert tool.main([str(path), "--sensor", "widget_speed", "--scale", "widget_speed=0.5"]) == 0
    rows = [line for line in capsys.readouterr().out.splitlines() if line.startswith("widget_speed")]
    assert len(rows) == 1 and " 0.5 " in rows[0]


@allure.story("Command line")
@allure.title("Bad input exits 1: {case}")
@pytest.mark.parametrize("case", ["no files", "malformed --scale"])
def test_main_errors(tmp_path, case):
    """No matching file, or a --scale without KEY=VALUE, is reported and exits 1."""
    if case == "no files":
        argv = [str(tmp_path / "*.pngt")]
    else:
        path = tmp_path / "session.pngt"
        _write_pngt(path, [_lap_telemetry()])
        argv = [str(path), "--scale", "widget_speed"]
    assert tool.main(argv) == 1
