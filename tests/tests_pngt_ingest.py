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
from dataclasses import dataclass, replace
from typing import Optional

import allure
import numpy as np
import pytest

# Add the parent directory to the Python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from lib.pngt import (DEFAULT_ENCODING, BaseEnvironmentSnapshot,
                      BaseTelemetrySnapshot, CompletedLap,
                      DriverTelemetryRecorder, LapMetadata, RecordedSensor,
                      Sensor, SensorType, EnvironmentTelemetryRecorder)
from lib.pngt.recorder import _INITIAL_CAPACITY

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature("Driver telemetry recorder")]

# ----------------------------------------------------------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _FakeSnapshot(BaseTelemetrySnapshot):
    """Test-only stand-in for a real snapshot object -- subclasses BaseTelemetrySnapshot
    the same way a real consumer's snapshot would (see apps/backend/state_mgmt_layer/data_per_driver's own
    TelemetrySnapshot), just with two fake sensor fields instead of ~40 real ones. This
    suite tests the generic recorder, so it has no reason to depend on apps/backend's
    own (F1-specific) TelemetrySnapshot itself."""
    frame_id: int = 0  # Mandatory in the base; only the frame tests set it
    speed: Optional[float] = None
    gear: Optional[int] = None


def sample_lap_metadata(lap_number: int) -> LapMetadata:
    return LapMetadata(
        lap_number=lap_number,
        lap_time_ms=90000,
        valid=True,
        tyre_compound="Soft",
        tyre_laps=lap_number,
        pit_in_lap=False,
        pit_out_lap=False,
        ers_harvest_limit_j=None,
    )


def _sensors() -> list[RecordedSensor[_FakeSnapshot]]:
    """Test-only sensor catalog for exercising DriverTelemetryRecorder's buffering/
    flashback/export logic -- a real one (e.g. apps/backend's F1_SENSORS) is
    domain-specific and belongs with whatever code builds the real snapshot."""
    return [
        RecordedSensor(Sensor(key="speed", label="Speed", unit="u/s", type=SensorType.CONTINUOUS,
                                    encoding=DEFAULT_ENCODING),
                       field="speed"),
        RecordedSensor(Sensor(key="gear", label="Gear", unit="", type=SensorType.DISCRETE,
                                    encoding=DEFAULT_ENCODING),
                       field="gear"),
    ]


def _recorder() -> DriverTelemetryRecorder:
    return DriverTelemetryRecorder(driver_index=0, sensors=_sensors())


def _drive(recorder: DriverTelemetryRecorder, distances, *, lap: int, t0: int = 0, step_ms: int = 100) -> None:
    """Feed one sample per distance, the lap timer counting up from t0."""
    for i, distance in enumerate(distances):
        recorder.update(_FakeSnapshot(lap_distance=distance, lap_time_ms=t0 + i * step_ms, speed=1.0, gear=1),
                        lap_number=lap)


def _land(recorder: DriverTelemetryRecorder, distance: float, *, lap: int, t: int) -> None:
    """A flashback, then the packet the car landed in, at lap time t."""
    recorder.on_flashback(lap, t)
    _drive(recorder, [distance], lap=lap, t0=t)


def _lists(telemetry) -> dict:
    """Each column as a list, at the float32 precision the recorder stores."""
    return {key: [round(float(value), 3) for value in values] for key, values in telemetry.items()}


def _distances(lap) -> list:
    return _lists(lap.telemetry)["lap_distance"]


def _view(export) -> tuple:
    """An export as plain values, for comparing two exports."""
    in_progress = export.in_progress_lap
    return ([(lap.metadata, _lists(lap.telemetry)) for lap in export.completed_laps],
            None if in_progress is None else (in_progress.metadata, _lists(in_progress.telemetry)))

# ----------------------------------------------------------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Construction")
def test_recorder_rejects_duplicate_sensor_keys():
    sensors = _sensors() + [_sensors()[0]]
    with pytest.raises(ValueError):
        DriverTelemetryRecorder(driver_index=0, sensors=sensors)

# ----------------------------------------------------------------------------------------------------------------------
# DriverTelemetryRecorder -- normal path (no flashback yet)
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Normal path")
def test_recorder_export_before_any_update():
    recorder = _recorder()

    export = recorder.export()

    assert export.driver_index == 0
    assert export.completed_laps == []
    assert export.in_progress_lap is None


@allure.story("Normal path")
def test_recorder_normal_accumulation():
    recorder = _recorder()

    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=100.0, gear=3), lap_number=1)
    recorder.update(_FakeSnapshot(lap_distance=10.0, lap_time_ms=0, speed=150.0, gear=4), lap_number=1)
    recorder.update(_FakeSnapshot(lap_distance=20.0, lap_time_ms=0, speed=200.0, gear=5), lap_number=1)

    export = recorder.export()

    assert export.completed_laps == []
    assert _lists(export.in_progress_lap.telemetry) == {
        "lap_distance": [0.0, 10.0, 20.0],
        "lap_time_ms": [0, 0, 0],
        "frame_id": [0, 0, 0],
        "speed": [100.0, 150.0, 200.0],
        "gear": [3, 4, 5],
    }


@allure.story("Normal path")
def test_recorder_first_update_seeds_lap_number():
    recorder = _recorder()

    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=1.0, gear=1), lap_number=4)

    assert recorder.export().in_progress_lap.metadata.lap_number == 4


@allure.story("Normal path")
@allure.title("A car standing still keeps every sample")
def test_recorder_standing_still_keeps_every_sample():
    """Three samples at 10 m, the speed and the lap timer changing, then one at 11 m.

    Expected: all four are kept, in order."""
    recorder = _recorder()
    for i, (distance, speed) in enumerate(((10.0, 100.0), (10.0, 0.0), (10.0, 5.0), (11.0, 20.0))):
        recorder.update(_FakeSnapshot(lap_distance=distance, lap_time_ms=i * 100, frame_id=i + 1, speed=speed, gear=1),
                        lap_number=1)

    assert _lists(recorder.export().in_progress_lap.telemetry) == {
        "lap_distance": [10.0, 10.0, 10.0, 11.0], "lap_time_ms": [0, 100, 200, 300], "frame_id": [1, 2, 3, 4],
        "speed": [100.0, 0.0, 5.0, 20.0], "gear": [1, 1, 1, 1],
    }


@allure.story("Frames")
@allure.title("Each sample keeps its frame, through a flashback into the {lap_landed_in} lap")
@pytest.mark.parametrize("lap_landed_in", ["in-progress", "completed"])
def test_recorder_frame_per_sample(lap_landed_in):
    """Samples at 10, 20 and 30 m in frames 100 to 102, then the car stands at 30 m for frames 103 and 104. For the
    completed case, the lap ends and the next starts. A flashback then lands in lap 1 at 20 m, in frame 900, at
    the lap time frame 101 had, and the car drives on to 25 m in frame 901.

    Expected: before the flashback the frames are 100 to 104. After it they are 100, 900 and 901: the undone frames
    are gone, and the ones after the landing are higher."""
    recorder = _recorder()

    def sample(distance, frame_id, lap_time_ms):
        recorder.update(_FakeSnapshot(lap_distance=distance, lap_time_ms=lap_time_ms, frame_id=frame_id), lap_number=1)

    for i, distance in enumerate((10.0, 20.0, 30.0, 30.0, 30.0)):
        sample(distance, 100 + i, i * 16)
    assert _lists(recorder.export().in_progress_lap.telemetry)["frame_id"] == [100, 101, 102, 103, 104]
    if lap_landed_in == "completed":
        recorder.on_lap_change(sample_lap_metadata(lap_number=1))
        recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=16, frame_id=105), lap_number=2)

    recorder.on_flashback(1, 16)
    sample(20.0, 900, 16)
    sample(25.0, 901, 32)
    export = recorder.export()
    assert export.completed_laps == []
    assert _lists(export.in_progress_lap.telemetry)["frame_id"] == [100, 900, 901]


@allure.story("Normal path")
@allure.title("A car going backwards keeps every sample")
def test_recorder_going_backwards_keeps_every_sample():
    """The car drives to 30 m, goes back to 10 m and drives on to 40 m, the lap timer rising throughout.

    Expected: every sample is kept, in the order driven."""
    recorder = _recorder()
    distances = [10.0, 30.0, 20.0, 10.0, 20.0, 40.0]
    _drive(recorder, distances, lap=1)

    assert _distances(recorder.export().in_progress_lap) == distances


@allure.story("Normal path")
@allure.title("After the lap timer goes from 90 s to {landing_ms} ms, samples are dropped until it has caught up")
@pytest.mark.parametrize("landing_ms", [16, 40_000])
def test_recorder_timer_reset_drops_until_caught_up(landing_ms):
    """Lap 5 to 5800 m at 90 s. The car then drives on past the line on the same lap number, the timer going to 16 ms
    or, as on an online in lap crossing it in the pit lane, to 40 s. It climbs back to 80 s, then passes 90 s.

    Expected: nothing is kept until the timer is past 90 s, although at 80 s it is only 10 s behind."""
    recorder = _recorder()
    _drive(recorder, [5800.0], lap=5, t0=90_000)
    for distance, lap_time_ms in ((1.0, landing_ms), (3000.0, 60_000), (4000.0, 80_000), (5000.0, 90_100)):
        _drive(recorder, [distance], lap=5, t0=lap_time_ms)

    assert _distances(recorder.export().in_progress_lap) == [5800.0, 5000.0]


@allure.story("Normal path")
@allure.title("A sample whose lap timer went back is dropped ({moved} distance)")
@pytest.mark.parametrize(("moved", "distance"), [("higher", 41.0), ("same", 40.0), ("lower", 30.0)])
def test_recorder_lap_time_decrease_dropped(moved, distance):
    """Lap 5 to 40 m at 1200 ms. The lap timer then drops to 16 ms, as for the AI cars when the player finishes the
    race, with the distance higher, the same or lower. The timer then carries on from 1300 ms at 50 m.

    Expected: only the 16 ms sample is dropped."""
    recorder = _recorder()
    _drive(recorder, [0.0, 20.0, 40.0], lap=5, t0=1000)
    _drive(recorder, [distance], lap=5, t0=16)
    _drive(recorder, [50.0], lap=5, t0=1300)

    telemetry = _lists(recorder.export().in_progress_lap.telemetry)
    assert telemetry["lap_distance"] == [0.0, 20.0, 40.0, 50.0]
    assert telemetry["lap_time_ms"] == [1000, 1100, 1200, 1300]


@allure.story("Normal path")
def test_recorder_missing_sample_value_is_nan():
    # Every sensor is stored float32 now -- NaN is the only missing-value marker,
    # for continuous and discrete sensors alike.
    recorder = _recorder()

    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=None, gear=None), lap_number=1)

    telemetry = recorder.export().in_progress_lap.telemetry
    assert telemetry["speed"][0] != telemetry["speed"][0]  # NaN
    assert telemetry["gear"][0] != telemetry["gear"][0]  # NaN


@allure.story("Normal path")
def test_recorder_on_lap_change_empty_buffer_guard():
    recorder = _recorder()

    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    export = recorder.export()
    assert export.completed_laps == []
    assert export.in_progress_lap is None  # on_lap_change() discarded silently, nothing buffered since


@allure.story("Normal path")
@allure.title("A lap change stores the lap with its metadata and starts the next")
def test_recorder_multi_lap():
    """Two samples on lap 1, a lap change, then a sample on lap 2.

    Expected: lap 1 is stored with the metadata given and its two samples; lap 2 is in progress with one."""
    recorder = _recorder()

    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=100.0, gear=3), lap_number=1)
    recorder.update(_FakeSnapshot(lap_distance=10.0, lap_time_ms=0, speed=150.0, gear=4), lap_number=1)
    lap_1_metadata = sample_lap_metadata(lap_number=1)
    recorder.on_lap_change(lap_1_metadata)

    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=200.0, gear=5), lap_number=2)

    export = recorder.export()

    assert len(export.completed_laps) == 1
    assert export.completed_laps[0].metadata == lap_1_metadata
    assert _lists(export.completed_laps[0].telemetry) == {
        "lap_distance": [0.0, 10.0],
        "lap_time_ms": [0, 0],
        "frame_id": [0, 0],
        "speed": [100.0, 150.0],
        "gear": [3, 4],
    }
    assert export.in_progress_lap.metadata.lap_number == 2  # lap_1_metadata.lap_number + 1
    assert _lists(export.in_progress_lap.telemetry) == {
        "lap_distance": [0.0], "lap_time_ms": [0], "frame_id": [0], "speed": [200.0], "gear": [5],
    }


@allure.story("Normal path")
def test_recorder_export_is_non_mutating():
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=100.0, gear=3), lap_number=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=200.0, gear=5), lap_number=2)

    first = recorder.export()
    second = recorder.export()

    assert _view(first) == _view(second)

@allure.story("Completed laps")
@allure.title("The completed lap lookup follows lap changes and flashbacks")
def test_recorder_has_completed_lap():
    """Laps 4 and 5 are driven, lap 4 to the line. A flashback then returns to lap 4.

    Expected: lap 4 is found only while it is completed, and lap 5 never is."""
    recorder = _recorder()

    with allure.step("Lap 4 in progress: not found"):
        recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0), lap_number=4)
        recorder.update(_FakeSnapshot(lap_distance=10.0, lap_time_ms=100), lap_number=4)
        assert not recorder.has_completed_lap(4)

    with allure.step("Over the line: lap 4 is found, lap 5 is not"):
        recorder.on_lap_change(sample_lap_metadata(lap_number=4))
        recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0), lap_number=5)
        assert recorder.has_completed_lap(4)
        assert not recorder.has_completed_lap(5)

    with allure.step("Flashback into lap 4: not found"):
        recorder.on_flashback(4, 100)
        assert not recorder.has_completed_lap(4)

# ----------------------------------------------------------------------------------------------------------------------
# DriverTelemetryRecorder -- flashback rollback
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Flashback rollback")
@allure.title("A flashback before any sample is ignored")
def test_recorder_flashback_before_any_update_is_ignored():
    """A flashback on a recorder that has had no sample.

    Expected: nothing is recorded, and the lap number comes from the first sample after it."""
    recorder = _recorder()
    recorder.on_flashback(1, 100)
    assert recorder.export().in_progress_lap is None

    _drive(recorder, [5.0], lap=3)
    assert recorder.export().in_progress_lap.metadata.lap_number == 3


@allure.story("Flashback rollback")
@allure.title("A flashback within the lap drops every column's samples from the landing's lap time on")
def test_recorder_flashback_case_a_truncates_within_current_lap():
    """Five samples on lap 1 in frames 1 to 5, 100 ms apart, then a flashback landing at 25 m and 250 ms, in
    frame 6.

    Expected: the first three samples, then the landing one, in every column."""
    recorder = _recorder()
    for i in range(5):
        recorder.update(_FakeSnapshot(lap_distance=i * 10.0, lap_time_ms=i * 100, frame_id=i + 1, speed=100.0 + i,
                                      gear=i), lap_number=1)

    recorder.on_flashback(1, 250)
    recorder.update(_FakeSnapshot(lap_distance=25.0, lap_time_ms=250, frame_id=6, speed=999.0, gear=9), lap_number=1)

    export = recorder.export()
    assert _lists(export.in_progress_lap.telemetry) == {
        "lap_distance": [0.0, 10.0, 20.0, 25.0],
        "lap_time_ms": [0, 100, 200, 250],
        "frame_id": [1, 2, 3, 6],
        "speed": [100.0, 101.0, 102.0, 999.0],
        "gear": [0, 1, 2, 9],
    }
    assert export.completed_laps == []


@allure.story("Flashback rollback")
@pytest.mark.parametrize("lap_landed_in", ["in-progress", "completed"])
@pytest.mark.parametrize(("landed", "kept", "landing"), [
    ("before the spin", 2, 250.0), ("into the reversing", 4, 240.0), ("into the drive forwards", 6, 230.0),
    ("after it", 8, 320.0)])
@allure.title("A flashback {landed} keeps what was driven before that moment ({lap_landed_in} lap)")
def test_recorder_flashback_around_a_spin(landed, kept, landing, lap_landed_in):
    """The car drives to 300 m, goes back to 200 m and drives on to 400 m, so it is at most distances three times. For
    the completed case the lap ends there and the next one starts. A flashback then lands at one of those times, and
    the car drives on to 500 m.

    Expected: the samples driven before the landing, whatever their distance, then the landing one and 500 m."""
    recorder = _recorder()
    driven = [100.0, 200.0, 300.0, 250.0, 200.0, 220.0, 280.0, 310.0, 400.0]
    _drive(recorder, driven, lap=1)
    if lap_landed_in == "completed":
        recorder.on_lap_change(sample_lap_metadata(lap_number=1))
        _drive(recorder, [1.0], lap=2)

    _land(recorder, landing, lap=1, t=(kept - 1) * 100 + 50)
    _drive(recorder, [500.0], lap=1, t0=2000)
    assert _distances(recorder.export().in_progress_lap) == [*driven[:kept], landing, 500.0]


@allure.story("Flashback rollback")
@allure.title("A flashback landing after the completed lap's last sample keeps all of it")
def test_recorder_flashback_past_the_last_sample_keeps_the_whole_lap():
    """Lap 1 ends and lap 2 starts. A flashback lands on lap 1 past its last sample.

    Expected: lap 1 is in progress again with all its samples, then the landing one."""
    recorder = _recorder()
    _drive(recorder, [1.0, 5000.0, 5800.0], lap=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [1.0, 50.0], lap=2)

    _land(recorder, 5800.5, lap=1, t=90_000)
    export = recorder.export()
    assert export.completed_laps == []
    assert _distances(export.in_progress_lap) == [1.0, 5000.0, 5800.0, 5800.5]


@allure.story("Flashback rollback")
@allure.title("Three flashbacks to the same spot leave one trace")
def test_recorder_repeated_rewinds_to_just_after_the_line():
    """Lap 1 to 545 m, then three flashbacks to 42.2 m, each followed by driving on to 450 m.

    Expected: the samples before 42.2 m, one landing sample, and the last drive."""
    recorder = _recorder()
    _drive(recorder, [1.1, 20.0, 39.0, 300.0, 545.0], lap=1)
    for _ in range(3):
        _land(recorder, 42.2, lap=1, t=250)
        _drive(recorder, [200.0, 450.0], lap=1, t0=700)

    assert _distances(recorder.export().in_progress_lap) == [1.1, 20.0, 39.0, 42.2, 200.0, 450.0]


@allure.story("Flashback rollback")
@allure.title("A flashback into the last completed lap restores it, and it can be finalised again")
def test_recorder_flashback_case_b_restores_completed_lap_then_reallows_finalising_it():
    """Two samples on lap 1 and two on lap 2, then a flashback landing on lap 1 between its samples. Lap 1 then ends
    again.

    Expected: lap 1 is in progress again with its first sample and the landing one, in every column, and lap 2 is
    gone. Ending it stores it with the new metadata."""
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, frame_id=1, speed=100.0, gear=1), lap_number=1)
    recorder.update(_FakeSnapshot(lap_distance=10.0, lap_time_ms=100, frame_id=2, speed=110.0, gear=2), lap_number=1)
    original_lap_1 = sample_lap_metadata(lap_number=1)
    recorder.on_lap_change(original_lap_1)
    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, frame_id=3, speed=200.0, gear=3), lap_number=2)
    recorder.update(_FakeSnapshot(lap_distance=5.0, lap_time_ms=50, frame_id=4, speed=210.0, gear=4), lap_number=2)

    recorder.on_flashback(1, 50)
    recorder.update(_FakeSnapshot(lap_distance=5.0, lap_time_ms=50, frame_id=5, speed=999.0, gear=9), lap_number=1)

    export = recorder.export()
    assert export.completed_laps == []
    assert export.in_progress_lap.metadata.lap_number == 1
    assert _lists(export.in_progress_lap.telemetry) == {
        "lap_distance": [0.0, 5.0],
        "lap_time_ms": [0, 50],
        "frame_id": [1, 5],
        "speed": [100.0, 999.0],
        "gear": [1, 9],
    }

    redone_lap_1 = replace(original_lap_1, lap_time_ms=91_000)
    recorder.on_lap_change(redone_lap_1)
    final_export = recorder.export()
    assert [lap.metadata for lap in final_export.completed_laps] == [redone_lap_1]
    assert final_export.in_progress_lap is None


@allure.story("Flashback rollback")
@allure.title("A flashback into a lap that was never stored records it from the landing")
def test_recorder_flashback_case_b_into_unstored_lap_carries_on_from_landing():
    """Lap 1 is discarded before it ends, so only lap 2 has samples. A flashback lands on lap 1 at 5750 m, and it ends
    again.

    Expected: lap 1 is stored with the samples from the landing on, and none of lap 2's."""
    recorder = _recorder()
    _drive(recorder, [3000.0, 5800.0], lap=1)
    recorder.discard_in_progress_lap()
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [1.0, 80.0], lap=2)

    _land(recorder, 5750.0, lap=1, t=94_000)
    _drive(recorder, [5800.0], lap=1, t0=95_000)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    export = recorder.export()
    assert [_distances(lap) for lap in export.completed_laps] == [[5750.0, 5800.0]]
    assert export.in_progress_lap is None


@allure.story("Flashback rollback")
@allure.title("A flashback to before the lap's first sample starts it over")
def test_recorder_flashback_before_first_sample_restarts_lap():
    """One sample on lap 1, then a flashback that undid it, landing at 3 m.

    Expected: lap 1 holds only the landing sample."""
    recorder = _recorder()
    _drive(recorder, [10.0], lap=1, t0=500)
    _land(recorder, 3.0, lap=1, t=100)

    export = recorder.export()
    assert export.in_progress_lap.metadata.lap_number == 1
    assert _distances(export.in_progress_lap) == [3.0]

# ----------------------------------------------------------------------------------------------------------------------
# DriverTelemetryRecorder -- laps that end without a lap change, and partial laps
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Laps that end without a lap change")
@allure.title("A discard at the line drops the out lap and records the flying lap")
def test_recorder_discard_at_the_line_drops_out_lap_and_records_flying_lap():
    """A later quali run: an out lap on lap 2 with positive distances, a discard at the line, then the flying lap on
    the same lap number, up to the lap change.

    Expected: lap 2 holds the flying lap only."""
    recorder = _recorder()
    _drive(recorder, [222.0, 3000.0, 5809.7], lap=2)
    recorder.discard_in_progress_lap()
    _drive(recorder, [1.0, 2900.0, 5809.8], lap=2)
    recorder.on_lap_change(sample_lap_metadata(lap_number=2))

    export = recorder.export()
    assert len(export.completed_laps) == 1
    assert export.completed_laps[0].metadata.lap_number == 2
    assert _distances(export.completed_laps[0]) == [1.0, 2900.0, 5809.8]


@allure.story("Laps that end without a lap change")
def test_recorder_lap_first_seen_mid_way_is_stored_as_recorded():
    """Whether a trace covers the whole lap is for the consumer to judge, from its distances."""
    recorder = _recorder()
    _drive(recorder, [3000.0, 4000.0], lap=3, t0=40000)
    assert _distances(recorder.export().in_progress_lap) == [3000.0, 4000.0]

    recorder.on_lap_change(sample_lap_metadata(lap_number=3))
    _drive(recorder, [1.0, 2000.0], lap=4, t0=16)
    recorder.on_lap_change(sample_lap_metadata(lap_number=4))

    export = recorder.export()
    assert [lap.metadata.lap_number for lap in export.completed_laps] == [3, 4]
    assert _distances(export.completed_laps[0]) == [3000.0, 4000.0]


@allure.story("Laps that end without a lap change")
def test_recorder_discard_in_progress_lap_keeps_completed_laps_and_restarts_cleanly():
    """A pause in updates must not splice two recording periods into one lap."""
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=10, speed=1.0, gear=1), lap_number=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=10, speed=2.0, gear=2), lap_number=2)
    recorder.update(_FakeSnapshot(lap_distance=2.0, lap_time_ms=20, speed=3.0, gear=3), lap_number=2)

    recorder.discard_in_progress_lap()
    assert recorder.export().in_progress_lap is None
    assert len(recorder.export().completed_laps) == 1

    recorder.update(_FakeSnapshot(lap_distance=50.0, lap_time_ms=500, speed=9.0, gear=4), lap_number=2)
    export = recorder.export()
    assert _lists(export.in_progress_lap.telemetry) == {
        "lap_distance": [50.0], "lap_time_ms": [500], "frame_id": [0], "speed": [9.0], "gear": [4],
    }
    assert export.in_progress_lap.metadata.lap_number == 2

@allure.story("Laps that end without a lap change")
def test_recorder_discard_with_next_lap_number_carries_on_under_it():
    """A session skipped to its end: the lap number jumps 4 -> 10 mid-lap. The cut-off lap is
    dropped and what follows is recorded as lap 10."""
    recorder = _recorder()
    _drive(recorder, [1.0, 2000.0], lap=3)
    recorder.on_lap_change(sample_lap_metadata(lap_number=3))
    _drive(recorder, [1.0, 3253.0], lap=4)

    recorder.discard_in_progress_lap(next_lap_number=10)
    _drive(recorder, [3254.0], lap=10)

    export = recorder.export()
    assert [lap.metadata.lap_number for lap in export.completed_laps] == [3]
    assert export.in_progress_lap.metadata.lap_number == 10
    assert _distances(export.in_progress_lap) == [3254.0]

@allure.story("Laps that end without a lap change")
def test_recorder_lap_resumed_after_discard_is_stored_from_the_resume_point():
    """Only the samples after a discard are stored for that lap -- never both recording periods."""
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=10, speed=1.0, gear=1), lap_number=1)
    recorder.discard_in_progress_lap()
    recorder.update(_FakeSnapshot(lap_distance=50.0, lap_time_ms=500, speed=9.0, gear=4), lap_number=1)

    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=10, speed=2.0, gear=2), lap_number=2)
    recorder.on_lap_change(sample_lap_metadata(lap_number=2))
    export = recorder.export()
    assert [_distances(lap) for lap in export.completed_laps] == [[50.0], [1.0]]


@allure.story("Laps that end without a lap change")
def test_recorder_lap_change_with_empty_buffers_still_advances_lap_number():
    """Recording paused across a lap boundary: the resumed lap must carry the sim's lap number."""
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=1.0, lap_time_ms=10, speed=1.0, gear=1), lap_number=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    recorder.on_lap_change(sample_lap_metadata(lap_number=2))  # no samples recorded during lap 2
    recorder.update(_FakeSnapshot(lap_distance=5.0, lap_time_ms=50, speed=2.0, gear=2), lap_number=3)
    export = recorder.export()
    assert len(export.completed_laps) == 1
    assert export.in_progress_lap.metadata.lap_number == 3

# ----------------------------------------------------------------------------------------------------------------------
# DriverTelemetryRecorder -- start lights
# ----------------------------------------------------------------------------------------------------------------------

def _standing_starts(recorder: DriverTelemetryRecorder) -> dict:
    """standing_start per lap number, the in-progress lap included."""
    export = recorder.export()
    laps = [*export.completed_laps, *([export.in_progress_lap] if export.in_progress_lap else [])]
    return {lap.metadata.lap_number: lap.metadata.standing_start for lap in laps}


@allure.story("Start lights")
@allure.title("Start lights mark the current lap a standing start, and only that lap")
def test_recorder_start_lights_mark_the_current_lap():
    """Samples on lap 1, start lights, more samples, then laps 2 and 3. on_lap_change() is given metadata with
    standing_start left False.

    Expected: lap 1 is a standing start while in progress and once stored. Laps 2 and 3 are not."""
    recorder = _recorder()
    _drive(recorder, [160.0], lap=1)
    recorder.on_start_lights()
    _drive(recorder, [160.5, 3000.0], lap=1, t0=100)
    assert _standing_starts(recorder) == {1: True}

    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [0.5, 3000.0], lap=2)
    recorder.on_lap_change(sample_lap_metadata(lap_number=2))
    _drive(recorder, [0.5], lap=3)
    assert _standing_starts(recorder) == {1: True, 2: False, 3: False}


@allure.story("Start lights")
@allure.title("Start lights before the lap's first sample still mark it")
def test_recorder_start_lights_before_any_sample():
    """Start lights before any update, as for a car whose samples only start after the lights.

    Expected: the lap recorded next is a standing start."""
    recorder = _recorder()
    recorder.on_start_lights()
    _drive(recorder, [-0.6, 0.1, 3000.0], lap=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    assert _standing_starts(recorder) == {1: True}


@allure.story("Start lights")
@allure.title("Discarding the in-progress lap clears its standing start")
def test_recorder_discard_clears_the_standing_start():
    """Start lights on lap 1, then the in-progress lap is discarded and recording resumes on the same lap.

    Expected: the resumed lap is not a standing start: its start was dropped with the discard."""
    recorder = _recorder()
    _drive(recorder, [160.0], lap=1)
    recorder.on_start_lights()
    recorder.discard_in_progress_lap()
    _drive(recorder, [2000.0, 3000.0], lap=1)

    assert _standing_starts(recorder) == {1: False}


@allure.story("Start lights")
@allure.title("A flashback into a stored standing start keeps the flag")
def test_recorder_flashback_into_a_standing_start_keeps_it():
    """Start lights on lap 1, lap 1 stored, then a flashback from lap 2 back into lap 1 and lap 1 finished again.

    Expected: the restored lap 1 is still a standing start while in progress and once stored again. Lap 2, driven
    again after it, is not."""
    recorder = _recorder()
    recorder.on_start_lights()
    _drive(recorder, [160.0, 3000.0, 5800.0], lap=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [0.5, 100.0], lap=2)

    _land(recorder, 4000.0, lap=1, t=150)
    assert _standing_starts(recorder) == {1: True}

    _drive(recorder, [5800.0], lap=1, t0=90000)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [0.5], lap=2)
    assert _standing_starts(recorder) == {1: True, 2: False}


@allure.story("Start lights")
@allure.title("A flashback into an unstored lap is no standing start")
def test_recorder_flashback_into_an_unstored_lap_clears_the_flag():
    """Start lights on lap 2, then a flashback into lap 1, which was never stored.

    Expected: lap 1, recorded from the landing point, is not a standing start."""
    recorder = _recorder()
    _drive(recorder, [3000.0], lap=1)
    recorder.discard_in_progress_lap()
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    recorder.on_start_lights()
    _drive(recorder, [160.0], lap=2)

    _land(recorder, 5750.0, lap=1, t=94000)
    assert _standing_starts(recorder) == {1: False}

# ----------------------------------------------------------------------------------------------------------------------
# DriverTelemetryRecorder -- lap buffer
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Lap buffer")
@pytest.mark.parametrize("count", [_INITIAL_CAPACITY - 1, _INITIAL_CAPACITY, _INITIAL_CAPACITY + 1,
                                   2 * _INITIAL_CAPACITY + 1],
                         ids=["below", "exactly-full", "one-over", "two-growths"])
@allure.title("A lap of {count} samples keeps every sample")
def test_recorder_keeps_every_sample_around_the_initial_capacity(count):
    """One lap of count samples around the initial buffer capacity: one short of it, exactly filling it, one over
    (the first growth), and twice it plus one (two growths). Then the lap change.

    Expected: the completed lap holds every sample, in order, distances and lap times both."""
    recorder = _recorder()
    _drive(recorder, [i * 0.5 for i in range(count)], lap=1, step_ms=16)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    telemetry = recorder.export().completed_laps[0].telemetry
    assert telemetry["lap_distance"].tolist() == [i * 0.5 for i in range(count)]
    assert telemetry["lap_time_ms"].tolist() == [i * 16 for i in range(count)]


@allure.story("Lap buffer")
@allure.title("A flashback into a lap longer than the initial buffer restores it whole")
def test_recorder_flashback_restores_a_lap_longer_than_the_initial_capacity():
    """A completed lap 1 of initial capacity + 1000 samples, one metre apart, then a few samples into lap 2. A
    flashback lands in lap 1 at 5500.5 m, the car drives on to 5600 m, and lap 1 ends again.

    Expected: lap 1 holds the samples up to 5500 m, the landing sample, then the ones after it."""
    recorder = _recorder()
    _drive(recorder, [float(i) for i in range(_INITIAL_CAPACITY + 1000)], lap=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [1.0, 2.0], lap=2)

    _land(recorder, 5500.5, lap=1, t=550_050)
    _drive(recorder, [float(i) for i in range(5501, 5601)], lap=1, t0=550_100)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    distances = recorder.export().completed_laps[0].telemetry["lap_distance"].tolist()
    assert distances == [float(i) for i in range(5501)] + [5500.5] + [float(i) for i in range(5501, 5601)]


@allure.story("Lap buffer")
@allure.title("Exported telemetry is read-only float32")
def test_recorder_exports_read_only_float32_arrays():
    """A completed lap and an in-progress lap, then an export.

    Expected: every telemetry value of both laps is a float32 array that can't be written to, or be made writeable
    again, so a consumer can't change what a later export returns."""
    recorder = _recorder()
    _drive(recorder, [0.0, 10.0], lap=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))
    _drive(recorder, [0.0], lap=2)

    export = recorder.export()
    for lap in (export.completed_laps[0], export.in_progress_lap):
        for values in lap.telemetry.values():
            assert values.dtype == np.float32
            assert not values.flags.writeable
            with pytest.raises(ValueError):
                values.flags.writeable = True
    with pytest.raises(ValueError):
        export.completed_laps[0].telemetry["speed"][0] = 0.0


@allure.story("Lap buffer")
@allure.title("Two exports of the same laps compare equal, a changed sample makes them unequal")
def test_recorder_exports_compare_by_value():
    """A completed lap with a sample whose speed is unavailable (stored as NaN), then two exports.

    Expected: the exports are equal, the NaNs included. The same lap with one speed changed is not equal."""
    recorder = _recorder()
    recorder.update(_FakeSnapshot(lap_distance=0.0, lap_time_ms=0, speed=100.0, gear=3), lap_number=1)
    recorder.update(_FakeSnapshot(lap_distance=10.0, lap_time_ms=100, speed=None, gear=3), lap_number=1)
    recorder.on_lap_change(sample_lap_metadata(lap_number=1))

    first, second = recorder.export(), recorder.export()
    assert first == second

    lap = first.completed_laps[0]
    changed = CompletedLap(metadata=lap.metadata,
                           telemetry={**lap.telemetry, "speed": np.array([101.0, np.nan], dtype=np.float32)})
    assert changed != lap

# ----------------------------------------------------------------------------------------------------------------------
# Environment telemetry recorder
# ----------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _FakeEnvironmentSnapshot(BaseEnvironmentSnapshot):
    """Test-only session snapshot with two fake environment sensors."""
    rain: Optional[int] = None
    temp: Optional[float] = None


def _environment_sensor(key: str, sensor_type: SensorType) -> RecordedSensor[_FakeEnvironmentSnapshot]:
    return RecordedSensor(Sensor(key=key, label=key.title(), unit="", type=sensor_type, encoding=DEFAULT_ENCODING),
                          field=key)


def _environment_recorder() -> EnvironmentTelemetryRecorder[_FakeEnvironmentSnapshot]:
    return EnvironmentTelemetryRecorder([_environment_sensor("rain", SensorType.DISCRETE),
                                     _environment_sensor("temp", SensorType.CONTINUOUS)])


def _environment_recording(recorder: EnvironmentTelemetryRecorder) -> dict[str, list]:
    """The export's arrays as lists, NaN as None."""
    return {key: [None if np.isnan(v) else v for v in values.tolist()]
            for key, values in recorder.export().telemetry.items()}


@allure.story("Environment telemetry recorder")
@allure.title("A session recorder keeps one sample per update, None as NaN")
def test_session_recorder_keeps_each_update() -> None:
    """Update a session recorder on frames 100, 130 and 160, the last without a temperature.

    Expected: export() holds frame_id and each sensor, one sample per update in order, NaN for the missing
    temperature, and the sensors' manifest entries. Its arrays are read-only."""
    recorder = _environment_recorder()
    for frame_id, rain, temp in ((100, 0, 31.0), (130, 0, 31.0), (160, 3, None)):
        recorder.update(_FakeEnvironmentSnapshot(frame_id=frame_id, timeline_frame=frame_id, rain=rain, temp=temp))

    # timeline_frame isn't exported
    assert _environment_recording(recorder) == {"frame_id": [100, 130, 160], "rain": [0, 0, 3], "temp": [31, 31, None]}
    export = recorder.export()
    assert [sensor.key for sensor in export.sensors] == ["rain", "temp"]
    assert all(not values.flags.writeable for values in export.telemetry.values())


@allure.story("Environment telemetry recorder")
@allure.title("A session recorder exports None before its first update")
def test_session_recorder_exports_none_when_empty() -> None:
    """Export a session recorder that was never updated.

    Expected: None."""
    assert _environment_recorder().export() is None


@allure.story("Environment telemetry recorder")
@allure.title("An update on timeline frame {timeline_frame} keeps the samples on frames {kept}")
@pytest.mark.parametrize(("timeline_frame", "kept"), [
    (99, []),
    (100, []),
    (101, [100]),
    (130, [100]),
    (131, [100, 130]),
    (159, [100, 130]),
    (160, [100, 130, 160]),
    (161, [100, 130, 160]),
])
def test_session_recorder_rewind_on_update(timeline_frame: int, kept: list) -> None:
    """Update a session recorder on frames 100, 130 and 160, with timeline frames equal to them, then once on
    frame 600 with timeline_frame.

    Expected: a timeline frame before the last one is a rewind, which drops the samples at or past it. The same
    frame again isn't. The samples before it are kept, then the one on frame 600."""
    recorder = _environment_recorder()
    for frame in (100, 130, 160):
        recorder.update(_FakeEnvironmentSnapshot(frame_id=frame, timeline_frame=frame, rain=0, temp=30.0))
    recorder.update(_FakeEnvironmentSnapshot(frame_id=600, timeline_frame=timeline_frame, rain=0, temp=30.0))

    assert _environment_recording(recorder)["frame_id"] == [*kept, 600]


@allure.story("Environment telemetry recorder")
@allure.title("on_frame() with (timeline frame, frame_id) {calls} between samples keeps the samples on frames {kept}")
@pytest.mark.parametrize(("calls", "kept"), [
    (((161, 161), (175, 175)), [100, 130, 160]),
    (((140, 161),), [100, 130]),
    (((175, 175), (140, 176)), [100, 130]),
    (((140, 161), (150, 171), (120, 172)), [100]),
    (((0, 0),), [100, 130, 160]),
    (((0, 0), (0, 0), (140, 161)), [100, 130]),
    (((140, 159),), [100, 130, 160]),
])
def test_session_recorder_rewind_on_frame(calls: tuple, kept: list) -> None:
    """Update a session recorder on frames 100, 130 and 160, with timeline frames equal to them, call on_frame()
    with each of calls, then update on frame 600 with timeline frame 176.

    Expected: a timeline frame before the last one, with frame_id at or past the highest seen, drops the samples at
    or past it, so the cut lands where the rewind did, not at the next sample. Frames going forward drop nothing,
    and so does a frame_id below the highest, as the game sends when a session ends or starts over."""
    recorder = _environment_recorder()
    for frame in (100, 130, 160):
        recorder.update(_FakeEnvironmentSnapshot(frame_id=frame, timeline_frame=frame, rain=0, temp=30.0))
    for timeline_frame, frame_id in calls:
        recorder.on_frame(timeline_frame, frame_id)
    recorder.update(_FakeEnvironmentSnapshot(frame_id=600, timeline_frame=176, rain=0, temp=30.0))

    assert _environment_recording(recorder)["frame_id"] == [*kept, 600]


@allure.story("Environment telemetry recorder")
@allure.title("A session recorder refuses a sensor list that is {case}")
@pytest.mark.parametrize("case", ["empty", "repeating a key", "using frame_id"])
def test_session_recorder_refuses_bad_sensors(case: str) -> None:
    """Build a session recorder with no sensors, two sensors with one key, or a sensor keyed frame_id.

    Expected: ValueError."""
    sensors = {"empty": [],
               "repeating a key": [_environment_sensor("rain", SensorType.DISCRETE)] * 2,
               "using frame_id": [_environment_sensor("frame_id", SensorType.DISCRETE)]}[case]
    with pytest.raises(ValueError):
        EnvironmentTelemetryRecorder(sensors)
