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

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence

import numpy as np

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# The arrays every lap holds, defined by the format; sensor keys are the recording app's
LAP_DISTANCE = "lap_distance"
LAP_TIME_MS = "lap_time_ms"
FRAME_ID = "frame_id"
MANDATORY_TELEMETRY_KEYS = (LAP_DISTANCE, LAP_TIME_MS, FRAME_ID)
SESSION_DATA_DIR = "session_data"
ENVIRONMENT_TELEMETRY_ENTRY = "environment_telemetry.npz"
INT32_MAX = 2**31 - 1
ENCODING_ORDERS = (0, 1, 2)

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class SensorType(Enum):
    """How the viewer must interpolate this sensor's values between samples."""
    CONTINUOUS = "continuous"
    DISCRETE = "discrete"

@dataclass(frozen=True)
class SensorEncoding:
    """How a file stores an array, from v2 on: round(v / scale), differenced `order` times (0, 1 or 2), in the
    narrowest of |i1, <i2, <i4 that holds the lap. Decoded values are within scale / 2 of the original."""
    scale: float
    order: int

    def __post_init__(self) -> None:
        if self.order not in ENCODING_ORDERS:
            raise ValueError(f"Invalid encoding order {self.order!r}; expected one of {ENCODING_ORDERS}")
        if not (math.isfinite(self.scale) and self.scale > 0):
            raise ValueError(f"Invalid encoding scale {self.scale!r}; expected a finite number above 0")

    @property
    def max_steps(self) -> int:
        """Largest |round(v / scale)| it stores. Any `order` differences of values within it fit int32."""
        return INT32_MAX >> self.order

# Read for every array of a v1 file, whose manifest has no encodings: the identity on its stored f32
DEFAULT_ENCODING = SensorEncoding(scale=1, order=0)

# How the mandatory columns, which are not sensors, are stored
MANDATORY_TELEMETRY_ENCODINGS = {
    LAP_DISTANCE: SensorEncoding(scale=0.01, order=2),
    LAP_TIME_MS: SensorEncoding(scale=1, order=1),
    FRAME_ID: SensorEncoding(scale=1, order=1),
}

# How the environment telemetry's columns that are not sensors are stored
ENVIRONMENT_CHANNEL_ENCODINGS = {
    FRAME_ID: SensorEncoding(scale=1, order=1),
}

@dataclass(frozen=True)
class Sensor:
    """A sensor registry entry: manifest.json's {key: {label, unit, type, encoding, range?}}. `range`, when
    given, is the sensor's known-fixed (min, max) -- e.g. throttle/brake are 0-100 -- and
    is a hint for viewers (axis scaling); it is not enforced against recorded values.

    `encoding` is how the file stores the sensor, from v2 on. A v1 file stores every sensor as float32 and
    reads back with DEFAULT_ENCODING."""
    key: str
    label: str
    unit: str
    type: SensorType
    encoding: SensorEncoding
    range: Optional[tuple[float, float]] = None
    should_display: Optional[bool] = True

    def __post_init__(self) -> None:
        # Code bugs only: the reader and the discovery cache build both from file data before getting here
        assert isinstance(self.type, SensorType), f"{self.key!r}: type {self.type!r} is not a SensorType"
        assert isinstance(self.encoding, SensorEncoding), f"{self.key!r}: encoding {self.encoding!r} is not a SensorEncoding"
        if self.range is not None and self.range[0] >= self.range[1]:
            raise ValueError(f"Invalid range {self.range!r} for sensor {self.key!r}; expected (min, max) with min < max")
        if (self.range is not None and
                max(abs(self.range[0]), abs(self.range[1])) / self.encoding.scale > self.encoding.max_steps):
            raise ValueError(f"Range {self.range!r} of sensor {self.key!r} does not fit in int32 at "
                             f"{self.encoding!r}")
        if self.type == SensorType.DISCRETE:
            assert self.encoding.scale == 1 and self.encoding.order == 0 # Must be caught at dev time

@dataclass(frozen=True)
class SessionDataEntry:
    """An opaque caller-owned blob, stored as `session_data/<file_name>` (the `session_data` section).
    `file_name` is a plain file name like "<stem>.json"; the library never parses `payload`."""
    file_name: str
    payload: bytes

    def __post_init__(self) -> None:
        if not self.file_name or self.file_name in {".", ".."} or "/" in self.file_name or "\\" in self.file_name:
            raise ValueError(f"Invalid session data file name {self.file_name!r}; expected a plain file name")

    @property
    def entry_name(self) -> str:
        """The entry's path inside the archive."""
        return f"{SESSION_DATA_DIR}/{self.file_name}"

@dataclass(frozen=True)
class LapTelemetryPaths:
    """Where the lap_telemetry section's entries are in the archive. header.json lists them under
    `contents.lap_telemetry` for completeness; readers use these fixed names, not the header's.

    Attributes:
        session (str): Session metadata JSON.
        sensor_manifest (str): Sensor registry JSON.
        drivers (str): Driver list JSON.
        drivers_dir (str): Directory of per-driver folders, each holding laps.json and the lap_NNN.npz files.
    """
    session: str = "session.json"
    sensor_manifest: str = "manifest.json"
    drivers: str = "drivers.json"
    drivers_dir: str = "drivers"

    def driver_dir(self, driver_index: int) -> str:
        return f"{self.drivers_dir}/{driver_index:02d}"

    def laps_entry(self, driver_index: int) -> str:
        return f"{self.driver_dir(driver_index)}/laps.json"

    def lap_entry(self, driver_index: int, lap_number: int) -> str:
        return f"{self.driver_dir(driver_index)}/lap_{lap_number:03d}.npz"

@dataclass(frozen=True)
class Contents:
    """Which sections a .pngt file holds, from header.json's `contents`.

    Attributes:
        lap_telemetry (bool): The file holds a lap recording.
        session_data (Optional[str]): Archive entry name of the session JSON, None if the file has none.
    """
    lap_telemetry: bool
    session_data: Optional[str]

@dataclass(frozen=True)
class Track:
    id: int  # the sim's own TrackID enum value, e.g. 10 = Spa
    name: str

@dataclass(frozen=True)
class SessionBest:
    driver_index: int
    lap_number: int
    lap_time_ms: int

@dataclass(frozen=True)
class SessionLaps:
    """session.json's `laps`: how many laps the file holds, over every driver, and the fastest valid one."""
    count: int
    session_best: Optional[SessionBest]

@dataclass(frozen=True)
class SessionMetadata:
    """Caller-filled session identity. The writer works out `laps` from the laps; see Session."""
    session_uid: int
    session_name: str
    session_type: str
    app_version: str
    game_year: int
    formula: str
    game_version: str
    timestamp: str  # ISO-8601, passed through verbatim, never parsed
    track: Track
    # Lap length in metres. kw_only so Session can keep adding required
    # fields after it; None in files written before this existed, or when unknown.
    track_length_m: Optional[int] = field(default=None, kw_only=True)
    # The recording player's driver index, the lap distances where sectors 2 and 3 start,
    # and the battery size in joules. None when unknown.
    player_index: Optional[int] = field(default=None, kw_only=True)
    sector_starts_m: Optional[tuple[float, float]] = field(default=None, kw_only=True)
    ers_max_capacity_j: Optional[float] = field(default=None, kw_only=True)

@dataclass(frozen=True)
class DriverRecord:
    """Caller-filled driver identity. The writer sets is_telemetry_public from whether the driver has
    telemetry; see Driver."""
    driver_index: int
    name: str
    team: str
    car_number: int
    nationality: Optional[str]
    platform: Optional[str]

@dataclass(frozen=True)
class LapMetadata:
    """Caller-filled lap facts. The writer adds num_points and is_good; see LapRow."""
    lap_number: int
    lap_time_ms: Optional[int]
    valid: bool
    tyre_compound: str
    tyre_laps: int
    pit_in_lap: bool
    pit_out_lap: bool
    ers_harvest_limit_j: Optional[float]  # None in recordings made before this field existed
    # Official elapsed time (ms) at the end of sectors 1 and 2; None when the lap has no trustworthy splits.
    sector_ends_ms: Optional[tuple[int, int]] = field(default=None, kw_only=True)
    # The lap started from rest on the grid. The recorder fills it; see DriverTelemetryRecorder.on_start_lights()
    standing_start: bool = field(default=False, kw_only=True)
    # The car had overtake mode on this lap (2026 regs). None when unknown or not applicable
    overtake_active: Optional[bool] = field(default=None, kw_only=True)

@dataclass(frozen=True)
class CompletedLap:
    metadata: LapMetadata
    # "lap_distance" + "lap_time_ms" + sensor keys, all equal length. The recorder gives float32 arrays
    telemetry: dict[str, Sequence[float]]

    def __post_init__(self) -> None:
        lengths = {key: len(values) for key, values in self.telemetry.items()}
        if len(set(lengths.values())) > 1:
            raise ValueError(f"Mismatched telemetry array lengths for lap {self.metadata.lap_number}: {lengths}")

    def __eq__(self, other: object) -> bool:
        """Same metadata and the same telemetry, value by value. NaN (unavailable) equals NaN."""
        if not isinstance(other, CompletedLap):
            return NotImplemented
        # The generated __eq__ would compare the arrays with ==, which raises for more than one sample
        return (self.metadata == other.metadata
                and self.telemetry.keys() == other.telemetry.keys()
                and all(np.array_equal(np.asarray(values, dtype=np.float64),
                                       np.asarray(other.telemetry[key], dtype=np.float64), equal_nan=True)
                        for key, values in self.telemetry.items()))

@dataclass(frozen=True)
class EnvironmentTelemetryData:
    """Samples of the environment sensors, which belong to no driver or lap, e.g. the weather.
    `telemetry` holds "frame_id" and each sensor's key, all equal length. The recorder gives float32 arrays."""
    sensors: list[Sensor]
    telemetry: dict[str, Sequence[float]]

    def __post_init__(self) -> None:
        keys = [sensor.key for sensor in self.sensors]
        if not keys or len(keys) != len(set(keys)) or FRAME_ID in keys:
            raise ValueError(f"Environment sensors must be one or more unique keys other than {FRAME_ID!r}, "
                             f"got {keys!r}")
        if set(self.telemetry) != {FRAME_ID, *keys}:
            raise ValueError(f"Environment telemetry holds {sorted(self.telemetry)}, expected "
                             f"{sorted({FRAME_ID, *keys})}")
        lengths = {key: len(values) for key, values in self.telemetry.items()}
        if len(set(lengths.values())) > 1:
            raise ValueError(f"Mismatched environment telemetry array lengths: {lengths}")

@dataclass(frozen=True)
class DriverExportData:
    driver_index: int
    completed_laps: list[CompletedLap]
    in_progress_lap: Optional[CompletedLap] = None

    def __post_init__(self) -> None:
        if self.in_progress_lap is not None:
            meta = self.in_progress_lap.metadata
            if meta.lap_time_ms is not None or meta.valid:
                raise ValueError(
                    f"in_progress_lap {meta.lap_number} must have lap_time_ms=None and valid=False"
                )

@dataclass(frozen=True)
class DeleteLapsResult:
    driver_index: int
    deleted_lap_numbers: list[int]
    driver_folder_removed: bool
    laps: SessionLaps  # the session's laps after the delete

@dataclass(frozen=True)
class MarkLapGoodResult:
    driver_index: int
    lap_number: int
    already_good: bool

# -------------------------------------- READ-SIDE TYPES ----------------------------------------------------------------

@dataclass(frozen=True)
class Session(SessionMetadata):
    """A file's session.json. Optional fields the file lacks are None."""
    laps: SessionLaps

@dataclass(frozen=True)
class Driver(DriverRecord):
    """A drivers.json entry. is_telemetry_public is False when the driver's telemetry is restricted;
    the file then holds no laps for them."""
    is_telemetry_public: bool

@dataclass(frozen=True)
class LapRow(LapMetadata):
    """A laps.json entry, without the file it came from. Optional fields the file lacks are None. The
    reader's Lap adds the lap's telemetry.

    Attributes:
        lap_number (int): 1-based.
        lap_time_ms (Optional[int]): None for a lap that wasn't completed.
        valid (bool): False when the lap was invalidated, e.g. for track limits.
        tyre_compound (str): As the sim names it, e.g. "Soft". Not a closed set.
        tyre_laps (int): Laps on this tyre set at the start of the lap.
        pit_in_lap (Optional[bool]): The lap ended in the pit lane. None in version 1 files.
        pit_out_lap (Optional[bool]): The lap started in the pit lane. None in version 1 files.
        ers_harvest_limit_j (Optional[float]): The lap's ERS harvest limit in joules.
        sector_ends_ms (Optional[tuple[int, int]]): Elapsed ms at the end of sectors 1 and 2.
        num_points (int): Samples in the lap's arrays.
        is_good (bool): Marked good: the fastest valid lap by default, or set later.
        start_distance_m (Optional[float]): The first lap_distance sample at or past the line.
        end_distance_m (Optional[float]): The furthest lap_distance sample.
        max_gap_m (Optional[float]): The largest step forward past the furthest distance so far.
        standing_start (Optional[bool]): The lap started from rest on the grid: the start lights came on it.
        overtake_active (Optional[bool]): The car had overtake mode on this lap. None when unknown.
    """
    # None in v1 files: most v1 writers left both False whatever happened
    pit_in_lap: Optional[bool]
    pit_out_lap: Optional[bool]
    num_points: int
    is_good: bool
    # Distance coverage, persisted at write time. None in files written before these
    # existed; consumers fall back to measuring the lap's own lap_distance array.
    start_distance_m: Optional[float] = None
    end_distance_m: Optional[float] = None
    max_gap_m: Optional[float] = None
    # None in files written before it existed
    standing_start: Optional[bool] = field(default=None, kw_only=True)
