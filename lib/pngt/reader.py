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

import json
import math
import zipfile
import zlib
from dataclasses import dataclass
from functools import cached_property
from io import BytesIO
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

import numpy as np

from .archive import (CONTENT_LAP_TELEMETRY, CONTENT_SESSION_DATA,
                      MANIFEST_MANDATORY_CHANNELS, MAX_ENTRY_BYTES, NAN_SUFFIX,
                      READABLE_VERSIONS, SENSOR_MANIFEST_ENTRY,
                      read_contents_from_zip, read_entry, read_json,
                      read_version, validate_pngt_zip)
from .dto import (DEFAULT_ENCODING, MANDATORY_TELEMETRY_KEYS, Lap,
                  LapTelemetryPaths, ParsedDriver, ParsedSessionMetadata,
                  PngtContents, SensorConfig, SensorEncoding, SensorType,
                  SessionBest, SessionLaps, TrackInfo)
from .exceptions import (CorruptedTelemetryError, DriverNotFoundError,
                         InvalidManifestError, MalformedSessionError,
                         SectionNotPresentError, UnsupportedVersionError)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# The dtypes a lap array may be stored in, by format version
_LAP_DTYPES = {1: ("<f4",), 2: ("|i1", "<i2", "<i4")}
# numpy writes 1.0, or 2.0 for a header past 64 KiB; 3.0 is only for non-ASCII field names
_NPY_HEADER_READERS = {(1, 0): np.lib.format.read_array_header_1_0, (2, 0): np.lib.format.read_array_header_2_0}
_PATHS = LapTelemetryPaths()
_LAP_BYTES = "lap bytes"  # names bytes given to decode_lap() in its errors, as the TS reader does

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class ParsedSession:
    session: ParsedSessionMetadata
    drivers: list[ParsedDriver]
    sensors: list[SensorConfig]

@dataclass(frozen=True)
class ParsedManifest:
    """A file's manifest.json, parsed: what decode_lap() needs to decode that file's laps. `sensors` is
    keyed by sensor key, in manifest order."""
    version: int
    sensors: dict[str, SensorConfig]
    mandatory_encodings: dict[str, SensorEncoding]

    @cached_property
    def encodings(self) -> dict[str, SensorEncoding]:
        """The encoding of every array a lap of this file may hold, by key."""
        return {**self.mandatory_encodings, **{key: sensor.encoding for key, sensor in self.sensors.items()}}


class Drivers:
    """A file's drivers.json. Iterates in file order, `drivers[i]` is the driver with driver_index i
    (DriverNotFoundError if none), and `player` is the recording player, None when the file doesn't say."""

    def __init__(self, drivers: list[ParsedDriver], player_index: Optional[int], path: Path) -> None:
        self._by_index = {driver.driver_index: driver for driver in drivers}
        self._player_index = player_index
        self._path = path

    def __getitem__(self, driver_index: int) -> ParsedDriver:
        try:
            return self._by_index[driver_index]
        except KeyError as exc:
            raise DriverNotFoundError(self._path, driver_index) from exc

    def __iter__(self) -> Iterator[ParsedDriver]:
        return iter(self._by_index.values())

    def __len__(self) -> int:
        return len(self._by_index)

    def __contains__(self, driver_index: object) -> bool:
        return driver_index in self._by_index

    @property
    def player(self) -> Optional[ParsedDriver]:
        return self._by_index.get(self._player_index)


@dataclass(frozen=True)
class _LapTelemetrySection:
    session: ParsedSessionMetadata
    drivers: Drivers
    manifest: ParsedManifest
    laps: dict[int, list[Lap]]


class PngtFile:
    """An open .pngt file, from open(). The header, metadata and every driver's laps are read and checked
    once, on open; lap telemetry is decoded on each read_lap(). Close it, or use it as a context manager.

    A file without lap telemetry opens too: `session`, `drivers`, `sensors`, `manifest`, laps() and
    read_lap() then raise SectionNotPresentError."""

    def __init__(self, path: Union[Path, str]) -> None:
        self.path = Path(path)
        self._zf = validate_pngt_zip(self.path)
        try:
            self.version: int = read_version(self._zf)
            self.contents: PngtContents = read_contents_from_zip(self._zf, self.path)
            self._lap_telemetry = _read_lap_telemetry_section(self._zf, self.path, self.version) \
                if self.contents.lap_telemetry else None
        except Exception:
            self._zf.close()
            raise

    def __enter__(self) -> "PngtFile":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._zf.close()

    @property
    def session(self) -> ParsedSessionMetadata:
        return self._section().session

    @property
    def drivers(self) -> Drivers:
        return self._section().drivers

    @property
    def sensors(self) -> dict[str, SensorConfig]:
        """The file's sensors by key, in manifest order. A lap holds some or all of them."""
        return self._section().manifest.sensors

    @property
    def manifest(self) -> ParsedManifest:
        """The parsed manifest, for decode_lap() on this file's lap bytes."""
        return self._section().manifest

    def laps(self, driver: Union[int, ParsedDriver]) -> list[Lap]:
        """A driver's laps.json, by driver_index or driver. [] for a driver with no telemetry
        (restricted). Raises DriverNotFoundError for a driver the file doesn't list."""
        section = self._section()
        driver_index = _driver_index(driver)
        if driver_index not in section.drivers:
            raise DriverNotFoundError(self.path, driver_index)
        return list(section.laps.get(driver_index, []))

    def read_lap(self, driver: Union[int, ParsedDriver], lap: Union[int, Lap],
                 sensors: Optional[Iterable[str]] = None) -> dict[str, np.ndarray]:
        """One lap's arrays, decoded to float32, as decode_lap() returns them. `sensors` limits which
        sensors are decoded. Raises DriverNotFoundError when the lap has no telemetry, and
        CorruptedTelemetryError when its bytes don't decode."""
        section = self._section()
        driver_index = _driver_index(driver)
        lap_number = lap.lap_number if isinstance(lap, Lap) else lap
        try:
            raw = read_entry(self._zf, _PATHS.lap_entry(driver_index, lap_number), self.path)
        except KeyError as exc:
            raise DriverNotFoundError(self.path, driver_index) from exc
        try:
            return _decode_lap_bytes(raw, section.manifest, sensors)
        except ValueError as exc:
            raise CorruptedTelemetryError(self.path, driver_index, lap_number, str(exc)) from exc

    def session_data(self) -> Optional[dict]:
        """The session_data section as stored, parsed, or None when the file has none. Its contents
        are the caller's to check. Raises MalformedSessionError if it is missing or not a JSON object."""
        entry = self.contents.session_data
        return None if entry is None else _read_session_data_entry(self._zf, entry, self.path)

    def _section(self) -> _LapTelemetrySection:
        if self._lap_telemetry is None:
            raise SectionNotPresentError(self.path, CONTENT_LAP_TELEMETRY)
        return self._lap_telemetry

# -------------------------------------- FUNCTIONS ----------------------------------------------------------------------

def open(path: Union[Path, str]) -> PngtFile:  # pylint: disable=redefined-builtin
    """Opens a .pngt file for reading, checking its header and metadata. Raises NotAZipFileError/
    InvalidHeaderError/UnsupportedFormatError/UnsupportedVersionError/InvalidManifestError/
    MalformedSessionError. Any read raises EntryTooLargeError for an entry that declares more than
    256 MiB decompressed."""
    return PngtFile(path)


def parse_manifest(manifest_json: Union[str, bytes], version: int) -> ParsedManifest:
    """A manifest.json held away from its file, for decode_lap(). `version` is the file's header version.
    Raises UnsupportedVersionError and InvalidManifestError."""
    try:
        raw = json.loads(manifest_json)
    except json.JSONDecodeError as exc:
        raise InvalidManifestError(SENSOR_MANIFEST_ENTRY, f"not valid JSON: {exc}") from exc
    return _parse_manifest(raw, version, SENSOR_MANIFEST_ENTRY)


def read_contents(path: Union[Path, str]) -> PngtContents:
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


def read_manifest(path: Union[Path, str]) -> ParsedManifest:
    """The file's manifest.json, for decode_lap(). Raises what read_session() raises."""
    with open(path) as f:
        return f.manifest


def read_driver_laps(path: Union[Path, str], driver_index: int) -> list[Lap]:
    """One driver's laps, as PngtFile.laps() reads them, or [] for a driver the file doesn't list."""
    with open(path) as f:
        return f.laps(driver_index) if driver_index in f.drivers else []


def read_lap_telemetry(path: Union[Path, str], driver_index: int, lap_number: int) -> dict[str, np.ndarray]:
    """One lap's arrays, as PngtFile.read_lap() reads them."""
    with open(path) as f:
        return f.read_lap(driver_index, lap_number)


def decode_lap(raw: bytes, manifest: ParsedManifest,
               sensors: Optional[Iterable[str]] = None) -> dict[str, np.ndarray]:
    """Decodes one lap's .npz bytes, v1 or v2, as the file stores them, into float32
    arrays by key with NaN restored: lap_distance, lap_time_ms and each sensor the lap holds, or only
    those of `sensors` it holds. `manifest` is the file's, from PngtFile.manifest or parse_manifest().

    Raises CorruptedTelemetryError when the bytes are not a readable lap .npz, or hold an array the
    manifest doesn't list or in a dtype its format version doesn't allow."""
    try:
        return _decode_lap_bytes(raw, manifest, sensors)
    except ValueError as exc:
        raise CorruptedTelemetryError(_LAP_BYTES, None, None, str(exc)) from exc


def _decode_lap_bytes(raw: bytes, manifest: ParsedManifest,
                      sensors: Optional[Iterable[str]]) -> dict[str, np.ndarray]:
    """decode_lap() without the error wrapping. Raises ValueError for bytes that don't decode."""
    if isinstance(sensors, str):
        raise TypeError("sensors is a list of sensor keys, not a single key")
    wanted = None if sensors is None else {*MANDATORY_TELEMETRY_KEYS, *sensors}
    try:
        with zipfile.ZipFile(BytesIO(raw)) as npz:
            return _decode_npz(npz, manifest, wanted)
    except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as exc:
        raise ValueError(f"not a readable .npz: {exc}") from exc


def decode_array(stored: np.ndarray, scale: float, order: int) -> np.ndarray:
    """Inverse of writer.encode_array(), apart from the NaNs it filled: `order` cumulative sums (in int64
    for integers), times scale in float64, as float32. On float32 at scale 1, order 0 it is the identity."""
    decoded = stored.astype(np.int64 if stored.dtype.kind == "i" else np.float64)
    for _ in range(order):
        decoded = np.cumsum(decoded)
    return (decoded * np.float64(scale)).astype(np.float32)


def read_lap_npz_bytes(path: Union[Path, str], driver_index: int, lap_number: int) -> bytes:
    """Returns one lap's `.npz` exactly as stored, for clients that decode it themselves.
    Raises DriverNotFoundError when that driver/lap entry does not exist."""
    zf = validate_pngt_zip(path)
    try:
        try:
            return read_entry(zf, _PATHS.lap_entry(driver_index, lap_number), path)
        except KeyError as exc:
            raise DriverNotFoundError(path, driver_index) from exc
    finally:
        zf.close()


def _decode_npz(npz: zipfile.ZipFile, manifest: ParsedManifest,
                wanted: Optional[set[str]]) -> dict[str, np.ndarray]:
    allowed = _LAP_DTYPES[manifest.version]
    names = npz.namelist()
    arrays = {}
    for name in names:
        key = name.removesuffix(".npy")
        if key == name or (key.endswith(NAN_SUFFIX) and f"{key.removesuffix(NAN_SUFFIX)}.npy" in names):
            continue
        encoding = manifest.encodings.get(key)
        if encoding is None:
            raise ValueError(f"{key!r} has no manifest entry")
        if wanted is not None and key not in wanted:
            continue
        stored = _read_npy(npz, name)
        if stored.dtype.str not in allowed or stored.ndim != 1:
            raise ValueError(f"{key!r} is stored as {stored.dtype.str} {stored.shape}; version "
                             f"{manifest.version} allows 1-D {', '.join(allowed)}")
        decoded = decode_array(stored, encoding.scale, encoding.order)
        nan_name = f"{key}{NAN_SUFFIX}.npy"
        if nan_name in names:
            indices = _read_npy(npz, nan_name)
            if indices.dtype.str != "<u4" or (indices.size and indices.max() >= decoded.size):
                raise ValueError(f"{nan_name} is not uint32 indices into {key!r}")
            decoded[indices] = np.nan
        arrays[key] = decoded
    return arrays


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
            laps_raw = read_json(zf, entry, path).get("laps", [])
            laps[driver.driver_index] = [_dict_to_lap_metadata(lap, path, version >= 2) for lap in laps_raw]
    return _LapTelemetrySection(session=session, drivers=drivers, manifest=manifest, laps=laps)


def _driver_index(driver: Union[int, ParsedDriver]) -> int:
    return driver.driver_index if isinstance(driver, ParsedDriver) else driver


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


def _read_manifest(zf: zipfile.ZipFile, path, version: int) -> ParsedManifest:
    try:
        raw_bytes = read_entry(zf, SENSOR_MANIFEST_ENTRY, path)
    except KeyError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is missing") from exc
    try:
        raw = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is not valid JSON: {exc}") from exc
    return _parse_manifest(raw, version, path)


def _parse_manifest(raw, version: int, path) -> ParsedManifest:
    """manifest.json, with each array's encoding: from the manifest in v2, DEFAULT_ENCODING in v1."""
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
            mandatory = {key: _parse_encoding(channels[key]["encoding"]) for key in MANDATORY_TELEMETRY_KEYS}
        else:
            mandatory = dict.fromkeys(MANDATORY_TELEMETRY_KEYS, DEFAULT_ENCODING)
        sensors = {
            key: SensorConfig(
                key=key,
                label=meta["label"],
                unit=meta["unit"],
                type=SensorType(meta["type"]),
                encoding=_parse_encoding(meta["encoding"]) if encoded else DEFAULT_ENCODING,
                range=tuple(meta["range"]) if "range" in meta else None,
                should_display=meta.get("should_display", True),
            )
            for key, meta in raw.get("sensors", {}).items()
        }
    except KeyError as exc:
        raise InvalidManifestError(path, f"entry missing required field {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise InvalidManifestError(path, f"invalid entry: {exc}") from exc
    return ParsedManifest(version=version, sensors=sensors, mandatory_encodings=mandatory)


def _parse_encoding(raw: dict) -> SensorEncoding:
    return SensorEncoding(scale=raw["scale"], order=raw["order"])


def _dict_to_session(raw: dict, path) -> ParsedSessionMetadata:
    try:
        track_raw = raw["track"]
        laps_raw = raw["laps"]
        session_best_raw = laps_raw.get("session_best")
        return ParsedSessionMetadata(
            session_uid=raw["session_uid"],
            session_name=raw["session_name"],
            session_type=raw["session_type"],
            app_version=raw["app_version"],
            game_year=raw["game_year"],
            formula=raw["formula"],
            game_version=raw["game_version"],
            timestamp=raw["timestamp"],
            track=TrackInfo(id=track_raw["id"], name=track_raw["name"]),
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


def _dict_to_driver(raw: dict, path) -> ParsedDriver:
    try:
        return ParsedDriver(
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


def _dict_to_lap_metadata(raw: dict, path, pit_flags_known: bool) -> Lap:
    try:
        return Lap(
            lap_number=raw["lap_number"],
            lap_time_ms=raw.get("lap_time_ms"),
            valid=bool(raw["valid"]),  # 0/1 in most v1 files
            tyre_compound=raw["tyre_compound"],
            tyre_laps=raw["tyre_laps"],
            pit_in_lap=raw["pit_in_lap"] if pit_flags_known else None,
            pit_out_lap=raw["pit_out_lap"] if pit_flags_known else None,
            ers_harvest_limit_j=raw.get("ers_harvest_limit_j"),
            sector_ends_ms=None if raw.get("sector_ends_ms") is None else tuple(raw["sector_ends_ms"]),
            num_points=raw["num_points"],
            is_good=raw["is_good"],
            start_distance_m=raw.get("start_distance_m"),
            end_distance_m=raw.get("end_distance_m"),
            max_gap_m=raw.get("max_gap_m"),
        )
    except KeyError as exc:
        raise MalformedSessionError(path, f"laps.json entry missing required field {exc}") from exc
