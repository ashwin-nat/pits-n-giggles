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

import dataclasses
import json
import math
import zipfile
import zlib
from dataclasses import dataclass, field
from functools import cached_property
from io import BytesIO
from pathlib import Path
from typing import Iterator, Optional, Union

import numpy as np

from .archive import (CONTENT_LAP_TELEMETRY, CONTENT_SESSION_DATA,
                      MANIFEST_MANDATORY_CHANNELS, MANIFEST_ENVIRONMENT_CHANNELS,
                      MANIFEST_ENVIRONMENT_SENSORS, MAX_ENTRY_BYTES, NAN_SUFFIX,
                      READABLE_VERSIONS, SENSOR_MANIFEST_ENTRY,
                      read_contents_from_zip, read_entry, read_json,
                      read_version, validate_pngt_zip)
from .dto import (DEFAULT_ENCODING, FRAME_ID, LAP_DISTANCE, LAP_TIME_MS,
                  ENVIRONMENT_TELEMETRY_ENTRY, Contents, Driver, LapRow,
                  LapTelemetryPaths, Sensor, SensorEncoding, SensorType,
                  Session, SessionBest, SessionLaps, Track)
from .exceptions import (CorruptedEnvironmentTelemetryError,
                         CorruptedTelemetryError, DriverNotFoundError,
                         FileClosedError, InvalidManifestError,
                         LapNotFoundError, MalformedSessionError,
                         SectionNotPresentError, UnsupportedVersionError)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# The dtypes a lap array may be stored in, by format version
_LAP_DTYPES = {1: ("<f4",), 2: ("|i1", "<i2", "<i4"), 3: ("|i1", "<i2", "<i4")}
# The columns every file has, whatever its version. A file's manifest lists any others, such as frame_id from v3
_REQUIRED_COLUMNS = (LAP_DISTANCE, LAP_TIME_MS)
# numpy writes 1.0, or 2.0 for a header past 64 KiB; 3.0 is only for non-ASCII field names
_NPY_HEADER_READERS = {(1, 0): np.lib.format.read_array_header_1_0, (2, 0): np.lib.format.read_array_header_2_0}
_PATHS = LapTelemetryPaths()

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class ParsedSession:
    session: Session
    drivers: list[Driver]
    sensors: list[Sensor]

@dataclass(frozen=True)
class Manifest:
    """A file's manifest.json, parsed. `sensors` and `environment_sensors` are keyed by sensor key, in manifest
    order."""
    version: int
    sensors: dict[str, Sensor]
    mandatory_encodings: dict[str, SensorEncoding]
    environment_sensors: dict[str, Sensor] = field(default_factory=dict)
    # The encoding of every array environment_telemetry.npz may hold: its channels' and its sensors'
    environment_encodings: dict[str, SensorEncoding] = field(default_factory=dict)

    @cached_property
    def encodings(self) -> dict[str, SensorEncoding]:
        """The encoding of every array a lap of this file may hold, by key."""
        return {**self.mandatory_encodings, **{key: sensor.encoding for key, sensor in self.sensors.items()}}


class Drivers:
    """A file's drivers.json. Iterates in file order, `drivers[i]` is the driver with driver_index i
    (DriverNotFoundError if none), and `player` is the recording player, None when the file doesn't say."""

    def __init__(self, drivers: list[Driver], player_index: Optional[int], path: Path) -> None:
        self._by_index = {driver.driver_index: driver for driver in drivers}
        self._player_index = player_index
        self._path = path

    def __getitem__(self, driver_index: int) -> Driver:
        try:
            return self._by_index[driver_index]
        except KeyError as exc:
            raise DriverNotFoundError(self._path, driver_index, self._by_index) from exc

    def __iter__(self) -> Iterator[Driver]:
        return iter(self._by_index.values())

    def __len__(self) -> int:
        return len(self._by_index)

    def __contains__(self, driver_index: object) -> bool:
        return driver_index in self._by_index

    @property
    def player(self) -> Optional[Driver]:
        return self._by_index.get(self._player_index)


@dataclass(frozen=True)
class _LapTelemetrySection:
    session: Session
    drivers: Drivers
    manifest: Manifest
    laps: dict[int, list[LapRow]]  # by driver_index, only the laps with telemetry


class Lap(LapRow):
    """One lap with telemetry, from PngtFile.lap() or laps(): its laps.json fields as attributes, and
    get_sensor() for its arrays. Every lap holds every key of PngtFile.sensors, plus lap_distance,
    lap_time_ms and, in files from version 3 on, frame_id. Each lap() or laps() call returns new Laps, so
    decoded arrays live as long as the Lap does. Laps compare by identity."""

    __eq__ = object.__eq__
    __hash__ = object.__hash__

    def __init__(self, row: LapRow, file: "PngtFile", driver_index: int) -> None:
        super().__init__(**{f.name: getattr(row, f.name) for f in dataclasses.fields(LapRow)})
        # object.__setattr__ because LapRow is a frozen dataclass. Not dataclass fields, so asdict()
        # and fields() stay the laps.json row.
        object.__setattr__(self, "_file", file)
        object.__setattr__(self, "_driver_index", driver_index)

    @cached_property
    def _arrays(self) -> dict[str, np.ndarray]:
        return {}

    @cached_property
    def _npz(self) -> zipfile.ZipFile:
        raw = self._file._read_entry(_PATHS.lap_entry(self._driver_index, self.lap_number))
        return _open_npz(raw, self._file.manifest.encodings)

    def get_sensor(self, key: str) -> Optional[np.ndarray]:
        """One sensor's samples for this lap.

        The first call reads the lap from the file. Each key is decoded once, and later calls return the
        same array.

        Args:
            key: A key of `PngtFile.sensors`, or `lap_distance`, `lap_time_ms` or `frame_id`.

        Returns:
            A read-only float32 array of `num_points` samples, NaN where a sample has no value, or None
                for a key the file doesn't hold, such as `frame_id` in a file before version 3.

        Raises:
            FileClosedError: If the lap hasn't been read yet and the file is closed.
            CorruptedTelemetryError: If the lap doesn't decode.
            EntryTooLargeError: If the lap's entry declares more than 256 MiB decompressed.
        """
        if key in self._arrays:
            return self._arrays[key]
        manifest = self._file.manifest
        encoding = manifest.encodings.get(key)
        if encoding is None:
            return None
        try:
            array = _decode_key(self._npz, key, encoding, manifest.version)
        except (ValueError, zipfile.BadZipFile, zlib.error) as exc:
            raise CorruptedTelemetryError(self._file.path, self._driver_index, self.lap_number, str(exc)) from exc
        array.flags.writeable = False
        self._arrays[key] = array
        return array


class EnvironmentTelemetry:
    """The samples of the environment sensors, from PngtFile.environment_telemetry: get_sensor() for each key of
    PngtFile.environment_sensors, plus frame_id. A file without environment sensors returns None for every key."""

    def __init__(self, file: "PngtFile") -> None:
        self._file = file

    @cached_property
    def _arrays(self) -> dict[str, np.ndarray]:
        file = self._file
        manifest = file.manifest
        if not manifest.environment_sensors:
            return {}
        try:
            raw = file._read_entry(ENVIRONMENT_TELEMETRY_ENTRY)
            npz = _open_npz(raw, manifest.environment_encodings)
            arrays = {key: _decode_key(npz, key, encoding, manifest.version)
                      for key, encoding in manifest.environment_encodings.items()}
        except KeyError as exc:
            raise CorruptedEnvironmentTelemetryError(file.path, f"{ENVIRONMENT_TELEMETRY_ENTRY} is missing") from exc
        except (ValueError, zipfile.BadZipFile, zlib.error) as exc:
            raise CorruptedEnvironmentTelemetryError(file.path, str(exc)) from exc
        if len({array.size for array in arrays.values()}) > 1:
            raise CorruptedEnvironmentTelemetryError(file.path, "its arrays differ in length")
        for array in arrays.values():
            array.flags.writeable = False
        return arrays

    def get_sensor(self, key: str) -> Optional[np.ndarray]:
        """One environment sensor's samples. A sample holds until the next one, so the value at a lap sample is
        that of the last environment sample at or before its frame_id.

        The first call reads and decodes every environment sensor, and later calls return the same arrays.

        Args:
            key: A key of `PngtFile.environment_sensors`, or `frame_id`.

        Returns:
            A read-only float32 array, the same length for every key, NaN where a sample has no value, or
                None for a key the file doesn't hold: every key in a file without environment sensors.

        Raises:
            FileClosedError: If the samples haven't been read yet and the file is closed.
            CorruptedEnvironmentTelemetryError: If environment_telemetry.npz is missing or doesn't decode.
            EntryTooLargeError: If environment_telemetry.npz declares more than 256 MiB decompressed.
        """
        return self._arrays.get(key)


class PngtFile:
    """An open .pngt file, from open(). The header, metadata and every driver's laps are read and checked
    once, on open; a lap's telemetry is read on its first get_sensor(). Close it, or use it as a context
    manager.

    A file without lap telemetry opens too: `session`, `drivers`, `sensors`, `environment_sensors`,
    `environment_telemetry`, `manifest`, lap(), laps() and the is_*_available() checks then raise
    SectionNotPresentError."""

    def __init__(self, path: Union[Path, str]) -> None:
        self.path = Path(path)
        self._zf = validate_pngt_zip(self.path)
        self._closed = False
        try:
            self.version: int = read_version(self._zf)
            self.contents: Contents = read_contents_from_zip(self._zf, self.path)
            self._lap_telemetry = _read_lap_telemetry_section(self._zf, self.path, self.version) \
                if self.contents.lap_telemetry else None
        except Exception:
            self._zf.close()
            raise
        self._rows = {} if self._lap_telemetry is None else {
            driver_index: {row.lap_number: row for row in rows}
            for driver_index, rows in self._lap_telemetry.laps.items() if rows
        }

    def __enter__(self) -> "PngtFile":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        """Closes the file. Calling it again does nothing.

        Laps already read keep their data, but a read that needs the file raises `FileClosedError`.
        """
        self._closed = True
        self._zf.close()

    @property
    def session(self) -> Session:
        return self._section().session

    @property
    def drivers(self) -> Drivers:
        return self._section().drivers

    @property
    def sensors(self) -> dict[str, Sensor]:
        """The file's sensors by key, in manifest order. Every lap holds all of them, plus lap_distance,
        lap_time_ms and, in files from version 3 on, frame_id."""
        return self._section().manifest.sensors

    @property
    def environment_sensors(self) -> dict[str, Sensor]:
        """The environment sensors by key, in manifest order: ones that belong to no driver or lap, such as
        the weather. Empty when the file has none. `environment_telemetry` holds their samples."""
        return self._section().manifest.environment_sensors

    @property
    def manifest(self) -> Manifest:
        """The parsed manifest: the format version and the sensors."""
        return self._section().manifest

    def is_driver_available(self, driver: Union[int, Driver]) -> bool:
        """Whether the file holds telemetry for the driver.

        Args:
            driver: The driver, as a `driver_index` or a `Driver` from `PngtFile.drivers`.

        Returns:
            False for a driver the file doesn't list, or whose telemetry is restricted and not stored.

        Raises:
            SectionNotPresentError: If the file holds no lap telemetry.
        """
        self._section()
        return _driver_index(driver) in self._rows

    def is_lap_available(self, driver: Union[int, Driver], lap: int) -> bool:
        """Whether `PngtFile.lap()` would return this lap.

        Args:
            driver: The driver, as a `driver_index` or a `Driver` from `PngtFile.drivers`.
            lap: The lap's `lap_number`, from 1.

        Returns:
            True if the file holds telemetry for the lap.

        Raises:
            SectionNotPresentError: If the file holds no lap telemetry.
        """
        self._section()
        return lap in self._rows.get(_driver_index(driver), {})

    def lap(self, driver: Union[int, Driver], lap: int) -> Lap:
        """One lap, by driver_index or driver and lap_number, as a new `Lap`.

        `PngtFile.is_lap_available()` checks first.

        Args:
            driver: The driver, as a `driver_index` or a `Driver` from `PngtFile.drivers`.
            lap: The lap's `lap_number`, from 1.

        Returns:
            The lap, as a new `Lap` on every call, so its decoded arrays live as long as you keep it.

        Raises:
            SectionNotPresentError: If the file holds no lap telemetry.
            DriverNotFoundError: If the file doesn't list the driver.
            LapNotFoundError: If the file holds no telemetry for the lap. Its `available` lists the laps
                it does.
        """
        driver_index = self._listed(driver)
        rows = self._rows.get(driver_index, {})
        if lap not in rows:
            raise LapNotFoundError(self.path, driver_index, lap, rows)
        return Lap(rows[lap], self, driver_index)

    def laps(self, driver: Union[int, Driver]) -> list[Lap]:
        """A driver's laps with telemetry, in laps.json order.

        Args:
            driver: The driver, as a `driver_index` or a `Driver` from `PngtFile.drivers`.

        Returns:
            A new `Lap` per lap on every call. Empty for a driver with no telemetry (restricted).

        Raises:
            SectionNotPresentError: If the file holds no lap telemetry.
            DriverNotFoundError: If the file doesn't list the driver.
        """
        driver_index = self._listed(driver)
        return [Lap(row, self, driver_index) for row in self._rows.get(driver_index, {}).values()]

    @cached_property
    def environment_telemetry(self) -> EnvironmentTelemetry:
        """The samples of the environment sensors, read on the first `get_sensor()`. There even when the file
        has no environment sensors, giving None for every key then.

        Raises:
            SectionNotPresentError: If the file holds no lap telemetry.
        """
        self._section()
        return EnvironmentTelemetry(self)

    def session_data(self) -> Optional[dict]:
        """The session_data section as stored, parsed.

        Its contents are the caller's to check.

        Returns:
            The section's JSON object, or None when the file has none.

        Raises:
            FileClosedError: If the file has the section and is closed.
            MalformedSessionError: If the section is missing, or isn't a JSON object.
            EntryTooLargeError: If the section's entry declares more than 256 MiB decompressed.
        """
        entry = self.contents.session_data
        if entry is None:
            return None
        if self._closed:
            raise FileClosedError(self.path)
        return _read_session_data_entry(self._zf, entry, self.path)

    def _section(self) -> _LapTelemetrySection:
        if self._lap_telemetry is None:
            raise SectionNotPresentError(self.path, CONTENT_LAP_TELEMETRY)
        return self._lap_telemetry

    def _read_entry(self, entry: str) -> bytes:
        if self._closed:
            raise FileClosedError(self.path)
        return read_entry(self._zf, entry, self.path)

    def _listed(self, driver: Union[int, Driver]) -> int:
        driver_index = _driver_index(driver)
        if driver_index not in self._section().drivers:
            raise DriverNotFoundError(self.path, driver_index, self._rows)
        return driver_index

# -------------------------------------- FUNCTIONS ----------------------------------------------------------------------

def open(path: Union[Path, str]) -> PngtFile:  # pylint: disable=redefined-builtin
    """Opens a .pngt file for reading, checking its header and metadata.

    Close the `PngtFile`, or use it as a context manager.

    Args:
        path: The file's path.

    Returns:
        The open `PngtFile`.

    Raises:
        OSError: If the path can't be opened, such as `FileNotFoundError`.
        NotAZipFileError: If the file isn't a ZIP archive.
        InvalidHeaderError: If header.json is missing or invalid.
        UnsupportedFormatError: If header.json names a format other than pngt.
        UnsupportedVersionError: If this reader doesn't read the file's version.
        InvalidManifestError: If manifest.json is missing or invalid.
        MalformedSessionError: If the session, driver or lap metadata is missing or invalid.
        EntryTooLargeError: If a metadata entry declares more than 256 MiB decompressed.
    """
    return PngtFile(path)


def read_contents(path: Union[Path, str]) -> Contents:
    """Which sections the file holds, from header.json alone. Raises NotAZipFileError/
    InvalidHeaderError/UnsupportedFormatError/UnsupportedVersionError."""
    zf = validate_pngt_zip(path)
    try:
        return read_contents_from_zip(zf, path)
    finally:
        zf.close()


def read_session_data(path: Union[Path, str]) -> dict:
    """The session_data section, parsed. The library enforces no schema beyond it being a JSON
    object. Raises SectionNotPresentError if the file has none, MalformedSessionError if the header
    names an entry the archive lacks or the entry is not a JSON object.

    NOTE: This function will just ensure that the JSON parses into a dict.
    It does not validate the contents of the dict against any schema.
    The caller is responsible for validating the contents if needed.
    """
    zf = validate_pngt_zip(path)
    try:
        entry = read_contents_from_zip(zf, path).session_data
        if entry is None:
            raise SectionNotPresentError(path, CONTENT_SESSION_DATA)
        return _read_session_data_entry(zf, entry, path)
    finally:
        zf.close()


def read_session(path: Union[Path, str]) -> ParsedSession:
    """The file's session, drivers and sensors. Raises what open() raises, and SectionNotPresentError."""
    with open(path) as f:
        return ParsedSession(session=f.session, drivers=list(f.drivers), sensors=list(f.sensors.values()))


def read_manifest(path: Union[Path, str]) -> Manifest:
    """The file's manifest.json. Raises what read_session() raises."""
    with open(path) as f:
        return f.manifest


def read_driver_laps(path: Union[Path, str], driver_index: int) -> list[LapRow]:
    """One driver's laps with telemetry, as PngtFile.laps() lists them, without their telemetry. [] for a
    driver the file doesn't list."""
    with open(path) as f:
        return list(f._section().laps.get(driver_index, []))


def lap_rows(file: PngtFile, driver_index: int) -> list[LapRow]:
    """One driver's laps with telemetry from an open file, without their telemetry. Unlike PngtFile.laps(), the
    rows hold no reference to the file. [] for a restricted driver. Raises what PngtFile.laps() raises."""
    return list(file._rows.get(file._listed(driver_index), {}).values())


def read_lap_telemetry(path: Union[Path, str], driver_index: int, lap_number: int) -> dict[str, np.ndarray]:
    """Every array of one lap by key: lap_distance, lap_time_ms, frame_id if the file has it, and each
    sensor. Raises what PngtFile.lap() and Lap.get_sensor() raise."""
    with open(path) as f:
        lap = f.lap(driver_index, lap_number)
        return {key: lap.get_sensor(key) for key in f.manifest.encodings}


def decode_array(stored: np.ndarray, scale: float, order: int) -> np.ndarray:
    """Inverse of writer.encode_array(), apart from the NaNs it filled: `order` cumulative sums (in int64
    for integers), times scale in float64, as float32. On float32 at scale 1, order 0 it is the identity."""
    decoded = stored.astype(np.int64 if stored.dtype.kind == "i" else np.float64)
    for _ in range(order):
        decoded = np.cumsum(decoded)
    return (decoded * np.float64(scale)).astype(np.float32)


def _open_npz(raw: bytes, encodings: dict[str, SensorEncoding]) -> zipfile.ZipFile:
    """A lap's .npz, or the environment telemetry's, its arrays checked against the manifest's encodings for it.
    Raises ValueError."""
    try:
        npz = zipfile.ZipFile(BytesIO(raw))  # pylint: disable=consider-using-with  # the Lap keeps it
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise ValueError(f"not a readable .npz: {exc}") from exc
    for key in _array_keys(npz):
        if key not in encodings:
            raise ValueError(f"{key!r} has no manifest entry")
    return npz


def _array_keys(npz: zipfile.ZipFile) -> list[str]:
    """The keys of the lap arrays in the .npz, leaving out their `.nan` index arrays."""
    names = set(npz.namelist())
    return [name.removesuffix(".npy") for name in npz.namelist() if name.endswith(".npy") and not (
        name.endswith(f"{NAN_SUFFIX}.npy") and f"{name.removesuffix(f'{NAN_SUFFIX}.npy')}.npy" in names)]


def _decode_key(npz: zipfile.ZipFile, key: str, encoding: SensorEncoding, version: int) -> np.ndarray:
    """One array of a .npz, decoded to float32 with NaN restored. Raises ValueError."""
    name = f"{key}.npy"
    if name not in npz.NameToInfo:
        raise ValueError(f"no {key!r} array")
    try:
        stored = _read_npy(npz, name)
        allowed = _LAP_DTYPES[version]
        if stored.dtype.str not in allowed or stored.ndim != 1:
            raise ValueError(f"{key!r} is stored as {stored.dtype.str} {stored.shape}; version "
                             f"{version} allows 1-D {', '.join(allowed)}")
        decoded = decode_array(stored, encoding.scale, encoding.order)
        nan_name = f"{key}{NAN_SUFFIX}.npy"
        if nan_name in npz.NameToInfo:
            indices = _read_npy(npz, nan_name)
            if indices.dtype.str != "<u4" or (indices.size and indices.max() >= decoded.size):
                raise ValueError(f"{nan_name} is not uint32 indices into {key!r}")
            decoded[indices] = np.nan
    except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as exc:
        raise ValueError(f"not a readable .npz: {exc}") from exc
    return decoded


def _read_npy(npz: zipfile.ZipFile, name: str) -> np.ndarray:
    info = npz.getinfo(name)
    if info.file_size > MAX_ENTRY_BYTES:
        raise ValueError(f"{name} declares {info.file_size} bytes, above the {MAX_ENTRY_BYTES}-byte limit")
    data = npz.read(info)
    # read_array() would allocate the header's shape before reading, so check it against the bytes first
    header = BytesIO(data)
    version = np.lib.format.read_magic(header)
    read_header = _NPY_HEADER_READERS.get(version)
    if read_header is None:
        raise ValueError(f"{name} is .npy version {version}; readable versions are 1.0 and 2.0")
    shape, fortran_order, dtype = read_header(header)
    count = math.prod(shape)
    if dtype.hasobject or len(data) - header.tell() < count * dtype.itemsize:
        raise ValueError(f"{name} holds {len(data) - header.tell()} bytes of data, its header says {shape} {dtype.str}")
    return np.frombuffer(data, dtype=dtype, count=count, offset=header.tell()).reshape(
        shape, order="F" if fortran_order else "C")


def _read_lap_telemetry_section(zf: zipfile.ZipFile, path: Path, version: int) -> _LapTelemetrySection:
    session = _dict_to_session(read_json(zf, _PATHS.session, path), path)
    drivers = Drivers([_dict_to_driver(d, path) for d in read_json(zf, _PATHS.drivers, path).get("drivers", [])],
                      session.player_index, path)
    manifest = _read_manifest(zf, path, version)
    names = set(zf.namelist())
    laps = {}
    for driver in drivers:
        entry = _PATHS.laps_entry(driver.driver_index)
        if entry in names:  # a restricted driver has no folder
            rows = [_dict_to_lap_row(lap, path, version >= 2) for lap in read_json(zf, entry, path).get("laps", [])]
            laps[driver.driver_index] = [
                row for row in rows if _PATHS.lap_entry(driver.driver_index, row.lap_number) in names]
    return _LapTelemetrySection(session=session, drivers=drivers, manifest=manifest, laps=laps)


def _driver_index(driver: Union[int, Driver]) -> int:
    return driver.driver_index if isinstance(driver, Driver) else driver


def _read_session_data_entry(zf: zipfile.ZipFile, entry: str, path) -> dict:
    try:
        raw = read_entry(zf, entry, path)
    except KeyError as exc:
        raise MalformedSessionError(path, f"{entry} is missing") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MalformedSessionError(path, f"{entry} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise MalformedSessionError(path, f"{entry} is not a JSON object")
    return data


def _read_manifest(zf: zipfile.ZipFile, path, version: int) -> Manifest:
    try:
        raw_bytes = read_entry(zf, SENSOR_MANIFEST_ENTRY, path)
    except KeyError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is missing") from exc
    try:
        raw = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is not valid JSON: {exc}") from exc
    return _parse_manifest(raw, version, path)


def _parse_manifest(raw, version: int, path) -> Manifest:
    """manifest.json, with each array's encoding: from the manifest from v2 on, DEFAULT_ENCODING
    in v1."""
    if isinstance(version, bool) or version not in READABLE_VERSIONS:
        raise UnsupportedVersionError(path, version, READABLE_VERSIONS)
    if not isinstance(raw, dict) or not isinstance(raw.get("sensors", {}), dict):
        raise InvalidManifestError(path, "not a JSON object with a 'sensors' object")
    encoded = version >= 2
    if encoded and not isinstance(raw.get(MANIFEST_MANDATORY_CHANNELS), dict):
        raise InvalidManifestError(path, f"'{MANIFEST_MANDATORY_CHANNELS}' is missing")
    try:
        if encoded:
            channels = raw[MANIFEST_MANDATORY_CHANNELS]
            mandatory = {key: _parse_encoding(channels[key]["encoding"]) for key in (*_REQUIRED_COLUMNS, *channels)}
        else:
            mandatory = dict.fromkeys(_REQUIRED_COLUMNS, DEFAULT_ENCODING)
        sensors = {key: _parse_sensor(key, meta, encoded) for key, meta in raw.get("sensors", {}).items()}
        environment_sensors, environment_encodings = _parse_environment_sections(raw, path)
    except KeyError as exc:
        raise InvalidManifestError(path, f"entry missing required field {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise InvalidManifestError(path, f"invalid entry: {exc}") from exc
    return Manifest(version=version, sensors=sensors, mandatory_encodings=mandatory,
                    environment_sensors=environment_sensors, environment_encodings=environment_encodings)


def _parse_sensor(key: str, meta: dict, encoded: bool) -> Sensor:
    return Sensor(
        key=key,
        label=meta["label"],
        unit=meta["unit"],
        type=SensorType(meta["type"]),
        encoding=_parse_encoding(meta["encoding"]) if encoded else DEFAULT_ENCODING,
        range=tuple(meta["range"]) if "range" in meta else None,
        should_display=meta.get("should_display", True),
    )


def _parse_environment_sections(raw: dict, path) -> tuple[dict[str, Sensor], dict[str, SensorEncoding]]:
    """manifest.json's environment sensors, and the encoding of every environment telemetry array. Both empty when the
    file has no environment sensors."""
    sensors_raw = raw.get(MANIFEST_ENVIRONMENT_SENSORS)
    if sensors_raw is None:
        return {}, {}
    channels = raw.get(MANIFEST_ENVIRONMENT_CHANNELS)
    if not isinstance(sensors_raw, dict) or not isinstance(channels, dict) or FRAME_ID not in channels:
        raise InvalidManifestError(path, f"'{MANIFEST_ENVIRONMENT_SENSORS}' needs an object, and "
                                         f"'{MANIFEST_ENVIRONMENT_CHANNELS}' with '{FRAME_ID}'")
    sensors = {key: _parse_sensor(key, meta, encoded=True) for key, meta in sensors_raw.items()}
    encodings = {key: _parse_encoding(channel["encoding"]) for key, channel in channels.items()}
    return sensors, {**encodings, **{key: sensor.encoding for key, sensor in sensors.items()}}


def _parse_encoding(raw: dict) -> SensorEncoding:
    return SensorEncoding(scale=raw["scale"], order=raw["order"])


def _dict_to_session(raw: dict, path) -> Session:
    try:
        track_raw = raw["track"]
        laps_raw = raw["laps"]
        session_best_raw = laps_raw.get("session_best")
        return Session(
            session_uid=raw["session_uid"],
            session_name=raw["session_name"],
            session_type=raw["session_type"],
            app_version=raw["app_version"],
            game_year=raw["game_year"],
            formula=raw["formula"],
            game_version=raw["game_version"],
            timestamp=raw["timestamp"],
            track=Track(id=track_raw["id"], name=track_raw["name"]),
            track_length_m=raw.get("track_length_m"),
            player_index=raw.get("player_index"),
            sector_starts_m=None if raw.get("sector_starts_m") is None else tuple(raw["sector_starts_m"]),
            ers_max_capacity_j=raw.get("ers_max_capacity_j"),
            laps=SessionLaps(
                count=laps_raw["count"],
                session_best=None if session_best_raw is None else SessionBest(
                    driver_index=session_best_raw["driver_index"],
                    lap_number=session_best_raw["lap_number"],
                    lap_time_ms=session_best_raw["lap_time_ms"],
                ),
            ),
        )
    except KeyError as exc:
        raise MalformedSessionError(path, f"session.json missing required field {exc}") from exc


def _dict_to_driver(raw: dict, path) -> Driver:
    try:
        return Driver(
            driver_index=raw["driver_index"],
            name=raw["name"],
            team=raw["team"],
            car_number=raw["car_number"],
            nationality=raw.get("nationality"),
            platform=raw.get("platform"),
            is_telemetry_public=raw["is_telemetry_public"],
        )
    except KeyError as exc:
        raise MalformedSessionError(path, f"drivers.json entry missing required field {exc}") from exc


def _dict_to_lap_row(raw: dict, path, pit_flags_known: bool) -> LapRow:
    try:
        return LapRow(
            lap_number=raw["lap_number"],
            lap_time_ms=raw.get("lap_time_ms"),
            valid=bool(raw["valid"]),  # 0/1 in most v1 files
            tyre_compound=raw["tyre_compound"],
            tyre_laps=raw["tyre_laps"],
            pit_in_lap=raw["pit_in_lap"] if pit_flags_known else None,
            pit_out_lap=raw["pit_out_lap"] if pit_flags_known else None,
            ers_harvest_limit_j=raw.get("ers_harvest_limit_j"),
            overtake_active=raw.get("overtake_active"),
            sector_ends_ms=None if raw.get("sector_ends_ms") is None else tuple(raw["sector_ends_ms"]),
            num_points=raw["num_points"],
            is_good=raw["is_good"],
            start_distance_m=raw.get("start_distance_m"),
            end_distance_m=raw.get("end_distance_m"),
            max_gap_m=raw.get("max_gap_m"),
            standing_start=raw.get("standing_start"),
        )
    except KeyError as exc:
        raise MalformedSessionError(path, f"laps.json entry missing required field {exc}") from exc
