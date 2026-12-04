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
import zipfile
import zlib
from dataclasses import dataclass
from functools import cached_property
from io import BytesIO
from pathlib import Path
from typing import Union

import numpy as np
import orjson

from .archive import (CONTENT_SESSION_DATA, MANIFEST_MANDATORY_CHANNELS,
                      NAN_SUFFIX, SENSOR_MANIFEST_ENTRY,
                      open_lap_telemetry_zip, read_contents_from_zip,
                      read_json, read_version, validate_pngt_zip)
from .dto import (DEFAULT_ENCODING, MANDATORY_TELEMETRY_KEYS, ParsedDriver,
                  ParsedLap, ParsedSessionMetadata, PngtContents,
                  SensorConfig, SensorEncoding, SensorType, SessionBest,
                  TrackInfo)
from .exceptions import (CorruptedTelemetryError, DriverNotFoundError,
                         InvalidManifestError, MalformedSessionError,
                         SectionNotPresentError)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# The dtypes a lap array may be stored in, by format version
_LAP_DTYPES = {1: ("<f4",), 2: ("|i1", "<i2", "<i4")}

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class ParsedSession:
    session: ParsedSessionMetadata
    drivers: list[ParsedDriver]
    sensors: list[SensorConfig]

@dataclass(frozen=True)
class ParsedManifest:
    """A file's manifest.json, parsed: what decode_lap() needs to decode that file's laps."""
    version: int
    sensors: list[SensorConfig]
    mandatory_encodings: dict[str, SensorEncoding]

    @cached_property
    def encodings(self) -> dict[str, SensorEncoding]:
        """The encoding of every array a lap of this file may hold, by key."""
        return {**self.mandatory_encodings, **{sensor.key: sensor.encoding for sensor in self.sensors}}

# -------------------------------------- FUNCTIONS ----------------------------------------------------------------------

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
        entry = read_contents_from_zip(zf, path).session_data_entry
        if entry is None:
            raise SectionNotPresentError(path, CONTENT_SESSION_DATA)
        try:
            raw = zf.read(entry)
        except KeyError as exc:
            raise MalformedSessionError(path, f"{entry} is missing") from exc
        try:
            data = orjson.loads(raw)
        except orjson.JSONDecodeError as exc:
            raise MalformedSessionError(path, f"{entry} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise MalformedSessionError(path, f"{entry} is not a JSON object")
        return data
    finally:
        zf.close()


def read_session(path: Union[Path, str]) -> ParsedSession:
    """Reads header.json + manifest.json + session.json + drivers.json into a
    ParsedSession. Raises NotAZipFileError/InvalidHeaderError/UnsupportedFormatError/
    UnsupportedVersionError/SectionNotPresentError/InvalidManifestError/MalformedSessionError."""
    zf = open_lap_telemetry_zip(path)
    try:
        session_raw = read_json(zf, "session.json", path)
        drivers_raw = read_json(zf, "drivers.json", path)
        sensors = _read_manifest(zf, path).sensors
        session = _dict_to_session(session_raw, path)
        drivers = [_dict_to_driver(d, path) for d in drivers_raw.get("drivers", [])]
        return ParsedSession(session=session, drivers=drivers, sensors=sensors)
    finally:
        zf.close()


def read_manifest(path: Union[Path, str]) -> ParsedManifest:
    """The file's manifest.json, for decode_lap(). Raises what read_session() raises for the header,
    and InvalidManifestError."""
    zf = open_lap_telemetry_zip(path)
    try:
        return _read_manifest(zf, path)
    finally:
        zf.close()


def read_driver_laps(path: Union[Path, str], driver_index: int) -> list[ParsedLap]:
    """Reads lap metadata for one driver. A Restricted driver has no folder on disk --
    this is expected, documented behavior, so it returns [] rather than raising.
    pit_in_lap and pit_out_lap are None in a v1 file."""
    zf = open_lap_telemetry_zip(path)
    try:
        entry = f"drivers/{driver_index:02d}/laps.json"
        if entry not in zf.namelist():
            return []
        pit_flags_known = read_version(zf) >= 2
        laps_raw = read_json(zf, entry, path)
        return [_dict_to_lap_metadata(lap, path, pit_flags_known) for lap in laps_raw.get("laps", [])]
    finally:
        zf.close()


def read_lap_telemetry(path: Union[Path, str], driver_index: int, lap_number: int) -> dict[str, np.ndarray]:
    """Reads one lap's telemetry arrays, decoded as decode_lap() does. Returns exactly the array
    names present in that .npz file, so an older file with fewer sensors works unchanged. Raises
    CorruptedTelemetryError for a lap decode_lap() rejects."""
    zf = open_lap_telemetry_zip(path)
    try:
        entry = f"drivers/{driver_index:02d}/lap_{lap_number:03d}.npz"
        try:
            raw = zf.read(entry)
        except KeyError as exc:
            raise DriverNotFoundError(path, driver_index) from exc
        manifest = _read_manifest(zf, path)
        try:
            return decode_lap(raw, manifest)
        except ValueError as exc:
            raise CorruptedTelemetryError(path, driver_index, lap_number, str(exc)) from exc
    finally:
        zf.close()


def decode_lap(raw: bytes, manifest: ParsedManifest) -> dict[str, np.ndarray]:
    """Decodes one lap's .npz bytes, v1 or v2, as read_lap_npz_bytes() returns them, into float32
    arrays by key with NaN restored. `manifest` is the file's, from read_manifest().

    Raises ValueError when the bytes are not a readable lap .npz, or hold an array the manifest
    doesn't list or in a dtype its format version doesn't allow."""
    try:
        with zipfile.ZipFile(BytesIO(raw)) as npz:
            return _decode_npz(npz, manifest)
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
            return zf.read(f"drivers/{driver_index:02d}/lap_{lap_number:03d}.npz")
        except KeyError as exc:
            raise DriverNotFoundError(path, driver_index) from exc
    finally:
        zf.close()


def _decode_npz(npz: zipfile.ZipFile, manifest: ParsedManifest) -> dict[str, np.ndarray]:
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
    with npz.open(name) as f:
        return np.lib.format.read_array(f, allow_pickle=False)


def _read_manifest(zf: zipfile.ZipFile, path) -> ParsedManifest:
    """manifest.json, with each array's encoding: from the manifest in v2, DEFAULT_ENCODING in v1."""
    try:
        raw_bytes = zf.read(SENSOR_MANIFEST_ENTRY)
    except KeyError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is missing") from exc
    try:
        raw = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise InvalidManifestError(path, f"{SENSOR_MANIFEST_ENTRY} is not valid JSON: {exc}") from exc
    version = read_version(zf)
    encoded = version >= 2
    if encoded and not isinstance(raw.get(MANIFEST_MANDATORY_CHANNELS), dict):
        raise InvalidManifestError(path, f"'{MANIFEST_MANDATORY_CHANNELS}' is missing")
    try:
        if encoded:
            channels = raw[MANIFEST_MANDATORY_CHANNELS]
            mandatory = {key: _parse_encoding(channels[key]["encoding"]) for key in MANDATORY_TELEMETRY_KEYS}
        else:
            mandatory = dict.fromkeys(MANDATORY_TELEMETRY_KEYS, DEFAULT_ENCODING)
        sensors = [
            SensorConfig(
                key=key,
                label=meta["label"],
                unit=meta["unit"],
                type=SensorType(meta["type"]),
                encoding=_parse_encoding(meta["encoding"]) if encoded else DEFAULT_ENCODING,
                range=tuple(meta["range"]) if "range" in meta else None,
                should_display=meta.get("should_display", True),
            )
            for key, meta in raw.get("sensors", {}).items()
        ]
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
            laps_count=laps_raw["count"],
            session_best=None if session_best_raw is None else SessionBest(
                driver_index=session_best_raw["driver_index"],
                lap_number=session_best_raw["lap_number"],
                lap_time_ms=session_best_raw["lap_time_ms"],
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


def _dict_to_lap_metadata(raw: dict, path, pit_flags_known: bool) -> ParsedLap:
    try:
        return ParsedLap(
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
