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

"""Rebuilds the .pngt sample data: every <case>.pngt and its <case>.json, as README.md describes.

    poetry run python tests/pngt_sample_data/generate.py

Expected values come from each case's source data and SPEC.md's decoding rule, never from reading a file
back, so a reader or writer bug can't hide in its own expectations."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import base64
import json
import random
import re
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Callable, Optional

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# pylint: disable=wrong-import-position
from lib.pngt import (MANDATORY_TELEMETRY_ENCODINGS, CompletedLap,  # noqa: E402
                      DriverExportData, DriverRecord, LapMetadata,
                      Sensor, SensorEncoding, SensorType,
                      SessionDataEntry, SessionMetadata, Track,
                      write_session, write_session_data_only)
from lib.pngt.archive import MAX_ENTRY_BYTES  # noqa: E402

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parent
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)  # fixed, so a rebuild without changes is byte-identical
_OVERSIZED = 1 << 30  # a declared decompressed size above the readers' 256 MiB limit
_SESSION_DATA = SessionDataEntry("sample.json", b'{"race_info": {"laps": 2}, "note": "opaque to the format"}')

Entries = dict[str, bytes]

# -------------------------------------- SOURCE DATA -------------------------------------------------------------------

def _session(**overrides) -> SessionMetadata:
    fields = dict(session_uid=8723641095837261824, session_name="Sample session", session_type="Race",
                  app_version="sample", game_year=25, formula="F1 Modern", game_version="1.0",
                  timestamp="2026-12-04T10:00:00+00:00", track=Track(id=10, name="Spa"),
                  track_length_m=7004, player_index=0, sector_starts_m=(2000.5, 4500.25),
                  ers_max_capacity_j=4000000.0)
    fields.update(overrides)
    return SessionMetadata(**fields)


def _drivers() -> list[DriverRecord]:
    return [DriverRecord(0, "Driver A", "Team A", 1, None, None),
            DriverRecord(1, "Driver B", "Team B", 22, "NL", "Steam")]


def _sensor(key: str, scale: float, order: int, discrete: bool = False, **extra) -> Sensor:
    return Sensor(key=key, label=key.replace(".", " ").title(), unit="" if discrete else "u",
                        type=SensorType.DISCRETE if discrete else SensorType.CONTINUOUS,
                        encoding=SensorEncoding(scale=scale, order=order), **extra)


def _sensors() -> list[Sensor]:
    return [_sensor("speed", 1, 1), _sensor("throttle", 0.1, 1, range=(0, 100)), _sensor("gear", 1, 0, True),
            _sensor("tyre_temp.surface.fl", 1, 1, should_display=False)]


def _telemetry(n: int = 8, start: float = 0.5, step: float = 31.25, **overrides) -> dict[str, list[float]]:
    i = np.arange(n, dtype=np.float64)
    columns = {
        "lap_distance": start + i * step,
        "lap_time_ms": i * 16.0 + 3.0,
        "speed": 180.0 + 7.3 * np.sin(i),
        "throttle": np.clip(60.0 + 13.37 * i, 0, 100),
        "gear": np.minimum(3 + i // 2, 8),
        "tyre_temp.surface.fl": 95.0 + i,
    }
    columns.update(overrides)
    return {key: list(map(float, values)) for key, values in columns.items() if values is not None}


def _lap(number: int, telemetry: dict[str, list[float]], *, time_ms: Optional[int] = 90_000, valid: bool = True,
         pit_in: bool = False, pit_out: bool = False, sector_ends_ms: Optional[tuple[int, int]] = (30_000, 60_000)
         ) -> CompletedLap:
    return CompletedLap(
        metadata=LapMetadata(lap_number=number, lap_time_ms=time_ms, valid=valid, tyre_compound="Soft", tyre_laps=3,
                             pit_in_lap=pit_in, pit_out_lap=pit_out, ers_harvest_limit_j=2000000.0,
                             sector_ends_ms=sector_ends_ms),
        telemetry=telemetry)


def _driver_data() -> dict[int, DriverExportData]:
    return {
        0: DriverExportData(0, [_lap(1, _telemetry(), pit_out=True), _lap(2, _telemetry(start=-12.5), time_ms=89_500,
                                                                         pit_in=True)]),
        1: DriverExportData(1, [_lap(1, _telemetry(step=40.0), time_ms=91_250, valid=False)]),
    }

# -------------------------------------- ARCHIVES ----------------------------------------------------------------------

def _written(version: int, *, session: Optional[SessionMetadata] = None, sensors: Optional[list[Sensor]] = None,
             drivers: Optional[list[DriverRecord]] = None, data: Optional[dict[int, DriverExportData]] = None,
             session_data: Optional[SessionDataEntry] = None) -> Entries:
    """The entries write_session() produces, lap files repacked deterministically."""
    with tempfile.TemporaryDirectory() as tmp:
        path = write_session(Path(tmp) / "case.pngt", session or _session(), _sensors() if sensors is None else sensors,
                             drivers or _drivers(), _driver_data() if data is None else data,
                             session_data=session_data, format_version=version)
        return _read_entries(path)


def _read_entries(path: Path) -> Entries:
    with zipfile.ZipFile(path) as zf:
        return {name: _repack(zf.read(name)) if name.endswith(".npz") else zf.read(name) for name in zf.namelist()}


def _repack(npz: bytes) -> bytes:
    with zipfile.ZipFile(BytesIO(npz)) as src:
        return _zip({name: src.read(name) for name in src.namelist()}, stored=False)


def _npz(arrays: dict[str, np.ndarray]) -> bytes:
    """A lap .npz holding exactly these arrays, as given."""
    entries = {}
    for key, array in arrays.items():
        buf = BytesIO()
        np.lib.format.write_array(buf, np.asarray(array), allow_pickle=False)
        entries[f"{key}.npy"] = buf.getvalue()
    return _zip(entries, stored=False)


def _zip(entries: Entries, stored: bool) -> bytes:
    """A zip of entries with fixed timestamps. `stored` keeps .npz entries uncompressed, as the outer archive does."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, _ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED if stored and name.endswith(".npz") else zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def _patch_json(entries: Entries, name: str, patch: Callable[[dict], None]) -> None:
    data = json.loads(entries[name])
    patch(data)
    entries[name] = json.dumps(data).encode()


def _lap_arrays(entries: Entries, name: str) -> dict[str, np.ndarray]:
    with zipfile.ZipFile(BytesIO(entries[name])) as npz:
        return {n.removesuffix(".npy"): np.lib.format.read_array(BytesIO(npz.read(n))) for n in npz.namelist()}

# -------------------------------------- EXPECTATIONS ------------------------------------------------------------------

def _expected(description: str, entries: Entries, data: Optional[dict[int, DriverExportData]],
              sensors: Optional[list[Sensor]]) -> dict:
    """What a reader must return for a readable file, from its JSON entries and the source telemetry."""
    header = json.loads(entries["header.json"])
    contents = header.get("contents")
    has_laps = contents is None or contents.get("lap_telemetry") is not None
    session_data_path = None if contents is None or contents.get("session_data") is None \
        else contents["session_data"]["path"]
    expected = {
        "description": description,
        "contents": {"lap_telemetry": has_laps, "session_data": session_data_path},
        "session_data": None if session_data_path is None else json.loads(entries[session_data_path]),
    }
    if not has_laps:
        return expected
    version = header["version"]
    drivers = json.loads(entries["drivers.json"])["drivers"]
    expected.update(
        version=version,
        session=_session_view(json.loads(entries["session.json"])),
        sensors={key: {"label": s["label"], "unit": s["unit"], "type": s["type"],
                       "should_display": s.get("should_display", True), "range": s.get("range")}
                 for key, s in json.loads(entries["manifest.json"])["sensors"].items()},
        drivers=[{"driver_index": d["driver_index"], "name": d["name"], "team": d["team"],
                  "car_number": d["car_number"], "nationality": d.get("nationality"),
                  "platform": d.get("platform"), "is_telemetry_public": d["is_telemetry_public"]} for d in drivers],
        laps={str(d["driver_index"]): _laps_view(entries, d["driver_index"], version) for d in drivers},
        telemetry=_telemetry_expected(data, sensors, version),
    )
    return expected


def _session_view(raw: dict) -> dict:
    view = {key: raw.get(key) for key in ("session_name", "session_type", "app_version", "game_year", "formula",
                                          "game_version", "timestamp", "track", "track_length_m", "player_index",
                                          "sector_starts_m", "ers_max_capacity_j", "laps")}
    return {"session_uid": str(raw["session_uid"]), **view}


def _laps_view(entries: Entries, driver_index: int, version: int) -> list[dict]:
    name = f"drivers/{driver_index:02d}/laps.json"
    if name not in entries:
        return []
    optional = ("lap_time_ms", "ers_harvest_limit_j", "sector_ends_ms", "start_distance_m", "end_distance_m",
                "max_gap_m", "standing_start")
    return [{
        **{key: lap[key] for key in ("lap_number", "tyre_compound", "tyre_laps", "num_points", "is_good")},
        **{key: lap.get(key) for key in optional},
        "valid": bool(lap["valid"]),
        "pit_in_lap": lap["pit_in_lap"] if version >= 2 else None,
        "pit_out_lap": lap["pit_out_lap"] if version >= 2 else None,
    } for lap in json.loads(entries[name])["laps"]
        if f"drivers/{driver_index:02d}/lap_{lap['lap_number']:03d}.npz" in entries]


def _telemetry_expected(data: Optional[dict[int, DriverExportData]], sensors: Optional[list[Sensor]],
                        version: int) -> dict:
    data = _driver_data() if data is None else data
    encodings = {**MANDATORY_TELEMETRY_ENCODINGS, **{s.key: s.encoding for s in (_sensors() if sensors is None
                                                                                  else sensors)}}
    telemetry = {}
    for driver_index, driver in data.items():
        laps = driver.completed_laps + ([driver.in_progress_lap] if driver.in_progress_lap else [])
        for lap in laps:
            telemetry[f"{driver_index}/{lap.metadata.lap_number}"] = {
                key: _array_expected(values, encodings[key] if version >= 2 else None)
                for key, values in lap.telemetry.items()}
    return telemetry


def _array_expected(values, encoding: Optional[SensorEncoding]) -> dict:
    """A v1 array reads back as its float32 values. A v2 one as round(v / scale) * scale in float64, then float32,
    which is within scale / 2 of the float32 written."""
    written = np.asarray(values, dtype=np.float32)
    if encoding is None:
        return {"values": _json_floats(written)}
    steps = np.round(written.astype(np.float64) / encoding.scale)
    decoded = (steps * np.float64(encoding.scale)).astype(np.float32)
    return {"values": _json_floats(decoded), "written": _json_floats(written), "bound": encoding.scale / 2}


def _json_floats(array: np.ndarray) -> list[Optional[float]]:
    """float32 values as the shortest decimals that round back to them, NaN as null."""
    return [None if np.isnan(v) else float(np.format_float_positional(v, unique=True)) for v in array]

# -------------------------------------- CASES -------------------------------------------------------------------------

def _ok(description: str, entries: Entries, data=None, sensors=None) -> tuple[Entries, dict]:
    return entries, _expected(description, entries, data, sensors)


def _rejected(description: str, entries: Entries, error: str, lap: Optional[str] = None) -> tuple[Entries, dict]:
    expected = {"description": description, "error": error, "at": "open" if lap is None else "lap"}
    if lap is not None:
        expected["lap"] = lap
    return entries, expected


def _header_no_contents():
    entries = _written(1)
    _patch_json(entries, "header.json", lambda header: header.pop("contents"))
    return _ok("v1 header without `contents`: an older lap-telemetry-only file", entries)


def _header_lap_telemetry_empty_object():
    entries = _written(1)
    _patch_json(entries, "header.json", lambda header: header["contents"].update(lap_telemetry={}))
    return _ok("`contents.lap_telemetry` is `{}`: present, though falsy in Python", entries)


def _header_lap_telemetry_paths():
    return _ok("Today's header: `lap_telemetry` lists its paths, and the file also holds session data",
               _written(1, session_data=_SESSION_DATA))


def _session_data_only(version: int):
    with tempfile.TemporaryDirectory() as tmp:
        entries = _read_entries(write_session_data_only(Path(tmp) / "case.pngt", _SESSION_DATA))
    _patch_json(entries, "header.json", lambda header: header.update(version=version))
    return _ok(f"v{version}, `contents.lap_telemetry` is null: session data only, no session, drivers or laps",
               entries)


def _restricted_driver():
    drivers = _drivers() + [DriverRecord(5, "Restricted", "Team C", 5, None, None)]
    return _ok("Driver 5 is in drivers.json with restricted telemetry, so it has no folder and no laps",
               _written(1, drivers=drivers))


def _in_progress_lap():
    data = _driver_data()
    data[0] = DriverExportData(0, data[0].completed_laps,
                               in_progress_lap=_lap(3, _telemetry(n=4), time_ms=None, valid=False, sector_ends_ms=None))
    return _ok("Driver 0 ends on an in-progress lap 3: no lap time, not valid", _written(1, data=data), data)


def _valid_as_int():
    entries = _written(1)
    for name in ("drivers/00/laps.json", "drivers/01/laps.json"):
        _patch_json(entries, name, lambda laps: [lap.update(valid=int(lap["valid"])) for lap in laps["laps"]])
    return _ok("v1 laps store `valid` as 0/1, as most v1 files do. Readers return booleans", entries)


def _session_uid_above_int64():
    return _ok("`session_uid` is 18446744073709551557, above int64 and 2^53. Readers return it exactly, as a string",
               _written(1, session=_session(session_uid=18446744073709551557)))


def _nan_samples(version: int):
    def telemetry():
        nan = float("nan")
        return _telemetry(speed=[nan, 181.5, nan, nan, 190.25, 191.0, 192.0, nan],
                          gear=[nan] * 8)

    data = {0: DriverExportData(0, [_lap(1, telemetry())])}
    what = "NaN restored from `<key>.nan.npy`" if version >= 2 else "NaN stored in the float32 arrays"
    return _ok(f"v{version}: leading, inner and trailing NaN, and an all-NaN array. {what}",
               _written(version, data=data), data)


def _negative_lap_distance():
    data = {0: DriverExportData(0, [_lap(1, _telemetry(start=-250.0, step=60.0))])}
    return _ok("A lap that starts 250 m before the line, as race starts do", _written(1, data=data), data)


def _lap_row_without_telemetry():
    data = _driver_data()
    entries = _written(2, data=data)
    del entries["drivers/00/lap_001.npz"]
    listed = {**data, 0: DriverExportData(0, data[0].completed_laps[1:])}
    return _ok("Driver 0's laps.json lists laps 1 and 2, but lap 1 has no .npz. Readers list only lap 2, the "
               "session best", entries, listed)


def _older_optional_fields_absent():
    entries = _written(1)

    def strip_session(session):
        for key in ("track_length_m", "player_index", "sector_starts_m", "ers_max_capacity_j"):
            session.pop(key)

    def strip_laps(laps):
        for lap in laps["laps"]:
            for key in ("ers_harvest_limit_j", "sector_ends_ms", "start_distance_m", "end_distance_m", "max_gap_m",
                        "standing_start"):
                lap.pop(key)

    _patch_json(entries, "session.json", strip_session)
    for name in ("drivers/00/laps.json", "drivers/01/laps.json"):
        _patch_json(entries, name, strip_laps)
    return _ok("An older v1 file without the optional session and lap fields, coverage included. They read as null",
               entries)


def _v2_orders():
    sensors = [_sensor("speed", 0.01, 0), _sensor("throttle", 0.01, 1), _sensor("rpm", 0.01, 2)]
    i = np.arange(12, dtype=np.float64)
    tel = _telemetry(n=12, speed=150 + 20 * np.sin(i / 3), throttle=50 + 40 * np.cos(i / 4), rpm=9000 + 300 * i,
                     gear=None, **{"tyre_temp.surface.fl": None})
    tel = {key: values for key, values in tel.items() if key in {"lap_distance", "lap_time_ms", "speed", "throttle",
                                                                 "rpm"}}
    data = {0: DriverExportData(0, [_lap(1, tel, pit_in=True)])}
    return _ok("v2: one array at each order 0, 1 and 2, scale 0.01. Pit flags are read as written",
               _written(2, sensors=sensors, data=data), data, sensors)


def _v2_widths():
    sensors = [_sensor("narrow", 1, 0, True), _sensor("middle", 1, 0, True), _sensor("wide", 1, 0, True)]
    tel = {"lap_distance": [0.0, 1.0, 2.0], "lap_time_ms": [0.0, 16.0, 32.0],
           "narrow": [-128.0, 0.0, 127.0], "middle": [-32768.0, 0.0, 32767.0], "wide": [-32769.0, 0.0, 70000.0]}
    data = {0: DriverExportData(0, [_lap(1, tel)])}
    entries = _written(2, sensors=sensors, data=data)
    widths = {key: array.dtype.str for key, array in _lap_arrays(entries, "drivers/00/lap_001.npz").items()}
    assert widths["narrow"] == "|i1" and widths["middle"] == "<i2" and widths["wide"] == "<i4", widths
    return _ok("v2: arrays stored as int8, int16 and int32, at the edges of each width", entries, data, sensors)


def _same_lap(version: int):
    data = {0: DriverExportData(0, [_lap(1, _telemetry(speed=[201.37, 202.11, 203.94, 204.4, 205.05, 206.66, 207.2,
                                                              208.8]))])}
    other = "v2" if version == 1 else "v1"
    return _ok(f"The lap also in same_lap_{other}. v2 `values` are within `bound` of v1's",
               _written(version, data=data), data)


def _v2_long_lap():
    n = 5000
    i = np.arange(n, dtype=np.float64)
    distance = i * 1.40071 + 0.37 * np.sin(i / 7)
    tel = {"lap_distance": distance, "lap_time_ms": i * 16.667}
    data = {0: DriverExportData(0, [_lap(1, {key: list(map(float, v)) for key, v in tel.items()})])}
    sensors = []
    return _ok("v2: a 7 km, 5000-sample lap. Decoding in float32 instead of float64 misses `values`",
               _written(2, sensors=sensors, data=data), data, sensors)


def _not_a_zip():
    return _rejected("Not a ZIP file", {"": b"this is not a zip archive"}, "NotAZipFileError")


def _wrong_format():
    entries = _written(1)
    _patch_json(entries, "header.json", lambda header: header.update(format="other"))
    return _rejected("A ZIP whose header names another format", entries, "UnsupportedFormatError")


def _version(value, description):
    entries = _written(2)
    _patch_json(entries, "header.json", lambda header: header.update(version=value))
    return _rejected(description, entries, "UnsupportedVersionError")


def _corrupt_npz():
    entries = _written(2)
    entries["drivers/00/lap_001.npz"] = entries["drivers/00/lap_001.npz"][:40]
    return _rejected("Driver 0 lap 1's .npz is truncated", entries, "CorruptedTelemetryError", "0/1")


def _stored_width(version: int, dtype: str):
    entries = _written(version)
    arrays = _lap_arrays(entries, "drivers/00/lap_001.npz")
    arrays["speed"] = arrays["speed"].astype(dtype)
    entries["drivers/00/lap_001.npz"] = _npz(arrays)
    return _rejected(f"A v{version} lap stores `speed` as {dtype}, which v{version} doesn't allow", entries,
                     "CorruptedTelemetryError", "0/1")


def _manifest_patch(description: str, patch: Callable[[dict], None]):
    entries = _written(2)
    _patch_json(entries, "manifest.json", patch)
    return _rejected(description, entries, "InvalidManifestError")


def _array_not_in_manifest(version: int):
    entries = _written(version)
    arrays = _lap_arrays(entries, "drivers/00/lap_001.npz")
    arrays["brake"] = arrays["speed"]
    entries["drivers/00/lap_001.npz"] = _npz(arrays)
    return _rejected(f"A v{version} lap holds a `brake` array the manifest doesn't list", entries,
                     "CorruptedTelemetryError", "0/1")


def _nan_index_out_of_range():
    entries = _written(2)
    arrays = _lap_arrays(entries, "drivers/00/lap_001.npz")
    arrays["speed.nan"] = np.array([99], dtype="<u4")
    entries["drivers/00/lap_001.npz"] = _npz(arrays)
    return _rejected("A v2 lap's `speed.nan.npy` points past the end of `speed`", entries,
                     "CorruptedTelemetryError", "0/1")


def _declare_size(data: bytes, name: str, size: int) -> bytes:
    """A zip whose `name` entry declares `size` bytes decompressed in its local and central headers, though it
    holds what it held. Readers must refuse it from the declared size, before inflating anything."""
    with zipfile.ZipFile(BytesIO(data)) as zf:
        info = zf.getinfo(name)
        central = zf.start_dir
    out = bytearray(data)
    out[info.header_offset + 22:info.header_offset + 26] = size.to_bytes(4, "little")
    while out[central:central + 4] == b"PK\x01\x02":
        name_len, extra_len, comment_len = (int.from_bytes(out[central + i:central + i + 2], "little")
                                            for i in (28, 30, 32))
        if out[central + 46:central + 46 + name_len].decode() == name:
            out[central + 24:central + 28] = size.to_bytes(4, "little")
            return bytes(out)
        central += 46 + name_len + extra_len + comment_len
    raise KeyError(name)


def _oversized_entry():
    # fflate refuses a deflated entry declaring over 1032x its compressed size before any reader check runs,
    # so session.json carries incompressible padding to keep one byte over the limit inside that.
    declared = MAX_ENTRY_BYTES + 1
    entries = _written(2)
    session = json.loads(entries["session.json"])
    session["padding"] = base64.b64encode(random.Random(0).randbytes(270_000)).decode()
    entries["session.json"] = json.dumps(session).encode()
    raw = _declare_size(_zip(entries, stored=True), "session.json", declared)
    with zipfile.ZipFile(BytesIO(raw)) as zf:
        assert declared <= zf.getinfo("session.json").compress_size * 1032
    return _rejected("session.json declares one byte over every reader's 256 MiB limit decompressed",
                     {"": raw}, "EntryTooLargeError")


def _oversized_lap_array():
    entries = _written(2)
    entries["drivers/00/lap_001.npz"] = _declare_size(entries["drivers/00/lap_001.npz"], "speed.npy", _OVERSIZED)
    return _rejected("Driver 0 lap 1's `speed.npy` declares 1 GiB decompressed, above every reader's 256 MiB limit",
                     entries, "CorruptedTelemetryError", "0/1")


def _npy_shape_past_data():
    entries = _written(2)
    with zipfile.ZipFile(BytesIO(entries["drivers/00/lap_001.npz"])) as npz:
        arrays = {name: npz.read(name) for name in npz.namelist()}
    header = BytesIO()
    np.lib.format.write_array_header_1_0(header, {"descr": "<i2", "fortran_order": False, "shape": (1 << 40,)})
    arrays["speed.npy"] = header.getvalue() + arrays["speed.npy"][-16:]
    entries["drivers/00/lap_001.npz"] = _zip(arrays, stored=False)
    return _rejected("Driver 0 lap 1's `speed.npy` header says 2^40 values over 16 bytes of data. Readers must "
                     "check the shape against the data before allocating", entries, "CorruptedTelemetryError", "0/1")


CASES: dict[str, Callable[[], tuple[Entries, dict]]] = {
    # Parse
    "header_no_contents": _header_no_contents,
    "header_lap_telemetry_empty_object": _header_lap_telemetry_empty_object,
    "header_lap_telemetry_paths": _header_lap_telemetry_paths,
    "session_data_only": lambda: _session_data_only(2),
    "session_data_only_v1": lambda: _session_data_only(1),
    "restricted_driver": _restricted_driver,
    "in_progress_lap": _in_progress_lap,
    "valid_as_int": _valid_as_int,
    "session_uid_above_int64": _session_uid_above_int64,
    "nan_samples_v1": lambda: _nan_samples(1),
    "negative_lap_distance": _negative_lap_distance,
    "lap_row_without_telemetry": _lap_row_without_telemetry,
    "older_optional_fields_absent": _older_optional_fields_absent,
    # v2
    "v2_orders": _v2_orders,
    "v2_widths": _v2_widths,
    "nan_samples_v2": lambda: _nan_samples(2),
    "same_lap_v1": lambda: _same_lap(1),
    "same_lap_v2": lambda: _same_lap(2),
    "v2_long_lap": _v2_long_lap,
    # Rejected
    "reject_not_a_zip": _not_a_zip,
    "reject_wrong_format": _wrong_format,
    "reject_future_version": lambda: _version(3, "Header version 3, which no reader supports yet"),
    "reject_version_true": lambda: _version(True, "Header version `true`, which is not the integer 1"),
    "reject_corrupt_npz": _corrupt_npz,
    "reject_v2_stored_int64": lambda: _stored_width(2, "<i8"),
    "reject_v2_stored_float32": lambda: _stored_width(2, "<f4"),
    "reject_v1_stored_int16": lambda: _stored_width(1, "<i2"),
    "reject_v2_unknown_order": lambda: _manifest_patch(
        "A v2 sensor with encoding order 3", lambda m: m["sensors"]["speed"]["encoding"].update(order=3)),
    "reject_v2_sensor_without_encoding": lambda: _manifest_patch(
        "A v2 sensor without an `encoding`", lambda m: m["sensors"]["speed"].pop("encoding")),
    "reject_v2_without_mandatory_channels": lambda: _manifest_patch(
        "A v2 manifest without `mandatory_channels`", lambda m: m.pop("mandatory_channels")),
    "reject_v1_array_not_in_manifest": lambda: _array_not_in_manifest(1),
    "reject_v2_array_not_in_manifest": lambda: _array_not_in_manifest(2),
    "reject_v2_nan_index_out_of_range": _nan_index_out_of_range,
    "reject_oversized_entry": _oversized_entry,
    "reject_oversized_lap_array": _oversized_lap_array,
    "reject_npy_shape_past_data": _npy_shape_past_data,
}

# -------------------------------------- MAIN --------------------------------------------------------------------------

def _dump(expected: dict) -> str:
    """Indented JSON with each flat list on one line, so long arrays stay readable."""
    text = json.dumps(expected, indent=2)
    return re.sub(r"\[\s+([^\[\]{}]*?)\s+\]", lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]",
                  text) + "\n"


def main() -> None:
    for old in [*SAMPLE_DIR.glob("*.pngt"), *SAMPLE_DIR.glob("*.json")]:
        old.unlink()
    for name, build in CASES.items():
        entries, expected = build()
        raw = entries[""] if set(entries) == {""} else _zip(entries, stored=True)
        (SAMPLE_DIR / f"{name}.pngt").write_bytes(raw)
        (SAMPLE_DIR / f"{name}.json").write_text(_dump(expected), encoding="utf-8", newline="\n")
    print(f"Wrote {len(CASES)} cases to {SAMPLE_DIR}")


if __name__ == "__main__":
    main()
