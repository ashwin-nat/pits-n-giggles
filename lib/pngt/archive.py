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
import zipfile
from pathlib import Path
from typing import Iterable, Optional, Union

from .dto import (LapTelemetryPaths, Contents, SessionBest, SessionLaps,
                  SessionDataEntry)
from .exceptions import (EntryTooLargeError, InvalidHeaderError,
                         MalformedSessionError, NotAZipFileError,
                         SectionNotPresentError, UnsupportedFormatError,
                         UnsupportedVersionError)

# -------------------------------------- CONSTANTS ----------------------------------------------------------------------

HEADER_FORMAT = "pngt"
READABLE_VERSIONS = (1, 2, 3)
WRITE_VERSION = 3
HEADER_ENTRY = "header.json"
SENSOR_MANIFEST_ENTRY = "manifest.json"
ZIP_MAGIC = b"PK\x03\x04"
CONTENT_LAP_TELEMETRY = "lap_telemetry"
CONTENT_SESSION_DATA = "session_data"
# manifest.json section, from v2 on, holding the mandatory columns' encodings
MANIFEST_MANDATORY_CHANNELS = "mandatory_channels"
# manifest.json sections, optional, describing environment_telemetry.npz
MANIFEST_ENVIRONMENT_CHANNELS = "environment_channels"
MANIFEST_ENVIRONMENT_SENSORS = "environment_sensors"
# Inside a lap .npz, from v2 on, `<key>.nan.npy` holds an array's NaN indices
NAN_SUFFIX = ".nan"
# Largest decompressed size an entry may declare. zipfile stops at the declared size, so this bounds a zip bomb
MAX_ENTRY_BYTES = 256 * 1024 * 1024

# -------------------------------------- FUNCTIONS ----------------------------------------------------------------------

def build_header(session_data: Optional[SessionDataEntry], has_lap_telemetry: bool) -> dict:
    """header.json's content. `contents` names every section and where its entries are, with None for
    one the file does not hold. A file without `contents` is an older lap-telemetry-only one."""
    return {
        "format": HEADER_FORMAT,
        "version": WRITE_VERSION,
        "contents": {
            CONTENT_LAP_TELEMETRY: dataclasses.asdict(LapTelemetryPaths()) if has_lap_telemetry else None,
            CONTENT_SESSION_DATA: {"path": session_data.entry_name} if session_data else None,
        },
    }


def validate_pngt_zip(path: Union[Path, str]) -> zipfile.ZipFile:
    """Sniffs ZIP magic bytes, opens as a ZipFile, reads header.json, checks format
    then version. Returns the open ZipFile; the caller is responsible for closing it.

    Raises NotAZipFileError / InvalidHeaderError / UnsupportedFormatError /
    UnsupportedVersionError.
    """
    path = Path(path)

    with open(path, "rb") as f:
        magic = f.read(4)
    if magic != ZIP_MAGIC:
        raise NotAZipFileError(path)

    try:
        zf = zipfile.ZipFile(path)  # pylint: disable=consider-using-with
    except zipfile.BadZipFile as exc:
        raise NotAZipFileError(path) from exc

    try:
        raw = read_entry(zf, HEADER_ENTRY, path)
    except KeyError as exc:
        zf.close()
        raise InvalidHeaderError(path, f"{HEADER_ENTRY} is missing") from exc
    except zipfile.BadZipFile as exc:
        zf.close()
        raise NotAZipFileError(path) from exc
    except EntryTooLargeError:
        zf.close()
        raise

    try:
        header = json.loads(raw)
    except json.JSONDecodeError as exc:
        zf.close()
        raise InvalidHeaderError(path, f"{HEADER_ENTRY} is not valid JSON: {exc}") from exc

    if not isinstance(header, dict) or "format" not in header or "version" not in header:
        zf.close()
        raise InvalidHeaderError(path, f"{HEADER_ENTRY} is missing required keys 'format'/'version'")

    actual_format = header["format"]
    if actual_format != HEADER_FORMAT:
        zf.close()
        raise UnsupportedFormatError(path, actual_format)

    actual_version = header["version"]
    # Reject a JSON true: Python treats it as 1 and would accept it, but the JS reader would not
    if isinstance(actual_version, bool) or actual_version not in READABLE_VERSIONS:
        zf.close()
        raise UnsupportedVersionError(path, actual_version, READABLE_VERSIONS)

    return zf


def read_version(zf: zipfile.ZipFile) -> int:
    """header.json's version, from an archive validate_pngt_zip() has accepted."""
    return json.loads(zf.read(HEADER_ENTRY))["version"]


def read_contents_from_zip(zf: zipfile.ZipFile, path: Union[Path, str]) -> Contents:
    """Which sections an already-validated archive holds. A header without `contents` is an older
    lap-telemetry-only file."""
    contents = json.loads(zf.read(HEADER_ENTRY)).get("contents")
    if contents is None:
        return Contents(lap_telemetry=True, session_data=None)
    if not isinstance(contents, dict):
        raise InvalidHeaderError(path, "'contents' is not an object")
    session_data = contents.get(CONTENT_SESSION_DATA)
    if session_data is not None and not (isinstance(session_data, dict) and isinstance(session_data.get("path"), str)):
        raise InvalidHeaderError(path, "'contents.session_data' has no 'path'")
    return Contents(
        lap_telemetry=contents.get(CONTENT_LAP_TELEMETRY) is not None,
        session_data=None if session_data is None else session_data["path"],
    )


def open_lap_telemetry_zip(path: Union[Path, str]) -> zipfile.ZipFile:
    """validate_pngt_zip() for callers that need the lap_telemetry section. Raises
    SectionNotPresentError if the file has none."""
    zf = validate_pngt_zip(path)
    try:
        if not read_contents_from_zip(zf, path).lap_telemetry:
            raise SectionNotPresentError(path, CONTENT_LAP_TELEMETRY)
    except Exception:
        zf.close()
        raise
    return zf


def recompute_totals(driver_laps: Iterable[tuple[int, list[dict]]]) -> SessionLaps:
    """session.json's `laps` from each driver's lap dicts (as written to laps.json): the lap count
    over every driver and the fastest valid timed lap, None if no lap qualifies. Used by
    write_session() and delete_laps(), so laps.count means the same whichever last wrote the file."""
    total = 0
    best_driver = best_lap = best_time = None

    for driver_index, laps in driver_laps:
        total += len(laps)
        for lap in laps:
            if lap.get("valid") and lap.get("lap_time_ms") is not None:
                if best_time is None or lap["lap_time_ms"] < best_time:
                    best_time = lap["lap_time_ms"]
                    best_driver = driver_index
                    best_lap = lap["lap_number"]

    session_best = None if best_time is None else SessionBest(
        driver_index=best_driver, lap_number=best_lap, lap_time_ms=best_time
    )
    return SessionLaps(count=total, session_best=session_best)


def session_laps_to_dict(laps: SessionLaps) -> dict:
    """session.json's `laps` shape. Shared by write_session() and delete_laps() so the two can't
    drift into writing different shapes for it."""
    best = laps.session_best
    return {
        "count": laps.count,
        "session_best": None if best is None else {
            "driver_index": best.driver_index,
            "lap_number": best.lap_number,
            "lap_time_ms": best.lap_time_ms,
        },
    }


def read_entry(zf: zipfile.ZipFile, name: str, path) -> bytes:
    """An entry's bytes. Raises KeyError if the archive lacks it, EntryTooLargeError if it declares more
    than MAX_ENTRY_BYTES."""
    info = zf.getinfo(name)
    if info.file_size > MAX_ENTRY_BYTES:
        raise EntryTooLargeError(path, name, info.file_size, MAX_ENTRY_BYTES)
    return zf.read(info)


def read_json(zf: zipfile.ZipFile, name: str, path) -> dict:
    try:
        raw = read_entry(zf, name, path)
    except KeyError as exc:
        raise MalformedSessionError(path, f"{name} is missing") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MalformedSessionError(path, f"{name} is not valid JSON: {exc}") from exc


def write_json(zf: zipfile.ZipFile, name: str, data: dict) -> None:
    zf.writestr(name, json.dumps(data).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)


def rebuild_archive(
    src_path: Path,
    dest_path: Path,
    *,
    skip_names: set,
    overrides: dict,
) -> None:
    """Copies every entry from src_path into a new archive at dest_path, skipping
    skip_names and replacing the content of any entry named in overrides with its
    (JSON-serialized) value. Every other entry is copied byte-for-byte, preserving
    its original compression type."""
    with zipfile.ZipFile(src_path) as src_zf, zipfile.ZipFile(dest_path, "w") as dst_zf:
        for name in src_zf.namelist():
            if name in overrides:
                write_json(dst_zf, name, overrides[name])
            elif name not in skip_names:
                info = src_zf.getinfo(name)
                dst_zf.writestr(name, src_zf.read(name), compress_type=info.compress_type)
