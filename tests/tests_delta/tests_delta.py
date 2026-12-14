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
# pylint: skip-file

import gc

import allure

from lib.delta import LapDeltaManager

pytestmark = [allure.epic("Lap delta"), allure.feature("Delta manager")]

# -------------------------------------- RECORDING ---------------------------------------------------------------------

@allure.story("Recording")
@allure.title("Forward samples are stored in order")
def test_basic_recording_and_forward_only():
    """Records 10 m and 20 m on lap 1.

    Expected: lap 1 holds both samples, in order."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 20.0, 2000)

    assert mgr._dump_state()[1] == [(10.0, 1000), (20.0, 2000)]


@allure.story("Recording")
@allure.title("A lap can start mid-lap")
def test_start_mid_lap():
    """Records the first samples of lap 3 at 300 m and 310 m.

    Expected: lap 3 holds both samples, with no padding before 300 m."""
    mgr = LapDeltaManager()
    mgr.record_data_point(3, 300.0, 45000)
    mgr.record_data_point(3, 310.0, 46000)

    assert mgr._dump_state()[3] == [(300.0, 45000), (310.0, 46000)]

# -------------------------------------- TIMELINE REWRITE --------------------------------------------------------------

@allure.story("Timeline rewrite")
@allure.title("A backwards sample replaces the samples at or past its distance")
def test_backwards_movement_rewrites():
    """Records 50 m, then 49 m, then 70 m on one lap.

    Expected: the 49 m sample replaces the 50 m one, leaving 49 m and 70 m."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 50.0, 3000)
    mgr.record_data_point(1, 49.0, 3100)
    mgr.record_data_point(1, 70.0, 3500)

    assert mgr._dump_state()[1] == [(49.0, 3100), (70.0, 3500)]


@allure.story("Timeline rewrite")
@allure.title("A NaN distance restarts the lap's timeline at the next real sample")
def test_nan_distance_restarts_the_timeline():
    """Records 10 m, 20 m, a NaN distance, then 30 m and 40 m on one lap.

    Expected: only the 30 m and 40 m samples remain, so the lap stays monotonic."""
    mgr = LapDeltaManager()
    for distance, time_ms in [(10.0, 10), (20.0, 20), (float("nan"), 25), (30.0, 30), (40.0, 40)]:
        mgr.record_data_point(1, distance, time_ms)

    assert mgr._dump_state()[1] == [(30.0, 30), (40.0, 40)]

# -------------------------------------- DELTA -------------------------------------------------------------------------

@allure.story("Delta")
@allure.title("Delta at a distance the best lap sampled exactly")
def test_delta_exact_distance_match():
    """Best lap 1 has 10 m at 1000 ms; lap 2 reaches 10 m at 1200 ms.

    Expected: a delta of +200 ms."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 20.0, 2000)
    mgr.set_best_lap(1)
    mgr.record_data_point(2, 10.0, 1200)

    delta = mgr.get_delta()
    assert delta is not None
    assert delta.delta_ms == 200


@allure.story("Delta")
@allure.title("Delta between two best-lap samples is interpolated")
def test_delta_interpolation():
    """Best lap 1 has 10 m at 1000 ms and 20 m at 2000 ms; lap 2 reaches 15 m at 1700 ms.

    Expected: a best-lap time of 1500 ms at 15 m and a delta of +200 ms."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 20.0, 2000)
    mgr.set_best_lap(1)
    mgr.record_data_point(2, 15.0, 1700)

    delta = mgr.get_delta()
    assert delta is not None
    assert delta.best_time_ms_at_distance == 1500
    assert delta.delta_ms == 200


@allure.story("Delta")
@allure.title("No delta past the best lap's last sample")
def test_delta_missing_best_coverage():
    """Best lap 1 ends at 10 m; lap 2 is at 50 m.

    Expected: get_delta returns None."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.set_best_lap(1)
    mgr.record_data_point(2, 50.0, 4000)

    assert mgr.get_delta() is None


@allure.story("Delta")
@allure.title("No delta when the best lap has no samples")
def test_set_best_lap_without_data():
    """Sets lap 5 as best without recording it, then records a sample on lap 6.

    Expected: get_delta returns None."""
    mgr = LapDeltaManager()
    mgr.set_best_lap(5)
    mgr.record_data_point(6, 100.0, 5000)

    assert mgr.get_delta() is None


@allure.story("Delta")
@allure.title("No delta before a best lap is set")
def test_get_delta_no_best_lap():
    """Records one sample and never sets a best lap.

    Expected: get_delta returns None."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)

    assert mgr.get_delta() is None


@allure.story("Delta")
@allure.title("No delta before any sample is recorded")
def test_get_delta_no_last_point():
    """Sets lap 1 as best without recording anything.

    Expected: get_delta returns None."""
    mgr = LapDeltaManager()
    mgr.set_best_lap(1)

    assert mgr.get_delta() is None

# -------------------------------------- FLASHBACK ---------------------------------------------------------------------

@allure.story("Flashback")
@allure.title("Flashback within a lap trims it and appends the rewind point")
def test_flashback_same_lap():
    """Records 10, 20 and 30 m on lap 1, then flashes back to 18 m on lap 1.

    Expected: lap 1 holds 10 m and the 18 m rewind point with time 0."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 20.0, 2000)
    mgr.record_data_point(1, 30.0, 3000)

    mgr.handle_flashback(1, 18.0)

    assert mgr._dump_state()[1] == [(10.0, 1000), (18.0, 0)]


@allure.story("Flashback")
@allure.title("Flashback between two samples drops everything past the rewind point")
def test_same_lap_flashback_keeps_next_point():
    """Records 10, 30 and 60 m on lap 1, then flashes back to 25 m on lap 1.

    Expected: lap 1 holds 10 m and the 25 m rewind point with time 0."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 30.0, 3000)
    mgr.record_data_point(1, 60.0, 6000)

    mgr.handle_flashback(1, 25.0)

    assert mgr._dump_state()[1] == [(10.0, 1000), (25.0, 0)]


@allure.story("Flashback")
@allure.title("Flashback to an earlier lap wipes the later laps")
def test_flashback_to_previous_lap():
    """Records laps 1 and 2, then flashes back to 20 m on lap 1.

    Expected: lap 2 is gone and lap 1 holds 10 m and the 20 m rewind point with time 0."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 50.0, 3000)
    mgr.record_data_point(2, 10.0, 1200)
    mgr.record_data_point(2, 60.0, 4000)

    mgr.handle_flashback(1, 20.0)

    state = mgr._dump_state()
    assert 2 not in state
    assert state[1] == [(10.0, 1000), (20.0, 0)]


@allure.story("Flashback")
@allure.title("Flashback to an unrecorded lap creates it")
def test_flashback_creates_missing_lap_entry():
    """Flashes back to 50 m on lap 5 with nothing recorded.

    Expected: lap 5 exists and holds only the 50 m rewind point with time 0."""
    mgr = LapDeltaManager()

    mgr.handle_flashback(5, 50.0)

    assert mgr._dump_state()[5] == [(50.0, 0)]


@allure.story("Flashback")
@allure.title("Flashback moves the last recorded point to the rewind point")
def test_last_recorded_point_updates_after_flashback():
    """Records 10, 20 and 30 m on lap 1, then flashes back to 15 m.

    Expected: the last recorded point is at 15 m with time 0."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 10.0, 1000)
    mgr.record_data_point(1, 20.0, 2000)
    mgr.record_data_point(1, 30.0, 3000)

    mgr.handle_flashback(1, 15.0)

    assert mgr._last_recorded_point.distance_m == 15.0
    assert mgr._last_recorded_point.time_ms == 0

# -------------------------------------- INTERPOLATION -----------------------------------------------------------------

@allure.story("Interpolation")
@allure.title("Interpolating on an unrecorded lap gives nothing")
def test_interpolated_time_missing_lap():
    """Asks for the time at 50 m on lap 10 with nothing recorded.

    Expected: None."""
    mgr = LapDeltaManager()

    assert mgr._interpolated_time_for_distance(10, 50.0) is None


@allure.story("Interpolation")
@allure.title("Two samples at the same distance give the earlier sample's time")
def test_interpolated_time_degenerate_case():
    """Records a point at 100 m, then forces a second sample at the same distance with a later time into the
    lap's arrays, and asks for the time at 100 m.

    Expected: 5000 ms, the first sample's time."""
    mgr = LapDeltaManager()
    mgr.record_data_point(1, 100.0, 5000)
    mgr._lap_distances[1].append(100.0)
    mgr._lap_times[1].append(9000)

    assert mgr._interpolated_time_for_distance(1, 100.0) == 5000

# -------------------------------------- MEMORY ------------------------------------------------------------------------

@allure.story("Memory")
@allure.title("The garbage collector visits no recorded sample")
def test_recorded_samples_are_not_gc_tracked():
    """Records 5000 samples on each of 3 laps.

    Expected: the garbage collector reaches nothing inside each lap's storage beyond its type."""
    mgr = LapDeltaManager()
    for lap in range(1, 4):
        for i in range(5000):
            mgr.record_data_point(lap, i * 1.1, i * 17)

    for lap in range(1, 4):
        assert len(gc.get_referents(mgr._lap_distances[lap])) <= 1
        assert len(gc.get_referents(mgr._lap_times[lap])) <= 1
