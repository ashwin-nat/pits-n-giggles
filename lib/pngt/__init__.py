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
    DeleteLapsResult,
    DriverExportData,
    DriverRecord,
    LAP_DISTANCE,
    LAP_TIME_MS,
    Lap,
    LapMetadata,
    MANDATORY_TELEMETRY_ENCODINGS,
    MANDATORY_TELEMETRY_KEYS,
    MarkLapGoodResult,
    ParsedDriver,
    ParsedSessionMetadata,
    PngtContents,
    SensorConfig,
    SensorEncoding,
    SensorType,
    SessionBest,
    SessionDataEntry,
    SessionLaps,
    SessionMetadata,
    TrackInfo,
)
from .exceptions import (
    CorruptedTelemetryError,
    DriverNotFoundError,
    EntryTooLargeError,
    InvalidHeaderError,
    InvalidManifestError,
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
    ParsedManifest,
    ParsedSession,
    PngtFile,
    decode_lap,
    open,
    parse_manifest,
    read_contents,
    read_driver_laps,
    read_lap_npz_bytes,
    read_lap_telemetry,
    read_manifest,
    read_session,
    read_session_data,
)
from .recorder import BaseTelemetrySnapshot, DriverTelemetryRecorder, RecordedSensor
from .writer import write_container, write_session, write_session_data_only

# -------------------------------------- EXPORTS -----------------------------------------------------------------------

__all__ = [
    'COMPLETE_LAP_TOLERANCE_M',
    'DEFAULT_ENCODING',
    'BaseTelemetrySnapshot',
    'CompletedLap',
    'CorruptedTelemetryError',
    'DeleteLapsResult',
    'DriverExportData',
    'DriverNotFoundError',
    'DriverRecord',
    'EntryTooLargeError',
    'DriverTelemetryRecorder',
    'Drivers',
    'InvalidHeaderError',
    'InvalidManifestError',
    'LAP_DISTANCE',
    'LAP_TIME_MS',
    'Lap',
    'LapCoverage',
    'LapMetadata',
    'LapVerdict',
    'MANDATORY_TELEMETRY_ENCODINGS',
    'MANDATORY_TELEMETRY_KEYS',
    'MalformedSessionError',
    'MarkLapGoodResult',
    'NotAZipFileError',
    'ParsedDriver',
    'ParsedManifest',
    'ParsedSession',
    'ParsedSessionMetadata',
    'PngtContents',
    'PngtError',
    'PngtFile',
    'RecordedSensor',
    'SectionNotPresentError',
    'SensorConfig',
    'SensorEncoding',
    'SensorType',
    'SessionBest',
    'SessionDataEntry',
    'SessionLaps',
    'SessionMetadata',
    'TrackInfo',
    'UnsupportedFormatError',
    'UnsupportedVersionError',
    'decode_lap',
    'delete_laps',
    'judge_lap_coverage',
    'mark_lap_good',
    'measure_lap_coverage',
    'open',
    'parse_manifest',
    'read_contents',
    'read_driver_laps',
    'read_lap_npz_bytes',
    'read_lap_telemetry',
    'read_manifest',
    'read_session',
    'read_session_data',
    'rename_session',
    'write_container',
    'write_session',
    'write_session_data_only',
]
