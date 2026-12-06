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

"""Reads .pngt lap telemetry files recorded by Pits n' Giggles, versions 1 and 2.

    import pngt

    with pngt.open("race.pngt") as f:
        f.session, f.drivers, f.sensors, f.laps(5)
        arrays = f.read_lap(5, 12, sensors=["throttle"])   # dict of float32 arrays
"""

# The published package's __init__.py: the wheel ships it as pngt/__init__.py. The app imports lib.pngt.

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from .dto import (LAP_DISTANCE, LAP_TIME_MS, Lap, ParsedDriver,
                  ParsedSessionMetadata, PngtContents, SensorConfig,
                  SensorType, SessionBest, SessionLaps, TrackInfo)
from .exceptions import (CorruptedTelemetryError, DriverNotFoundError,
                         EntryTooLargeError, InvalidHeaderError,
                         InvalidManifestError, MalformedSessionError,
                         NotAZipFileError, PngtError, SectionNotPresentError,
                         UnsupportedFormatError, UnsupportedVersionError)
from .reader import (  # pylint: disable=redefined-builtin
    Drivers, ParsedManifest, PngtFile, decode_lap, open, parse_manifest)

# -------------------------------------- EXPORTS -----------------------------------------------------------------------

__all__ = [
    'CorruptedTelemetryError',
    'DriverNotFoundError',
    'Drivers',
    'EntryTooLargeError',
    'InvalidHeaderError',
    'InvalidManifestError',
    'LAP_DISTANCE',
    'LAP_TIME_MS',
    'Lap',
    'MalformedSessionError',
    'NotAZipFileError',
    'ParsedDriver',
    'ParsedManifest',
    'ParsedSessionMetadata',
    'PngtContents',
    'PngtError',
    'PngtFile',
    'SectionNotPresentError',
    'SensorConfig',
    'SensorType',
    'SessionBest',
    'SessionLaps',
    'TrackInfo',
    'UnsupportedFormatError',
    'UnsupportedVersionError',
    'decode_lap',
    'open',
    'parse_manifest',
]
