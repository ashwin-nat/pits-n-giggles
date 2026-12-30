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

from .completeness import (COMPLETE_LAP_TOLERANCE_M, LapCoverage, LapVerdict,
                           judge_lap_coverage, measure_lap_coverage)
from .dto import (
    DEFAULT_ENCODING,
    CompletedLap,
    Contents,
    DeleteLapsResult,
    Driver,
    DriverExportData,
    DriverRecord,
    FRAME_ID,
    LAP_DISTANCE,
    LAP_TIME_MS,
    LapMetadata,
    LapRow,
    MANDATORY_TELEMETRY_ENCODINGS,
    MANDATORY_TELEMETRY_KEYS,
    MarkLapGoodResult,
    Sensor,
    SensorEncoding,
    SensorType,
    Session,
    SessionBest,
    SessionDataEntry,
    SessionLaps,
    SessionMetadata,
    EnvironmentTelemetryData,
    Track,
)
from .exceptions import (
    CorruptedEnvironmentTelemetryError,
    CorruptedTelemetryError,
    DriverNotFoundError,
    EntryTooLargeError,
    FileClosedError,
    InvalidHeaderError,
    InvalidManifestError,
    LapNotFoundError,
    MalformedSessionError,
    NotAZipFileError,
    PngtError,
    SectionNotPresentError,
    UnsupportedFormatError,
    UnsupportedVersionError,
)
from .mutate import delete_laps, mark_lap_good, rename_session
from .reader import (  # pylint: disable=redefined-builtin
    Drivers,
    Lap,
    Manifest,
    ParsedSession,
    PngtFile,
    EnvironmentTelemetry,
    lap_rows,
    open,
    read_contents,
    read_driver_laps,
    read_lap_telemetry,
    read_manifest,
    read_session,
    read_session_data,
)
from .recorder import (BaseEnvironmentSnapshot, BaseTelemetrySnapshot, DriverTelemetryRecorder, RecordedSensor,
                       EnvironmentTelemetryRecorder)
from .writer import write_container, write_session, write_session_data_only

# -------------------------------------- EXPORTS -----------------------------------------------------------------------

__all__ = [
    'COMPLETE_LAP_TOLERANCE_M',
    'DEFAULT_ENCODING',
    'BaseEnvironmentSnapshot',
    'BaseTelemetrySnapshot',
    'CompletedLap',
    'Contents',
    'CorruptedEnvironmentTelemetryError',
    'CorruptedTelemetryError',
    'DeleteLapsResult',
    'Driver',
    'DriverExportData',
    'DriverNotFoundError',
    'DriverRecord',
    'DriverTelemetryRecorder',
    'Drivers',
    'EntryTooLargeError',
    'FRAME_ID',
    'FileClosedError',
    'InvalidHeaderError',
    'InvalidManifestError',
    'LAP_DISTANCE',
    'LAP_TIME_MS',
    'Lap',
    'LapCoverage',
    'LapMetadata',
    'LapNotFoundError',
    'LapRow',
    'LapVerdict',
    'MANDATORY_TELEMETRY_ENCODINGS',
    'MANDATORY_TELEMETRY_KEYS',
    'MalformedSessionError',
    'Manifest',
    'MarkLapGoodResult',
    'NotAZipFileError',
    'ParsedSession',
    'PngtError',
    'PngtFile',
    'RecordedSensor',
    'SectionNotPresentError',
    'Sensor',
    'SensorEncoding',
    'SensorType',
    'Session',
    'SessionBest',
    'SessionDataEntry',
    'SessionLaps',
    'SessionMetadata',
    'EnvironmentTelemetry',
    'EnvironmentTelemetryData',
    'EnvironmentTelemetryRecorder',
    'Track',
    'UnsupportedFormatError',
    'UnsupportedVersionError',
    'delete_laps',
    'judge_lap_coverage',
    'lap_rows',
    'mark_lap_good',
    'measure_lap_coverage',
    'open',
    'read_contents',
    'read_driver_laps',
    'read_lap_telemetry',
    'read_manifest',
    'read_session',
    'read_session_data',
    'rename_session',
    'write_container',
    'write_session',
    'write_session_data_only',
]
