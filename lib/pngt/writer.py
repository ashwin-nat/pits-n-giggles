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

import os
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Generator, Optional, Sequence, Union

import numpy as np

from .archive import (MANIFEST_MANDATORY_CHANNELS, MANIFEST_ENVIRONMENT_CHANNELS,
                      MANIFEST_ENVIRONMENT_SENSORS, NAN_SUFFIX, build_header,
                      recompute_totals, session_laps_to_dict, write_json)
from .completeness import measure_lap_coverage
from .dto import (MANDATORY_TELEMETRY_ENCODINGS, MANDATORY_TELEMETRY_KEYS,
                  ENVIRONMENT_CHANNEL_ENCODINGS, ENVIRONMENT_TELEMETRY_ENTRY,
                  CompletedLap, DriverExportData, DriverRecord,
                  LapTelemetryPaths, Sensor, SensorEncoding,
                  SessionDataEntry, SessionLaps, SessionMetadata,
                  EnvironmentTelemetryData)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_LAP_DEFLATE_LEVEL = 1
_UNENCODABLE_PRINT_LIMIT = 10 # Arrays named in the unencodable line; the rest are counted
_INT_DTYPES = tuple(np.dtype(dtype) for dtype in ("|i1", "<i2", "<i4"))

# -------------------------------------- FUNCTIONS ----------------------------------------------------------------------

def write_session(
    dest_path: Union[Path, str],
    session: SessionMetadata,
    sensors: list[Sensor],
    drivers: list[DriverRecord],
    driver_data: dict[int, DriverExportData],
    environment_telemetry: Optional[EnvironmentTelemetryData] = None,
    session_data: Optional[SessionDataEntry] = None,
) -> Path:
    """Writes a complete .pngt file to dest_path.

    `session_data`, when given, is stored as its own opaque entry next to the lap
    telemetry and listed in header.json's `contents`. `contents` is always written,
    with `session_data` null when omitted.

    `environment_telemetry`, when given, is stored as environment_telemetry.npz, its sensors and
    channels listed in manifest.json's `environment_sensors` and `environment_channels`.

    Each array is stored by its sensor's `encoding` (the mandatory columns by
    MANDATORY_TELEMETRY_ENCODINGS), recorded in manifest.json. A sample the encoding can't
    hold (infinite, or too large for int32) is written as NaN, and one printed line lists them
    (the launcher logs a subsystem's stdout). NaN is the only missing value.

    `sensors` is a top-level parameter, not part of `session` -- it maps to its own
    manifest.json entry. `drivers` must include every driver, including restricted-telemetry
    ones; `driver_data` must have an entry for each driver whose telemetry was
    recorded -- that presence is what makes a driver "public" on disk, there is no
    separate flag to set.

    Derives and persists what the caller doesn't supply: each driver's
    is_telemetry_public (`driver_index in driver_data`), each lap's num_points
    (`len(telemetry["lap_distance"])`) and is_good (the fastest valid completed
    lap, unless overridden later via mark_lap_good()), and the session's
    `laps` (recompute_totals() over every driver's laps).

    Raises ValueError for anything that spans two independently-constructed
    arguments and so can't be caught by a constructor: a duplicate sensor key, an
    unregistered sensor key in a lap's telemetry, a lap without every mandatory column and
    sensor, or a driver_data entry for a driver_index not present in `drivers`. session_type
    and tyre_compound are NOT validated against a fixed set -- see _validate_lap.
    """
    dest_path = Path(dest_path)
    paths = LapTelemetryPaths()
    _validate_sensors(sensors)
    _validate_driver_data(sensors, drivers, driver_data)
    driver_laps = {driver_index: _laps_with_good_flags(data) for driver_index, data in driver_data.items()}
    lap_dicts = {driver_index: [_lap_dict(lap, is_good) for lap, is_good in laps]
                 for driver_index, laps in driver_laps.items()}
    laps = recompute_totals(lap_dicts.items())

    with _atomic_zip(dest_path) as zf:
        write_json(zf, "header.json", build_header(session_data, has_lap_telemetry=True))
        if session_data is not None:
            _write_session_data(zf, session_data)
        write_json(zf, paths.sensor_manifest, _manifest(sensors, environment_telemetry))
        write_json(zf, paths.session, _session_to_dict(session, laps))
        write_json(zf, paths.drivers,
                   {"drivers": [_driver_to_dict(d, d.driver_index in driver_data) for d in drivers]})
        unencodable = _write_driver_laps(zf, paths, driver_laps, lap_dicts, _lap_encodings(sensors))
        if environment_telemetry is not None:
            encodings = {**ENVIRONMENT_CHANNEL_ENCODINGS,
                         **{sensor.key: sensor.encoding for sensor in environment_telemetry.sensors}}
            unencodable.extend(("environment telemetry", key, count) for key, count in _write_npz(
                zf, ENVIRONMENT_TELEMETRY_ENTRY, environment_telemetry.telemetry, encodings).items())

    if unencodable:
        _print_unencodable(dest_path, unencodable)
    return dest_path


def write_session_data_only(dest_path: Union[Path, str], session_data: SessionDataEntry) -> Path:
    """Writes a container holding only `session_data`: header.json plus its one entry, no lap
    telemetry. For a save where lap recording is off."""
    dest_path = Path(dest_path)
    with _atomic_zip(dest_path) as zf:
        write_json(zf, "header.json", build_header(session_data, has_lap_telemetry=False))
        _write_session_data(zf, session_data)
    return dest_path


def write_container(
    dest_path: Union[Path, str],
    lap_telemetry_args: Optional[tuple],
    session_data: Optional[SessionDataEntry],
) -> Path:
    """Writes whichever sections were given as one container. Module level and picklable, for a
    process pool worker.

    Args:
        dest_path (Union[Path, str]): Where to write.
        lap_telemetry_args (Optional[tuple]): write_session()'s positional args (dest_path first),
            or None for a container without lap telemetry.
        session_data (Optional[SessionDataEntry]): The session data section, or None.

    Raises ValueError if neither section was given.
    """
    if lap_telemetry_args is not None:
        return write_session(*lap_telemetry_args, session_data=session_data)
    if session_data is None:
        raise ValueError("Nothing to write: no lap telemetry and no session data")
    return write_session_data_only(dest_path, session_data)


@contextmanager
def _atomic_zip(dest_path: Path) -> Generator[zipfile.ZipFile, None, None]:
    """A zip written to a .tmp sibling, moved onto dest_path when the block completes and removed if it raises."""
    tmp_path = dest_path.with_name(dest_path.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp_path, "w") as zf:
            yield zf
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    os.replace(tmp_path, dest_path)


def _lap_encodings(sensors: list[Sensor]) -> dict[str, SensorEncoding]:
    """Every lap array's encoding, by key: the mandatory columns' and each sensor's."""
    return {**MANDATORY_TELEMETRY_ENCODINGS, **{sensor.key: sensor.encoding for sensor in sensors}}


def _laps_with_good_flags(data: DriverExportData) -> list[tuple[CompletedLap, bool]]:
    """The driver's completed laps with their default is_good, then the in-progress lap (never good)."""
    laps = list(zip(data.completed_laps, _default_good_flags(data.completed_laps)))
    if data.in_progress_lap is not None:
        laps.append((data.in_progress_lap, False))
    return laps


def _write_driver_laps(zf: zipfile.ZipFile, paths: LapTelemetryPaths,
                       driver_laps: dict[int, list[tuple[CompletedLap, bool]]], lap_dicts: dict[int, list[dict]],
                       encodings: dict[str, SensorEncoding]) -> list[tuple[str, str, int]]:
    """Each driver's laps.json and lap npz files. Returns the unencodable samples as
    (where, key, count)."""
    unencodable = []
    for driver_index, laps in driver_laps.items():
        write_json(zf, paths.laps_entry(driver_index), {"laps": lap_dicts[driver_index]})
        for lap, _ in laps:
            lap_number = lap.metadata.lap_number
            name = paths.lap_entry(driver_index, lap_number)
            unencodable.extend((f"driver {driver_index} lap {lap_number}", key, count)
                               for key, count in _write_npz(zf, name, lap.telemetry, encodings).items())
    return unencodable


def _print_unencodable(dest_path: Path, unencodable: list[tuple[str, str, int]]) -> None:
    """One stdout line: the total, then (where, key, count) for up to _UNENCODABLE_PRINT_LIMIT
    arrays. Flushed, as a process pool worker may exit before stdout would be."""
    shown = unencodable[:_UNENCODABLE_PRINT_LIMIT]
    details = ", ".join(f"{where} {key} x{count}" for where, key, count in shown)
    if len(unencodable) > len(shown):
        details += f", and {len(unencodable) - len(shown)} more"
    total = sum(count for *_, count in unencodable)
    print(f"{dest_path}: wrote {total} unencodable sample(s) as NaN: {details}", flush=True)


def _write_session_data(zf: zipfile.ZipFile, session_data: SessionDataEntry) -> None:
    zf.writestr(session_data.entry_name, session_data.payload, compress_type=zipfile.ZIP_DEFLATED)


def _default_good_flags(laps: list[CompletedLap]) -> list[bool]:
    """Marks the fastest valid+timed lap good; every other lap is not good."""
    valid_laps = [lap for lap in laps if lap.metadata.valid and lap.metadata.lap_time_ms is not None]
    if not valid_laps:
        return [False] * len(laps)
    fastest = min(valid_laps, key=lambda lap: lap.metadata.lap_time_ms)
    return [lap is fastest for lap in laps]


def _manifest(sensors: list[Sensor], environment_telemetry: Optional[EnvironmentTelemetryData]) -> dict:
    """manifest.json's content: the mandatory columns' encodings, and each sensor's entry. With session
    telemetry, its columns' encodings and its sensors too."""
    manifest = {
        MANIFEST_MANDATORY_CHANNELS: _channels_dict(MANDATORY_TELEMETRY_ENCODINGS),
        "sensors": {sensor.key: _sensor_manifest_entry(sensor) for sensor in sensors},
    }
    if environment_telemetry is not None:
        manifest[MANIFEST_ENVIRONMENT_CHANNELS] = _channels_dict(ENVIRONMENT_CHANNEL_ENCODINGS)
        manifest[MANIFEST_ENVIRONMENT_SENSORS] = {sensor.key: _sensor_manifest_entry(sensor)
                                              for sensor in environment_telemetry.sensors}
    return manifest


def _channels_dict(encodings: dict[str, SensorEncoding]) -> dict:
    return {key: {"encoding": _encoding_dict(encoding)} for key, encoding in encodings.items()}


def _sensor_manifest_entry(sensor: Sensor) -> dict:
    entry = {"label": sensor.label, "unit": sensor.unit, "type": sensor.type.value,
             "should_display": sensor.should_display, "encoding": _encoding_dict(sensor.encoding)}
    if sensor.range is not None:
        entry["range"] = list(sensor.range)
    return entry


def _encoding_dict(encoding: SensorEncoding) -> dict:
    return {"scale": encoding.scale, "order": encoding.order}


def _validate_sensors(sensors: list[Sensor]) -> None:
    # sensor.type's own validity is enforced by Sensor.__post_init__. Duplicate
    # keys are a property of the whole list, not any one Sensor, so that's all
    # that's left to check here.
    seen_keys = set()
    for sensor in sensors:
        if sensor.key in seen_keys:
            raise ValueError(f"Duplicate sensor key {sensor.key!r} in sensors")
        seen_keys.add(sensor.key)


def _validate_driver_data(
    sensors: list[Sensor],
    drivers: list[DriverRecord],
    driver_data: dict[int, DriverExportData],
) -> None:
    sensor_keys = {s.key for s in sensors}
    driver_indices = {d.driver_index for d in drivers}

    unknown = driver_data.keys() - driver_indices
    if unknown:
        raise ValueError(f"driver_data has entries for driver_index(es) not in drivers: {sorted(unknown)}")

    for data in driver_data.values():
        for lap in data.completed_laps:
            _validate_lap(lap, sensor_keys)
        if data.in_progress_lap is not None:
            _validate_lap(data.in_progress_lap, sensor_keys)


def _validate_lap(lap: CompletedLap, sensor_keys: set) -> None:
    # tyre_compound is deliberately NOT validated against a fixed set -- the format spec
    # gives it as illustrative examples, not a closed enum, keeping real-sim domain
    # knowledge out of this format-agnostic library (see _validate_sensors for the same
    # reasoning on session_type).
    if "lap_distance" not in lap.telemetry:
        # num_points is derived from this array (see _lap_dict) -- silently defaulting
        # to 0 for a lap that's missing it entirely would be worse than failing fast.
        raise ValueError(f"Lap {lap.metadata.lap_number} telemetry is missing the mandatory 'lap_distance' array")

    unknown_keys = set(lap.telemetry.keys()) - sensor_keys - set(MANDATORY_TELEMETRY_KEYS)
    if unknown_keys:
        raise ValueError(
            f"Unregistered sensor key(s) in telemetry for lap {lap.metadata.lap_number}: {sorted(unknown_keys)}"
        )
    # Readers rely on every lap holding every manifest sensor; a sample with no value is NaN
    missing_keys = (sensor_keys | set(MANDATORY_TELEMETRY_KEYS)) - set(lap.telemetry.keys())
    if missing_keys:
        raise ValueError(
            f"Lap {lap.metadata.lap_number} telemetry is missing registered key(s): {sorted(missing_keys)}"
        )


def _session_to_dict(session: SessionMetadata, laps: SessionLaps) -> dict:
    return {
        "session_uid": session.session_uid,
        "session_name": session.session_name,
        "session_type": session.session_type,
        "app_version": session.app_version,
        "game_year": session.game_year,
        "formula": session.formula,
        "game_version": session.game_version,
        "timestamp": session.timestamp,
        "track": {
            "id": session.track.id,
            "name": session.track.name,
        },
        "track_length_m": session.track_length_m,
        "player_index": session.player_index,
        "sector_starts_m": None if session.sector_starts_m is None else list(session.sector_starts_m),
        "ers_max_capacity_j": session.ers_max_capacity_j,
        "laps": session_laps_to_dict(laps),
    }


def _driver_to_dict(driver: DriverRecord, is_telemetry_public: bool) -> dict:
    return {
        "driver_index": driver.driver_index,
        "name": driver.name,
        "team": driver.team,
        "car_number": driver.car_number,
        "nationality": driver.nationality,
        "platform": driver.platform,
        "is_telemetry_public": is_telemetry_public,
    }


def _lap_dict(lap: CompletedLap, is_good: bool) -> dict:
    metadata = lap.metadata
    coverage = measure_lap_coverage(lap.telemetry["lap_distance"])
    return {
        "lap_number": metadata.lap_number,
        "lap_time_ms": metadata.lap_time_ms,
        "valid": bool(metadata.valid),
        "tyre_compound": metadata.tyre_compound,
        "tyre_laps": metadata.tyre_laps,
        "pit_in_lap": metadata.pit_in_lap,
        "pit_out_lap": metadata.pit_out_lap,
        "ers_harvest_limit_j": metadata.ers_harvest_limit_j,
        "overtake_active": metadata.overtake_active,
        "num_points": len(lap.telemetry["lap_distance"]),
        "is_good": is_good,
        "sector_ends_ms": None if metadata.sector_ends_ms is None else list(metadata.sector_ends_ms),
        "start_distance_m": coverage.start_distance_m,
        "end_distance_m": coverage.end_distance_m,
        "max_gap_m": coverage.max_gap_m,
        "standing_start": metadata.standing_start,
    }


def encode_array(values: np.ndarray, scale: float, order: int) -> Optional[np.ndarray]:
    """round(v / scale), differenced `order` times, in the narrowest of |i1, <i2, <i4 that holds it.
    NaN is forward-filled first (0 before the first finite sample). Returns None when any value is
    unencodable (see _unencodable)."""
    encoding = SensorEncoding(scale=scale, order=order)
    filled = _forward_fill(np.asarray(values, dtype=np.float64))
    if _unencodable(filled, encoding).any():
        return None
    return _encode(filled, encoding)


def _unencodable(values: np.ndarray, encoding: SensorEncoding) -> np.ndarray:
    """Mask of the non-NaN values the encoding can't hold: infinite, or past encoding.max_steps."""
    return ~np.isnan(values) & ~(np.abs(values / encoding.scale) <= encoding.max_steps)


def _encode(filled: np.ndarray, encoding: SensorEncoding) -> np.ndarray:
    """encode_array() on finite values within encoding.max_steps, so every difference fits int32."""
    encoded = np.round(filled / encoding.scale).astype(np.int64)
    for _ in range(encoding.order):
        encoded = np.diff(encoded, prepend=np.int64(0))
    low, high = (int(encoded.min()), int(encoded.max())) if encoded.size else (0, 0)
    for dtype in _INT_DTYPES[:-1]:
        info = np.iinfo(dtype)
        if info.min <= low and high <= info.max:
            return encoded.astype(dtype)
    return encoded.astype(_INT_DTYPES[-1])


def _forward_fill(values: np.ndarray) -> np.ndarray:
    valid = ~np.isnan(values)
    if valid.all():
        return values
    if not valid.any():
        return np.zeros_like(values)
    index = np.maximum.accumulate(np.where(valid, np.arange(values.size), 0))
    filled = values[index]
    filled[: np.argmax(valid)] = 0.0
    return filled


def _write_npz(zf: zipfile.ZipFile, name: str, telemetry: dict[str, Sequence[float]],
               encodings: dict[str, SensorEncoding]) -> dict[str, int]:
    """A standard npz of the encoded arrays and, for those with any, their NaN indices. Writes
    unencodable samples as NaN, and returns how many each array had (only arrays with any)."""
    unencodable = {}
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=_LAP_DEFLATE_LEVEL) as npz:
        for key, values in telemetry.items():
            values = np.asarray(values, dtype=np.float32).astype(np.float64)
            encoding = encodings[key]
            bad = _unencodable(values, encoding)
            if bad.any():
                unencodable[key] = int(np.count_nonzero(bad))
                values[bad] = np.nan
            _write_npy(npz, key, _encode(_forward_fill(values), encoding))
            nan_indices = np.flatnonzero(np.isnan(values))
            if nan_indices.size:
                _write_npy(npz, key + NAN_SUFFIX, nan_indices.astype("<u4"))
    zf.writestr(name, buf.getvalue(), compress_type=zipfile.ZIP_STORED)
    return unencodable


def _write_npy(npz: zipfile.ZipFile, key: str, array: np.ndarray) -> None:
    with npz.open(f"{key}.npy", "w") as f:
        np.lib.format.write_array(f, array, allow_pickle=False)
