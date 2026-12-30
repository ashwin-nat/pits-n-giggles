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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass, replace
from operator import attrgetter
from typing import Generic, Optional, Sequence, TypeVar

import numpy as np

from .dto import (FRAME_ID, MANDATORY_TELEMETRY_KEYS, CompletedLap,
                  DriverExportData, LapMetadata, Sensor, EnvironmentTelemetryData)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_INITIAL_CAPACITY = 5000  # samples: over half of 9,759 saved laps fit (median 4,961). Doubles when full
_LAP_TIME_COL = MANDATORY_TELEMETRY_KEYS.index("lap_time_ms")

# A lap timer set back while the car drives on. In F1 recordings those step back under 8 s and land above 6 s, resets
# land at 50 ms or less, and an online in lap crossing the line in the pit lane steps back over 50 s
_MIN_SET_BACK_LANDING_MS = 1000
_MAX_SET_BACK_MS = 20_000

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(slots=True)
class BaseTelemetrySnapshot:
    """The mandatory fields every real snapshot carries, regardless of which sensors
    A real snapshot subclasses this and adds its own sensor fields -- also with `slots=True`"""
    lap_distance: float   # metres from start line
    lap_time_ms: int      # elapsed time this lap, milliseconds
    frame_id: int         # the sim's frame counter, which never goes back in a session

@dataclass(slots=True)
class BaseEnvironmentSnapshot:
    """The mandatory fields of every session snapshot. A real one subclasses this, also with `slots=True`"""
    frame_id: int         # the sim's frame counter, which never goes back in a session
    timeline_frame: int   # a frame counter that goes back on a rewind; not written, used to drop undone samples

# Each kept sample's timeline frame, which rises with frame_id since every rewind is cut
_TIMELINE_FRAME = "timeline_frame"
_TIMELINE_COL = 1

S = TypeVar("S", bound=BaseTelemetrySnapshot)
P = TypeVar("P", bound=BaseEnvironmentSnapshot)
T = TypeVar("T")

@dataclass(frozen=True)
class RecordedSensor(Generic[T]):
    """One sensor: its manifest entry (`config`) plus the snapshot attribute it is read from
    (`field`). A None value means "unavailable this packet" and is stored as NaN. Which snapshot
    field backs which key is decided by whoever builds the `RecordedSensor` list (e.g.
    apps/backend's F1_SENSORS). A derived value belongs in its own snapshot field."""
    config: Sensor
    field: str

class _LapBuffer:
    """One lap's samples, or the environment telemetry's: a float32 row per sample, a column per key. Grows by
    doubling."""

    __slots__ = ("_keys", "_data", "n")

    def __init__(self, keys: tuple[str, ...]) -> None:
        self._keys = keys
        # Column-major, so each column copies out contiguous. No rows until the first sample: empty car slots get none
        self._data = np.empty((0, len(keys)), dtype=np.float32, order="F")
        self.n = 0

    def append(self, row: tuple) -> None:
        """Add a sample. None values become NaN."""
        if self.n == len(self._data):
            self._reserve(max(_INITIAL_CAPACITY, 2 * self.n))
        self._data[self.n] = row
        self.n += 1

    def last(self, col: int) -> float:
        """The last sample's value in column col."""
        return float(self._data[self.n - 1, col])

    def first_at_or_past(self, col: int, value: float) -> int:
        """The index of the first sample whose column col is at least value, or the sample count if there is none. The
        column may go back."""
        # As float32, or numpy compares a float in float64 and keeps a stored sample equal to value
        reached = self._data[:self.n, col] >= np.float32(value)
        return int(reached.argmax()) if reached.any() else self.n

    def truncate(self, n: int) -> None:
        """Keep the first n samples."""
        self.n = n

    def columns(self) -> dict[str, np.ndarray]:
        """A read-only copy of each column, keyed by its key."""
        out = {}
        for col, key in enumerate(self._keys):
            values = self._data[:self.n, col].copy()
            values.flags.writeable = False
            # A view: numpy won't make it writeable again while its base is read-only, an owning array it would
            out[key] = values[:]
        return out

    def load(self, columns: dict[str, np.ndarray]) -> None:
        """Replace the contents with columns, as columns() returns them."""
        # No growth needed: columns were recorded in this buffer, which never shrinks
        self.n = len(columns[self._keys[0]])
        for col, key in enumerate(self._keys):
            self._data[:self.n, col] = columns[key]

    def _reserve(self, capacity: int) -> None:
        grown = np.empty((capacity, len(self._keys)), dtype=np.float32, order="F")
        grown[:self.n] = self._data[:self.n]
        self._data = grown

class DriverTelemetryRecorder(Generic[S]):
    """Accumulates one driver's telemetry history for a session. One instance per
    driver; internal state is opaque. No I/O, no knowledge of the .pngt format.

    `_current_lap_number` is seeded from the sim's lap number by the first update(), and
    advanced by on_lap_change() (lap_number + 1). The recorder detects no lap events itself --
    the caller reports lap changes, laps that end without one, flashbacks and start lights. It only buckets
    samples by lap: whether a lap's trace is complete is for the consumer to judge.
    """

    def __init__(self, driver_index: int, sensors: Sequence[RecordedSensor[S]]) -> None:
        self._driver_index = driver_index
        self._sensors = tuple(sensors)

        keys = [sensor.config.key for sensor in self._sensors]
        if len(keys) != len(set(keys)):
            raise ValueError(f"sensors must have unique keys, got duplicates in {keys!r}")

        # One C-level call reads a whole sample, in column order
        self._read_row = attrgetter(*MANDATORY_TELEMETRY_KEYS, *(sensor.field for sensor in self._sensors))
        self._current_lap_number: Optional[int] = None
        self._buffer = _LapBuffer((*MANDATORY_TELEMETRY_KEYS, *keys))
        self._completed_laps: list[CompletedLap] = []
        self._standing_start = False
        self._timer_was_reset = False   # dropping samples until the lap timer is past the last one kept

    def update(self, snapshot: S, lap_number: int) -> None:
        """Called on every lap data packet, with the sim's current lap number. Keeps the sample, also of a car standing
        still or going backwards, unless the lap timer was reset: then samples are dropped until it has caught up."""
        # F1 zeroes the timer behind the line when a car reverses over it, and those of the cars still running when
        # the player finishes the race
        if self._buffer.n and snapshot.lap_time_ms < self._buffer.last(_LAP_TIME_COL):
            if self._timer_was_reset or not self._is_set_back(snapshot.lap_time_ms):
                self._timer_was_reset = True
                return

        self._timer_was_reset = False
        self._buffer.append(self._read_row(snapshot))
        if self._current_lap_number is None:
            self._current_lap_number = lap_number

    def on_start_lights(self) -> None:
        """Called on the sim's start lights and lights out: the current lap starts from the grid, a race start or a
        restart after a red flag. Sets standing_start in that lap's metadata."""
        self._standing_start = True

    def on_lap_change(self, metadata: LapMetadata) -> None:
        """Called when the sim's lap number increments by 1."""
        if self._buffer.n:
            self._completed_laps.append(CompletedLap(metadata=replace(metadata, standing_start=self._standing_start),
                                                     telemetry=self._buffer.columns()))
            self._buffer.truncate(0)
        # else nothing to keep: no samples since the last lap change. Keep the lap number current.
        self._current_lap_number = metadata.lap_number + 1
        self._standing_start = False

    def discard_in_progress_lap(self, next_lap_number: Optional[int] = None) -> None:
        """Drop the current lap's samples, for a lap that ends without being driven to the line (garage,
        out lap -> flying lap, a pause in updates, the sim skipping the session to its end). Completed
        laps are kept. Recording carries on under next_lap_number if given, else the same lap number."""
        self._buffer.truncate(0)
        self._standing_start = False
        if next_lap_number is not None:
            self._current_lap_number = next_lap_number

    def on_flashback(self, lap_number: int, landing_lap_time_ms: int) -> None:
        """Called when the sim rewinds, before the update() for the packet the car landed in. Drops everything recorded
        from landing_lap_time_ms into lap_number on."""
        if self._current_lap_number is None:
            return
        if lap_number < self._current_lap_number:
            self._reopen_lap(lap_number)
        # The first match: if the timer was set back, this may drop too much, but never keeps an undone sample. An out
        # lap's timer stays at 0, so all of it goes, which is fine: the flying lap discards it anyway
        self._buffer.truncate(self._buffer.first_at_or_past(_LAP_TIME_COL, landing_lap_time_ms))

    def has_completed_lap(self, lap_number: int) -> bool:
        """Whether export() would have this lap among its completed laps."""
        return any(lap.metadata.lap_number == lap_number for lap in self._completed_laps)

    def export(self) -> DriverExportData:
        """May be called multiple times safely -- never mutates internal state. Each telemetry value is
        a read-only float32 array."""
        completed_laps = [
            CompletedLap(metadata=lap.metadata, telemetry=dict(lap.telemetry))
            for lap in self._completed_laps
        ]

        in_progress_lap = None
        if self._buffer.n:
            in_progress_lap = CompletedLap(
                metadata=LapMetadata(
                    lap_number=self._current_lap_number if self._current_lap_number is not None else 1,
                    lap_time_ms=None,
                    valid=False,
                    tyre_compound="",
                    tyre_laps=0,
                    pit_in_lap=False,
                    pit_out_lap=False,
                    ers_harvest_limit_j=None,
                    standing_start=self._standing_start,
                ),
                telemetry=self._buffer.columns(),
            )

        return DriverExportData(
            driver_index=self._driver_index,
            completed_laps=completed_laps,
            in_progress_lap=in_progress_lap,
        )

    def _is_set_back(self, lap_time_ms: int) -> bool:
        """Whether a lap timer below the last kept sample's was set back by the sim mid-lap, rather than reset."""
        step_ms = self._buffer.last(_LAP_TIME_COL) - lap_time_ms
        return lap_time_ms > _MIN_SET_BACK_LANDING_MS and step_ms <= _MAX_SET_BACK_MS

    def _reopen_lap(self, lap_number: int) -> None:
        """Replace the in-progress lap with the last completed one. Its metadata is discarded:
        on_lap_change() brings new metadata when it ends again."""
        if not self._completed_laps or self._completed_laps[-1].metadata.lap_number != lap_number:
            # The lap being returned to was never stored -- carry on from the landing point
            self.discard_in_progress_lap(next_lap_number=lap_number)
            return

        restored = self._completed_laps.pop()
        self._buffer.load(restored.telemetry)
        self._current_lap_number = lap_number
        self._standing_start = restored.metadata.standing_start


class EnvironmentTelemetryRecorder(Generic[P]):
    """Accumulates the environment sensors, which belong to no driver or lap, for a session: one sample
    per update(), keyed by the snapshot's frame_id. A rewind drops the samples it undid. No I/O, no knowledge of
    the .pngt format."""

    def __init__(self, sensors: Sequence[RecordedSensor[P]]) -> None:
        self._sensors = tuple(sensors)
        keys = [sensor.config.key for sensor in self._sensors]
        if not keys or len(keys) != len(set(keys)) or FRAME_ID in keys:
            raise ValueError(f"sensors must be one or more unique keys other than {FRAME_ID!r}, got {keys!r}")

        self._read_row = attrgetter(FRAME_ID, _TIMELINE_FRAME, *(sensor.field for sensor in self._sensors))
        self._buffer = _LapBuffer((FRAME_ID, _TIMELINE_FRAME, *keys))
        self._last_frame = 0
        self._max_frame_id = 0

    def on_frame(self, timeline_frame: int, frame_id: int) -> None:
        """Called with the frames of everything the caller sees, not only samples, to cut a rewind where it lands.
        A rewind sets timeline_frame back with frame_id at or past the highest seen: the samples at or past
        timeline_frame are dropped. A frame_id below the highest is no rewind (a session ending or starting over)
        and is ignored."""
        if frame_id < self._max_frame_id:
            return
        self._max_frame_id = frame_id
        if timeline_frame < self._last_frame:
            self._buffer.truncate(self._buffer.first_at_or_past(_TIMELINE_COL, timeline_frame))
        self._last_frame = timeline_frame

    def update(self, snapshot: P) -> None:
        """Called on every sample of the environment sensors. frame_id must not go back. Calls on_frame() with the
        snapshot's frames first."""
        self.on_frame(snapshot.timeline_frame, snapshot.frame_id)
        self._buffer.append(self._read_row(snapshot))

    def export(self) -> Optional[EnvironmentTelemetryData]:
        """The samples so far, None before the first. Never mutates internal state."""
        if not self._buffer.n:
            return None
        telemetry = self._buffer.columns()
        del telemetry[_TIMELINE_FRAME]
        return EnvironmentTelemetryData(sensors=[sensor.config for sensor in self._sensors], telemetry=telemetry)
