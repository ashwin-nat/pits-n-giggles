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

"""Writes the sample files for the .pngt version the library writes, each with its <case>.json, as README.md
describes. Files of older versions are kept as they are: nothing can write them any more.

    poetry run python tests/pngt_sample_data/generate.py

Expected values come from each case's source data and SPEC.md's decoding rule, never from reading a file
back, so a reader or writer bug can't hide in its own expectations."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import json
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
                      SessionDataEntry, SessionMetadata, EnvironmentTelemetryData,
                      Track, write_session, write_session_data_only)
from lib.pngt.dto import ENVIRONMENT_CHANNEL_ENCODINGS, ENVIRONMENT_TELEMETRY_ENTRY  # noqa: E402
from lib.pngt.writer import encode_array  # noqa: E402

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parent
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)  # fixed, so a rebuild without changes is byte-identical
_SESSION_DATA = SessionDataEntry("sample.json", b'{"race_info": {"laps": 2}, "note": "opaque to the format"}')

Entries = dict[str, bytes]

# -------------------------------------- SOURCE DATA -------------------------------------------------------------------

def _session() -> SessionMetadata:
    return SessionMetadata(session_uid=8723641095837261824, session_name="Sample session", session_type="Race",
                           app_version="sample", game_year=25, formula="F1 Modern", game_version="1.0",
                           timestamp="2026-12-04T10:00:00+00:00", track=Track(id=10, name="Spa"),
                           track_length_m=7004, player_index=0, sector_starts_m=(2000.5, 4500.25),
                           ers_max_capacity_j=4000000.0)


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


def _telemetry(start: float = 0.5, step: float = 31.25, **overrides) -> dict[str, list[float]]:
    i = np.arange(8, dtype=np.float64)
    columns = {
        "lap_distance": start + i * step,
        "lap_time_ms": i * 16.0 + 3.0,
        "frame_id": i + 1000,
        "speed": 180.0 + 7.3 * np.sin(i),
        "throttle": np.clip(60.0 + 13.37 * i, 0, 100),
        "gear": np.minimum(3 + i // 2, 8),
        "tyre_temp.surface.fl": 95.0 + i,
    }
    columns.update(overrides)
    return {key: list(map(float, values)) for key, values in columns.items()}


def _lap(number: int, telemetry: dict[str, list[float]], *, time_ms: int = 90_000, valid: bool = True,
         pit_in: bool = False, pit_out: bool = False,
         overtake: Optional[bool] = None) -> CompletedLap:
    return CompletedLap(
        metadata=LapMetadata(lap_number=number, lap_time_ms=time_ms, valid=valid, tyre_compound="Soft", tyre_laps=3,
                             pit_in_lap=pit_in, pit_out_lap=pit_out, ers_harvest_limit_j=2000000.0,
                             sector_ends_ms=(30_000, 60_000), overtake_active=overtake),
        telemetry=telemetry)


def _driver_data() -> dict[int, DriverExportData]:
    """Both drivers drive lap 1 in the same frames. Driver 0's lap 2 has a flashback: frames 1012 to 4999 are gone."""
    after_flashback = [1008, 1009, 1010, 1011, 5000, 5001, 5002, 5003]
    return {
        0: DriverExportData(0, [_lap(1, _telemetry(), pit_out=True, overtake=False),
                                _lap(2, _telemetry(start=-12.5, frame_id=after_flashback), time_ms=89_500,
                                     pit_in=True, overtake=True)]),
        1: DriverExportData(1, [_lap(1, _telemetry(step=40.0), time_ms=91_250, valid=False)]),
    }

def _environment_telemetry() -> EnvironmentTelemetryData:
    """A sample every 30 frames, one of them without a track temperature."""
    return EnvironmentTelemetryData(
        sensors=[_sensor("weather", 1, 0, True, range=(0, 6)), _sensor("track_temp", 1, 1)],
        telemetry={"frame_id": [990.0, 1020.0, 1050.0, 1080.0], "weather": [0.0, 0.0, 3.0, 3.0],
                   "track_temp": [31.0, 31.0, float("nan"), 30.0]})

# -------------------------------------- ARCHIVES ----------------------------------------------------------------------

def _written(data: Optional[dict[int, DriverExportData]] = None,
             session_data: Optional[SessionDataEntry] = None,
             environment_telemetry: Optional[EnvironmentTelemetryData] = None) -> Entries:
    """The entries write_session() produces, lap files repacked deterministically."""
    with tempfile.TemporaryDirectory() as tmp:
        path = write_session(Path(tmp) / "case.pngt", _session(), _sensors(), _drivers(),
                             _driver_data() if data is None else data, environment_telemetry, session_data=session_data)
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


def _patch_laps(entries: Entries, patch: Callable[[dict[str, np.ndarray]], None]) -> None:
    """Apply patch to the stored arrays of every lap."""
    for name in [name for name in entries if name.endswith(".npz")]:
        arrays = _lap_arrays(entries, name)
        patch(arrays)
        entries[name] = _npz(arrays)

# -------------------------------------- EXPECTATIONS ------------------------------------------------------------------

def _expected(description: str, entries: Entries, data: Optional[dict[int, DriverExportData]],
              environment_telemetry: Optional[EnvironmentTelemetryData] = None) -> dict:
    """What a reader must return for a readable file, from its JSON entries and the source telemetry."""
    header = json.loads(entries["header.json"])
    contents = header["contents"]
    has_laps = contents["lap_telemetry"] is not None
    session_data_path = None if contents["session_data"] is None else contents["session_data"]["path"]
    expected = {
        "description": description,
        "contents": {"lap_telemetry": has_laps, "session_data": session_data_path},
        "session_data": None if session_data_path is None else json.loads(entries[session_data_path]),
    }
    if not has_laps:
        return expected
    drivers = json.loads(entries["drivers.json"])["drivers"]
    manifest = json.loads(entries["manifest.json"])
    expected.update(
        version=header["version"],
        session=_session_view(json.loads(entries["session.json"])),
        sensors=_sensors_view(manifest["sensors"]),
        drivers=[{"driver_index": d["driver_index"], "name": d["name"], "team": d["team"],
                  "car_number": d["car_number"], "nationality": d.get("nationality"),
                  "platform": d.get("platform"), "is_telemetry_public": d["is_telemetry_public"]} for d in drivers],
        laps={str(d["driver_index"]): _laps_view(entries, d["driver_index"]) for d in drivers},
        telemetry=_telemetry_expected(data),
        environment_sensors=_sensors_view(manifest.get("environment_sensors", {})),
        environment_telemetry=(None if environment_telemetry is None
                               else _environment_telemetry_expected(environment_telemetry)),
    )
    return expected


def _sensors_view(sensors: dict) -> dict:
    return {key: {"label": s["label"], "unit": s["unit"], "type": s["type"],
                  "should_display": s.get("should_display", True), "range": s.get("range")}
            for key, s in sensors.items()}


def _environment_telemetry_expected(environment_telemetry: EnvironmentTelemetryData) -> dict:
    encodings = {**ENVIRONMENT_CHANNEL_ENCODINGS, **{s.key: s.encoding for s in environment_telemetry.sensors}}
    return {key: _array_expected(values, encodings[key]) for key, values in environment_telemetry.telemetry.items()}


def _session_view(raw: dict) -> dict:
    view = {key: raw.get(key) for key in ("session_name", "session_type", "app_version", "game_year", "formula",
                                          "game_version", "timestamp", "track", "track_length_m", "player_index",
                                          "sector_starts_m", "ers_max_capacity_j", "laps")}
    return {"session_uid": str(raw["session_uid"]), **view}


def _laps_view(entries: Entries, driver_index: int) -> list[dict]:
    name = f"drivers/{driver_index:02d}/laps.json"
    if name not in entries:
        return []
    optional = ("lap_time_ms", "ers_harvest_limit_j", "sector_ends_ms", "start_distance_m", "end_distance_m",
                "max_gap_m", "standing_start", "overtake_active")
    return [{
        **{key: lap[key] for key in ("lap_number", "valid", "tyre_compound", "tyre_laps", "pit_in_lap", "pit_out_lap",
                                     "num_points", "is_good")},
        **{key: lap.get(key) for key in optional},
    } for lap in json.loads(entries[name])["laps"]
        if f"drivers/{driver_index:02d}/lap_{lap['lap_number']:03d}.npz" in entries]


def _telemetry_expected(data: Optional[dict[int, DriverExportData]]) -> dict:
    encodings = {**MANDATORY_TELEMETRY_ENCODINGS, **{s.key: s.encoding for s in _sensors()}}
    return {f"{driver_index}/{lap.metadata.lap_number}": {
        key: _array_expected(values, encodings[key]) for key, values in lap.telemetry.items()}
        for driver_index, driver in (_driver_data() if data is None else data).items()
        for lap in driver.completed_laps}


def _array_expected(values, encoding: SensorEncoding) -> dict:
    """An array reads back as round(v / scale) * scale in float64, then float32, which is within scale / 2 of the
    float32 written."""
    written = np.asarray(values, dtype=np.float32)
    steps = np.round(written.astype(np.float64) / encoding.scale)
    decoded = (steps * np.float64(encoding.scale)).astype(np.float32)
    return {"values": _json_floats(decoded), "written": _json_floats(written), "bound": encoding.scale / 2}


def _json_floats(array: np.ndarray) -> list[Optional[float]]:
    """float32 values as the shortest decimals that round back to them, NaN as null."""
    return [None if np.isnan(v) else float(np.format_float_positional(v, unique=True)) for v in array]

# -------------------------------------- CASES -------------------------------------------------------------------------

def _ok(description: str, entries: Entries, data=None, environment_telemetry=None) -> tuple[Entries, dict]:
    return entries, _expected(description, entries, data, environment_telemetry)


def _rejected(description: str, entries: Entries, error: str, lap: Optional[str] = None,
              at: Optional[str] = None) -> tuple[Entries, dict]:
    expected = {"description": description, "error": error, "at": at or ("open" if lap is None else "lap")}
    if lap is not None:
        expected["lap"] = lap
    return entries, expected


def _v3_session():
    return _ok("v3: two drivers, session data, environment telemetry with a missing sample, and `frame_id` in every "
               "lap. Driver 0's lap 2 has a gap in its frames, left by a flashback",
               _written(session_data=_SESSION_DATA, environment_telemetry=_environment_telemetry()),
               environment_telemetry=_environment_telemetry())


def _v3_nan_samples():
    nan = float("nan")
    data = {0: DriverExportData(0, [_lap(1, _telemetry(speed=[nan, 181.5, nan, nan, 190.25, 191.0, 192.0, nan],
                                                       gear=[nan] * 8))])}
    return _ok("v3: leading, inner and trailing NaN, and an all-NaN array, next to a `frame_id` without any",
               _written(data=data), data)


def _v3_without_frame_id():
    entries = _written()
    _patch_json(entries, "manifest.json", lambda manifest: manifest["mandatory_channels"].pop("frame_id"))
    _patch_laps(entries, lambda arrays: arrays.pop("frame_id"))
    data = _driver_data()
    for driver in data.values():
        for lap in driver.completed_laps:
            del lap.telemetry["frame_id"]
    return _ok("A v3 file without `frame_id`, in `mandatory_channels` or the laps. It opens, and a reader returns "
               "nothing for `frame_id`", entries, data)


def _v3_unknown_hidden_column():
    entries = _written()
    encoding = SensorEncoding(scale=0.5, order=1)
    values = np.arange(8) * 0.5 + 20.0
    _patch_json(entries, "manifest.json", lambda manifest: manifest["mandatory_channels"].update(
        later_column={"encoding": {"scale": encoding.scale, "order": encoding.order}}))
    _patch_laps(entries, lambda arrays: arrays.update(
        later_column=encode_array(values, encoding.scale, encoding.order)))
    data = _driver_data()
    expected = _expected("`mandatory_channels` lists `later_column`, a column no reader knows yet. It can be read by "
                         "its key, and is not in the sensor list", entries, data)
    for lap in expected["telemetry"].values():
        lap["later_column"] = _array_expected(values, encoding)
    return entries, expected


def _v3_session_data_only():
    with tempfile.TemporaryDirectory() as tmp:
        entries = _read_entries(write_session_data_only(Path(tmp) / "case.pngt", _SESSION_DATA))
    return _ok("v3, `contents.lap_telemetry` is null: session data only, no session, drivers or laps", entries)


def _array_not_in_manifest():
    entries = _written()
    _patch_laps(entries, lambda arrays: arrays.update(brake=arrays["speed"]))
    return _rejected("A v3 lap holds a `brake` array the manifest doesn't list", entries,
                     "CorruptedTelemetryError", "0/1")


def _without_lap_distance():
    entries = _written()
    _patch_json(entries, "manifest.json", lambda manifest: manifest["mandatory_channels"].pop("lap_distance"))
    return _rejected("A v3 manifest whose `mandatory_channels` lacks `lap_distance`", entries, "InvalidManifestError")


def _session_array_not_in_manifest():
    entries = _written(environment_telemetry=_environment_telemetry())
    arrays = _lap_arrays(entries, ENVIRONMENT_TELEMETRY_ENTRY)
    arrays["humidity"] = arrays["weather"]
    entries[ENVIRONMENT_TELEMETRY_ENTRY] = _npz(arrays)
    return _rejected("The environment telemetry holds a `humidity` array the manifest doesn't list", entries,
                     "CorruptedEnvironmentTelemetryError", at="environment_telemetry")


def _environment_telemetry_missing():
    entries = _written(environment_telemetry=_environment_telemetry())
    del entries[ENVIRONMENT_TELEMETRY_ENTRY]
    return _rejected("The manifest lists environment sensors, and the file has no environment_telemetry.npz", entries,
                     "CorruptedEnvironmentTelemetryError", at="environment_telemetry")


def _environment_sensors_without_frame_id():
    entries = _written(environment_telemetry=_environment_telemetry())
    _patch_json(entries, "manifest.json", lambda manifest: manifest["environment_channels"].pop("frame_id"))
    return _rejected("A manifest with `environment_sensors` whose `environment_channels` lacks `frame_id`", entries,
                     "InvalidManifestError")


def _future_version():
    entries = _written()
    _patch_json(entries, "header.json", lambda header: header.update(version=4))
    return _rejected("Header version 4, which no reader supports yet", entries, "UnsupportedVersionError")


CASES: dict[str, Callable[[], tuple[Entries, dict]]] = {
    "v3_session": _v3_session,
    "v3_nan_samples": _v3_nan_samples,
    "v3_without_frame_id": _v3_without_frame_id,
    "v3_unknown_hidden_column": _v3_unknown_hidden_column,
    "v3_session_data_only": _v3_session_data_only,
    # Rejected
    "reject_v3_array_not_in_manifest": _array_not_in_manifest,
    "reject_v3_without_lap_distance": _without_lap_distance,
    "reject_v3_environment_array_not_in_manifest": _session_array_not_in_manifest,
    "reject_v3_environment_telemetry_missing": _environment_telemetry_missing,
    "reject_v3_environment_sensors_without_frame_id": _environment_sensors_without_frame_id,
    "reject_future_version": _future_version,
}

# -------------------------------------- MAIN --------------------------------------------------------------------------

def _dump(expected: dict) -> str:
    """Indented JSON with each flat list on one line, so long arrays stay readable."""
    text = json.dumps(expected, indent=2)
    return re.sub(r"\[\s+([^\[\]{}]*?)\s+\]", lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]",
                  text) + "\n"


def main() -> None:
    for name, build in CASES.items():
        entries, expected = build()
        (SAMPLE_DIR / f"{name}.pngt").write_bytes(_zip(entries, stored=True))
        (SAMPLE_DIR / f"{name}.json").write_text(_dump(expected), encoding="utf-8", newline="\n")
    print(f"Wrote {len(CASES)} cases to {SAMPLE_DIR}")


if __name__ == "__main__":
    main()
