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

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class PngtError(Exception):
    """Base exception for all .pngt format errors."""

class NotAZipFileError(PngtError):
    """Raised when the given path is not a valid ZIP archive (magic bytes mismatch)."""
    def __init__(self, path):
        super().__init__(f"Not a valid ZIP file: {path}")

class InvalidHeaderError(PngtError):
    """Raised when header.json is missing, unparsable, or missing required keys."""
    def __init__(self, path, reason):
        super().__init__(f"Invalid header.json in {path}: {reason}")

class InvalidManifestError(PngtError):
    """Raised when manifest.json (the sensor registry) is missing, unparsable, or a
    sensor entry is missing required keys."""
    def __init__(self, path, reason):
        super().__init__(f"Invalid manifest.json in {path}: {reason}")

class UnsupportedFormatError(PngtError):
    """Raised when manifest.json's 'format' field is not 'pngt'."""
    def __init__(self, path, actual_format):
        super().__init__(f"Unsupported format {actual_format!r} in {path} (expected 'pngt')")

class UnsupportedVersionError(PngtError):
    """Raised when header.json's 'version' field is not a version this reader supports."""
    def __init__(self, path, actual_version, supported_versions):
        supported = ", ".join(str(version) for version in supported_versions)
        super().__init__(
            f"Unsupported pngt version {actual_version!r} in {path} (supported: {supported})"
        )

class MalformedSessionError(PngtError):
    """Raised when session.json, drivers.json, or laps.json is corrupt or missing required fields."""
    def __init__(self, path, reason):
        super().__init__(f"Malformed session data in {path}: {reason}")

class SectionNotPresentError(PngtError):
    """Raised when a read or edit needs a section (lap_telemetry, session_data) the file does not hold."""
    def __init__(self, path, section):
        super().__init__(f"{path} has no {section} section")
        self.section = section

class EntryTooLargeError(PngtError):
    """Raised when a ZIP entry declares a decompressed size above the reader's limit."""
    def __init__(self, path, entry, size, limit):
        super().__init__(f"{entry} in {path} declares {size} bytes, above the {limit}-byte limit")

class DriverNotFoundError(PngtError):
    """Raised for a driver_index the file doesn't list. `available` is the driver indices with telemetry
    (from PngtFile.lap()/laps()), or every listed one (from Drivers)."""
    def __init__(self, path, driver_index, available):
        super().__init__(f"No driver_index {driver_index} in {path} (available: {list(available)})")
        self.driver_index = driver_index
        self.available = list(available)

class LapNotFoundError(PngtError):
    """Raised for a lap the file holds no telemetry for. `available` is the driver's lap numbers that it does."""
    def __init__(self, path, driver_index, lap, available):
        super().__init__(f"No telemetry for driver_index {driver_index}, lap {lap} in {path} "
                         f"(available: {list(available)})")
        self.driver_index = driver_index
        self.lap = lap
        self.available = list(available)

class FileClosedError(PngtError):
    """Raised when a read needs the file after it was closed: a Lap's first get_sensor(), or session_data()."""
    def __init__(self, path):
        super().__init__(f"{path} is closed; read it inside the `with pngt.open(...)` block")

class CorruptedTelemetryError(PngtError, ValueError):
    """Raised when a lap's .npz bytes don't decode (e.g. truncated mid-capture)."""
    def __init__(self, path, driver_index, lap_number, reason):
        super().__init__(f"Corrupted telemetry for driver_index {driver_index}, lap {lap_number} in {path}: {reason}")

class CorruptedEnvironmentTelemetryError(PngtError, ValueError):
    """Raised when the manifest lists environment sensors and environment_telemetry.npz is missing or doesn't decode."""
    def __init__(self, path, reason):
        super().__init__(f"Corrupted environment telemetry in {path}: {reason}")
