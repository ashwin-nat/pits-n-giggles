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
# pylint: skip-file

import dataclasses
import json
import os
import sys
import zipfile
from io import BytesIO
from pathlib import Path

import allure
import numpy as np
import pytest

# Add the parent directory to the Python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from lib.pngt import (CompletedLap, CorruptedTelemetryError,
                      DriverExportData, DriverNotFoundError, DriverRecord,
                      InvalidHeaderError, InvalidManifestError, LapMetadata,
                      MalformedSessionError, NotAZipFileError, PngtContents,
                      SectionNotPresentError, SensorConfig, SensorType,
                      SessionBest, SessionDataEntry, SessionMetadata,
                      TrackInfo, UnsupportedFormatError,
                      UnsupportedVersionError, LapCoverage, delete_laps,
                      judge_lap_coverage, mark_lap_good, measure_lap_coverage,
                      read_contents, read_driver_laps, read_lap_npz_bytes,
                      read_lap_telemetry, read_session, read_session_data,
                      rename_session, write_container, write_session,
                      write_session_data_only)

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature(".pngt file format")]

# ----------------------------------------------------------------------------------------------------------------------
# Fixtures
#
# Deliberately made-up, non-F1 sensor/driver/track names ("widget_speed", "gizmo.left.temp",
# "Test Driver A"/"Nullteam", "fakecircuit") rather than real F1 terms. This is a structural
# proof that lib/pngt carries zero embedded F1 domain knowledge -- using real sensor keys
# here could make a future reader mistake this for hardcoded F1 awareness, which it deliberately
# lacks: write_session() serializes whatever SensorConfig list it's given.
# ----------------------------------------------------------------------------------------------------------------------

def sample_session():
    return SessionMetadata(
        session_uid=8723641095837261824,
        session_name="Test Session",
        session_type="race",
        app_version="0.0.1-test",
        game_year=2026,
        formula="F1",
        game_version="1.00",
        timestamp="2024-06-01T14:32:00Z",
        track=TrackInfo(id=999, name="Fake Circuit"),
    )


def sample_sensors():
    return [
        SensorConfig(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS),
        SensorConfig(key="gizmo_state", label="Gizmo State", unit="", type=SensorType.DISCRETE),
        SensorConfig(key="gizmo.left.temp", label="Gizmo Left Temp", unit="C", type=SensorType.CONTINUOUS),
    ]


def sample_drivers():
    return [
        DriverRecord(driver_index=1, name="Test Driver A", team="Nullteam",
                     car_number=44, nationality="GB", platform="Steam"),
        DriverRecord(driver_index=2, name="Test Driver B", team="Voidteam",
                     car_number=7, nationality=None, platform=None),
    ]


def _lap(lap_number, lap_time_ms, valid, tyre_compound, tyre_laps, pit_in_lap, pit_out_lap,
         distances, speeds, states, temps, ers_harvest_limit_j=None):
    return CompletedLap(
        metadata=LapMetadata(
            lap_number=lap_number,
            lap_time_ms=lap_time_ms,
            valid=valid,
            tyre_compound=tyre_compound,
            tyre_laps=tyre_laps,
            pit_in_lap=pit_in_lap,
            pit_out_lap=pit_out_lap,
            ers_harvest_limit_j=ers_harvest_limit_j,
        ),
        telemetry={
            "lap_distance": distances,
            "widget_speed": speeds,
            "gizmo_state": states,
            "gizmo.left.temp": temps,
        },
    )


def sample_driver_data():
    # driver 2 is left out of driver_data entirely -- that's what makes it a
    # restricted-telemetry driver on disk, not a separate flag.
    lap1 = _lap(1, 95000, True, "Medium", 1, False, True,
                [0.0, 100.0, 200.0, 300.0], [100.0, float("nan"), 150.0, 200.0], [1, -1, 2, 3], [20.0, 21.0, 22.0, 23.0],
                ers_harvest_limit_j=4_000_000.0)
    lap2 = _lap(2, 90000, True, "Soft", 1, False, False,
                [0.0, 150.0, 300.0], [110.0, 160.0, 210.0], [1, 2, 3], [24.0, 25.0, 26.0])
    in_progress = _lap(3, None, False, "Soft", 2, False, False,
                        [0.0, 50.0], [115.0, 120.0], [1, 1], [24.5, 24.6])
    return {
        1: DriverExportData(driver_index=1, completed_laps=[lap1, lap2], in_progress_lap=in_progress),
    }


def _rebuild_zip(src_path, dst_path, patch_entry=None):
    """Copies every entry from src_path into dst_path, applying patch_entry(name, data) -> data
    to each entry so tests can simulate a hand-edited/forward-compatible .pngt file without
    going through write_session()'s validation."""
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if patch_entry is not None:
                data = patch_entry(item.filename, data)
            dst.writestr(item.filename, data, compress_type=item.compress_type)


def _strip_entry(src_path, dst_path, name_to_remove):
    """Copies every entry from src_path into dst_path except name_to_remove."""
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w") as dst:
        for item in src.infolist():
            if item.filename == name_to_remove:
                continue
            dst.writestr(item.filename, src.read(item.filename), compress_type=item.compress_type)

# ----------------------------------------------------------------------------------------------------------------------
# Round trip
# ----------------------------------------------------------------------------------------------------------------------

def test_round_trip(tmp_path):
    session = sample_session()
    sensors = sample_sensors()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    dest = tmp_path / "session.pngt"

    result = write_session(dest, session, sensors, drivers, driver_data)
    assert result == dest

    parsed = read_session(dest)
    assert parsed.session.session_uid == session.session_uid
    assert parsed.session.session_name == session.session_name
    assert parsed.session.session_type == session.session_type
    assert parsed.session.app_version == session.app_version
    assert parsed.session.game_year == session.game_year
    assert parsed.session.formula == session.formula
    assert parsed.session.game_version == session.game_version
    assert parsed.session.timestamp == session.timestamp
    assert parsed.session.track == session.track
    assert parsed.session.laps_count == 3  # driver 1's 2 completed + 1 in-progress lap; driver 2 has none
    assert parsed.session.session_best == SessionBest(driver_index=1, lap_number=2, lap_time_ms=90000)
    assert parsed.sensors == sensors
    assert [d.driver_index for d in parsed.drivers] == [1, 2]
    assert parsed.drivers[0].is_telemetry_public is True
    assert parsed.drivers[1].is_telemetry_public is False

    laps = read_driver_laps(dest, 1)
    assert [lap.lap_number for lap in laps] == [1, 2, 3]
    assert laps[0].num_points == 4
    assert laps[0].is_good is False
    assert laps[0].ers_harvest_limit_j == 4_000_000.0
    assert laps[1].ers_harvest_limit_j is None
    assert laps[1].num_points == 3
    assert laps[1].is_good is True  # fastest valid lap, auto-marked
    assert laps[2].num_points == 2  # in-progress
    assert laps[2].is_good is False

    telemetry1 = read_lap_telemetry(dest, 1, 1)
    assert set(telemetry1.keys()) == {"lap_distance", "widget_speed", "gizmo_state", "gizmo.left.temp"}
    assert telemetry1["lap_distance"].dtype == np.float32
    np.testing.assert_allclose(telemetry1["lap_distance"], [0.0, 100.0, 200.0, 300.0])
    assert telemetry1["widget_speed"].dtype == np.float32
    assert np.isnan(telemetry1["widget_speed"][1])
    np.testing.assert_allclose(telemetry1["widget_speed"][[0, 2, 3]], [100.0, 150.0, 200.0])
    assert telemetry1["gizmo_state"].dtype == np.float32  # every sensor is float32, no per-sensor dtype
    assert telemetry1["gizmo_state"][1] == -1  # a real value here, not a missing-value marker
    np.testing.assert_array_equal(telemetry1["gizmo_state"][[0, 2, 3]], [1, 2, 3])
    np.testing.assert_allclose(telemetry1["gizmo.left.temp"], [20.0, 21.0, 22.0, 23.0])

    telemetry3 = read_lap_telemetry(dest, 1, 3)
    np.testing.assert_allclose(telemetry3["lap_distance"], [0.0, 50.0])

# ----------------------------------------------------------------------------------------------------------------------
# header.json validation
# ----------------------------------------------------------------------------------------------------------------------

def test_rejects_non_zip_file(tmp_path):
    dest = tmp_path / "bad.pngt"
    dest.write_bytes(b"not a zip file at all")
    with pytest.raises(NotAZipFileError):
        read_session(dest)


def test_rejects_truncated_zip_with_valid_magic(tmp_path):
    # Magic bytes alone aren't enough -- a corrupt/truncated archive past the header
    # must still come back as NotAZipFileError, not a raw zipfile.BadZipFile.
    dest = tmp_path / "truncated.pngt"
    dest.write_bytes(b"PK\x03\x04" + b"\x00" * 20)
    with pytest.raises(NotAZipFileError):
        read_session(dest)


def test_rejects_wrong_format(tmp_path):
    dest = tmp_path / "wrong_format.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "other", "version": 1}))
    with pytest.raises(UnsupportedFormatError):
        read_session(dest)


def test_rejects_wrong_version(tmp_path):
    dest = tmp_path / "wrong_version.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "pngt", "version": 2}))
    with pytest.raises(UnsupportedVersionError):
        read_session(dest)


def test_rejects_missing_header_keys(tmp_path):
    dest = tmp_path / "no_keys.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "pngt"}))
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


def test_rejects_missing_header_entry(tmp_path):
    # A well-formed ZIP that simply has no header.json member at all.
    dest = tmp_path / "no_header.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"sensors": {}}))
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


def test_rejects_malformed_header_json(tmp_path):
    dest = tmp_path / "malformed_header.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", b"not valid json {")
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


def test_rejects_corrupt_zip_discovered_after_open(tmp_path, monkeypatch):
    # A ZIP that opens fine but whose central directory/entries are corrupt enough
    # that reading from it raises zipfile.BadZipFile -- still NotAZipFileError from
    # the caller's point of view, not a raw zipfile.BadZipFile.
    dest = tmp_path / "session.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "pngt", "version": 1}))

    monkeypatch.setattr(zipfile.ZipFile, "read", lambda self, name, *a, **kw: (_ for _ in ()).throw(zipfile.BadZipFile))
    with pytest.raises(NotAZipFileError):
        read_session(dest)

# ----------------------------------------------------------------------------------------------------------------------
# manifest.json (sensor registry) validation
# ----------------------------------------------------------------------------------------------------------------------

def test_read_session_returns_sensor_registry(tmp_path):
    sensors = sample_sensors()
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sensors, sample_drivers(), sample_driver_data())

    assert read_session(dest).sensors == sensors


def test_manifest_missing_raises_invalid_manifest_error(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "manifest.json")

    with pytest.raises(InvalidManifestError):
        read_session(stripped)


def test_manifest_not_valid_json_raises_invalid_manifest_error(tmp_path):
    # manifest.json entry present but its bytes aren't valid JSON at all -- distinct
    # from a well-formed-but-incomplete sensor entry.
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_manifest(name, data):
        return b"not valid json {" if name == "manifest.json" else data

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_manifest)

    with pytest.raises(InvalidManifestError):
        read_session(patched)


def test_manifest_malformed_sensor_entry_raises_invalid_manifest_error(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def strip_label(name, data):
        if name != "manifest.json":
            return data
        obj = json.loads(data)
        first_key = next(iter(obj["sensors"]))
        del obj["sensors"][first_key]["label"]
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=strip_label)

    with pytest.raises(InvalidManifestError):
        read_session(patched)


def test_manifest_invalid_sensor_type_raises_invalid_manifest_error(tmp_path):
    # sensor `type` IS validated against a closed set (SensorType), unlike
    # session_type/tyre_compound -- a value outside {continuous, discrete} in
    # manifest.json must fail to read with InvalidManifestError.
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_type(name, data):
        if name != "manifest.json":
            return data
        obj = json.loads(data)
        first_key = next(iter(obj["sensors"]))
        obj["sensors"][first_key]["type"] = "not_a_real_type"
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_type)

    with pytest.raises(InvalidManifestError):
        read_session(patched)

# ----------------------------------------------------------------------------------------------------------------------
# session.json / drivers.json / laps.json malformed-input handling
# ----------------------------------------------------------------------------------------------------------------------

def test_read_session_missing_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "session.json")

    with pytest.raises(MalformedSessionError):
        read_session(stripped)


def test_read_session_malformed_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_session(name, data):
        return b"not valid json {" if name == "session.json" else data

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_session)

    with pytest.raises(MalformedSessionError):
        read_session(patched)


def test_read_session_missing_required_field_in_session_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def drop_track(name, data):
        if name != "session.json":
            return data
        obj = json.loads(data)
        del obj["track"]
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=drop_track)

    with pytest.raises(MalformedSessionError):
        read_session(patched)


def test_read_session_missing_required_field_in_driver_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def drop_car_number(name, data):
        if name != "drivers.json":
            return data
        obj = json.loads(data)
        del obj["drivers"][0]["car_number"]
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=drop_car_number)

    with pytest.raises(MalformedSessionError):
        read_session(patched)


def test_read_driver_laps_missing_required_field_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def drop_valid(name, data):
        if name != "drivers/01/laps.json":
            return data
        obj = json.loads(data)
        del obj["laps"][0]["valid"]
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=drop_valid)

    with pytest.raises(MalformedSessionError):
        read_driver_laps(patched, 1)


def test_read_lap_telemetry_missing_lap_raises_driver_not_found(tmp_path):
    # Same exception as an unknown driver_index -- from read_lap_telemetry's point of
    # view, a missing entry for either reason looks identical: the .npz just isn't there.
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(DriverNotFoundError):
        read_lap_telemetry(dest, 1, 99)


def test_read_lap_telemetry_corrupted_npz_raises_corrupted_telemetry_error(tmp_path):
    """A truncated/corrupt .npz entry (e.g. a crash mid-capture) must surface as a
    PngtError like every other malformed-data case, not an unstructured numpy/zipfile
    exception the caller (the web API route) has no except clause for."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def truncate_lap1_npz(name, data):
        if name != "drivers/01/lap_001.npz":
            return data
        return data[:len(data) // 2]

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=truncate_lap1_npz)

    with pytest.raises(CorruptedTelemetryError):
        read_lap_telemetry(patched, 1, 1)

# ----------------------------------------------------------------------------------------------------------------------
# Restricted drivers
# ----------------------------------------------------------------------------------------------------------------------

def test_restricted_driver_has_no_folder(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    with zipfile.ZipFile(dest) as zf:
        names = zf.namelist()
    assert not any(name.startswith("drivers/02/") for name in names)

    assert read_driver_laps(dest, 2) == []

# ----------------------------------------------------------------------------------------------------------------------
# Forward compatibility
# ----------------------------------------------------------------------------------------------------------------------

def test_unknown_sensor_key_tolerated_on_read(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    def patch_lap1_npz(name, data):
        if name != "drivers/01/lap_001.npz":
            return data
        with np.load(BytesIO(data)) as npz:
            arrays = {arr_name: npz[arr_name] for arr_name in npz.files}
        arrays["future_sensor"] = np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float32)
        buf = BytesIO()
        np.savez(buf, **arrays)
        return buf.getvalue()

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=patch_lap1_npz)

    telemetry = read_lap_telemetry(patched, 1, 1)
    assert "future_sensor" in telemetry
    np.testing.assert_allclose(telemetry["future_sensor"], [1.0, 2.0, 3.0, 4.0])


def test_older_file_fewer_sensors(tmp_path):
    sensors = [SensorConfig(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS)]
    drivers = sample_drivers()
    lap = CompletedLap(
        metadata=LapMetadata(
            lap_number=1, lap_time_ms=95000, valid=True, tyre_compound="Medium", tyre_laps=1,
            pit_in_lap=False, pit_out_lap=True, ers_harvest_limit_j=None,
        ),
        telemetry={"lap_distance": [0.0, 100.0], "widget_speed": [100.0, 150.0]},
    )
    driver_data = {1: DriverExportData(driver_index=1, completed_laps=[lap], in_progress_lap=None)}
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sensors, drivers, driver_data)

    telemetry = read_lap_telemetry(dest, 1, 1)
    assert set(telemetry.keys()) == {"lap_distance", "widget_speed"}


def test_older_file_without_ers_harvest_limit_reads_none(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def drop_harvest_limit(name, data):
        if name != "drivers/01/laps.json":
            return data
        obj = json.loads(data)
        for lap in obj["laps"]:
            del lap["ers_harvest_limit_j"]
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=drop_harvest_limit)

    assert [lap.ers_harvest_limit_j for lap in read_driver_laps(patched, 1)] == [None, None, None]


def test_unknown_json_field_tolerated(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    def add_future_field(name, data):
        if name not in ("session.json", "drivers.json", "drivers/01/laps.json"):
            return data
        obj = json.loads(data)
        obj["future_field"] = "surprise"
        return json.dumps(obj).encode("utf-8")

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=add_future_field)

    parsed = read_session(patched)
    assert parsed.session.session_name == session.session_name
    laps = read_driver_laps(patched, 1)
    assert len(laps) == 3

# ----------------------------------------------------------------------------------------------------------------------
# In-progress lap
# ----------------------------------------------------------------------------------------------------------------------

def test_in_progress_lap(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    with zipfile.ZipFile(dest) as zf:
        names = zf.namelist()
    assert "drivers/01/lap_003.npz" in names  # 2-digit driver folder, 3-digit lap padding

    laps = read_driver_laps(dest, 1)
    in_progress = next(lap for lap in laps if lap.lap_number == 3)
    assert in_progress.lap_time_ms is None
    assert in_progress.valid is False
    assert in_progress.num_points == 2
    assert in_progress.is_good is False  # default-good logic never applies to in-progress laps

# ----------------------------------------------------------------------------------------------------------------------
# Default-good-lap logic
# ----------------------------------------------------------------------------------------------------------------------

def test_default_good_lap_marks_fastest_valid_lap(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()  # lap1=95000, lap2=90000 (faster)
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    laps = {lap.lap_number: lap for lap in read_driver_laps(dest, 1)}
    assert laps[1].is_good is False
    assert laps[2].is_good is True
    assert laps[3].is_good is False  # in-progress, untouched


def test_default_good_lap_leaves_laps_unchanged_when_none_are_valid(tmp_path):
    # No valid lap to promote -- write_session() must not raise or pick an invalid one.
    session = sample_session()
    drivers = sample_drivers()
    lap1 = _lap(1, None, False, "Medium", 1, False, True, [0.0, 100.0], [100.0, 110.0], [1, 1], [20.0, 21.0])
    driver_data = {1: DriverExportData(driver_index=1, completed_laps=[lap1])}
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), drivers, driver_data)

    laps = read_driver_laps(dest, 1)
    assert laps[0].is_good is False

# ----------------------------------------------------------------------------------------------------------------------
# write_session validation errors
# ----------------------------------------------------------------------------------------------------------------------

def test_completed_lap_rejects_mismatched_telemetry_lengths():
    # Array-length agreement is CompletedLap's own invariant -- checked at construction,
    # not deferred to write_session().
    good_lap = sample_driver_data()[1].completed_laps[0]
    with pytest.raises(ValueError):
        dataclasses.replace(good_lap, telemetry={**good_lap.telemetry, "widget_speed": [1.0, 2.0]})


def test_write_session_rejects_unregistered_sensor_key(tmp_path):
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    bad_lap = dataclasses.replace(
        driver_data[1].completed_laps[0],
        telemetry={**driver_data[1].completed_laps[0].telemetry, "not_a_real_sensor": [1.0, 2.0, 3.0, 4.0]},
    )
    driver_data[1] = dataclasses.replace(driver_data[1], completed_laps=[bad_lap, driver_data[1].completed_laps[1]])

    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", session, sample_sensors(), drivers, driver_data)


def test_write_session_rejects_lap_missing_lap_distance(tmp_path):
    # num_points is derived from telemetry["lap_distance"] -- a lap without that key
    # must fail fast, not silently write num_points=0 and an npz missing the axis
    # the viewer needs to plot anything.
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    bad_lap = dataclasses.replace(
        driver_data[1].completed_laps[0],
        telemetry={k: v for k, v in driver_data[1].completed_laps[0].telemetry.items() if k != "lap_distance"},
    )
    driver_data[1] = dataclasses.replace(driver_data[1], completed_laps=[bad_lap, driver_data[1].completed_laps[1]])

    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", session, sample_sensors(), drivers, driver_data)


def test_sensor_config_rejects_invalid_type():
    # Sensor `type` IS validated -- unlike session_type/tyre_compound -- and that check is
    # SensorConfig's own invariant, enforced at construction rather than by write_session().
    with pytest.raises(ValueError):
        dataclasses.replace(sample_sensors()[0], type="continuous")  # str, not the enum


def test_write_session_rejects_duplicate_sensor_keys(tmp_path):
    # manifest.json's {key: {...}} dict would otherwise silently keep only the last of
    # a duplicate-keyed pair, discarding a sensor definition the caller expected written.
    dupe_sensors = sample_sensors() + [dataclasses.replace(sample_sensors()[0], label="Duplicate")]
    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", sample_session(), dupe_sensors,
                       sample_drivers(), sample_driver_data())


def test_write_session_rejects_driver_data_for_unknown_driver_index(tmp_path):
    # driver_data is the source of truth for which drivers are public -- an entry for a
    # driver_index that isn't even in `drivers` can't be reconciled into drivers.json.
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    driver_data[99] = DriverExportData(driver_index=99, completed_laps=[])

    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", sample_session(), sample_sensors(), drivers, driver_data)


def test_write_session_does_not_validate_session_type(tmp_path):
    # session_type is deliberately NOT a closed enum -- see writer.py's _validate_sensors
    # comment. Any string must round-trip untouched.
    session = dataclasses.replace(sample_session(), session_type="not_a_real_session_type")
    dest = write_session(tmp_path / "session.pngt", session, sample_sensors(), sample_drivers(), sample_driver_data())

    assert read_session(dest).session.session_type == "not_a_real_session_type"


def test_write_session_does_not_validate_tyre_compound(tmp_path):
    # tyre_compound is deliberately NOT a closed enum -- the format spec gives it as
    # illustrative examples, not an exhaustive list (unlike session_type/sensor type).
    # Any string must be accepted so this library stays free of sim-specific domain
    # knowledge.
    session = sample_session()
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    odd_metadata = dataclasses.replace(driver_data[1].completed_laps[0].metadata, tyre_compound="Hyperhard")
    odd_lap = dataclasses.replace(driver_data[1].completed_laps[0], metadata=odd_metadata)
    driver_data[1] = dataclasses.replace(driver_data[1], completed_laps=[odd_lap, driver_data[1].completed_laps[1]])

    dest = write_session(tmp_path / "session.pngt", session, sample_sensors(), drivers, driver_data)

    laps = {lap.lap_number: lap for lap in read_driver_laps(dest, 1)}
    assert laps[1].tyre_compound == "Hyperhard"


def test_is_telemetry_public_round_trips_as_bool(tmp_path):
    # is_telemetry_public is derived from driver_data key presence, not a caller-set
    # field -- confirm it round-trips correctly for both drivers.
    dest = write_session(tmp_path / "session.pngt", sample_session(), sample_sensors(),
                          sample_drivers(), sample_driver_data())

    parsed = read_session(dest)
    assert parsed.drivers[0].is_telemetry_public is True
    assert parsed.drivers[1].is_telemetry_public is False


def test_driver_export_data_rejects_in_progress_lap_with_lap_time():
    # Whether a lap is "in progress" is DriverExportData's own structure, so the
    # constraint that follows -- no final time, not valid -- is checked at construction.
    data = sample_driver_data()[1]
    bad_metadata = dataclasses.replace(data.in_progress_lap.metadata, lap_time_ms=1000)
    with pytest.raises(ValueError):
        dataclasses.replace(data, in_progress_lap=dataclasses.replace(data.in_progress_lap, metadata=bad_metadata))


def test_driver_export_data_rejects_in_progress_lap_marked_valid():
    data = sample_driver_data()[1]
    bad_metadata = dataclasses.replace(data.in_progress_lap.metadata, valid=True)
    with pytest.raises(ValueError):
        dataclasses.replace(data, in_progress_lap=dataclasses.replace(data.in_progress_lap, metadata=bad_metadata))

# ----------------------------------------------------------------------------------------------------------------------
# delete_laps
# ----------------------------------------------------------------------------------------------------------------------

def _two_driver_dataset():
    drivers = [
        DriverRecord(driver_index=1, name="Test Driver A", team="Nullteam",
                     car_number=44, nationality="GB", platform="Steam"),
        DriverRecord(driver_index=2, name="Test Driver C", team="Emptyteam",
                     car_number=7, nationality=None, platform=None),
    ]
    d1_lap1 = _lap(1, 100000, True, "Medium", 1, False, True, [0.0, 100.0], [100.0, 110.0], [1, 1], [20.0, 21.0])
    d1_lap2 = _lap(2, 92000, True, "Soft", 1, False, False, [0.0, 100.0], [120.0, 130.0], [1, 1], [22.0, 23.0])
    d2_lap1 = _lap(1, 91000, True, "Soft", 1, False, True, [0.0, 100.0], [125.0, 135.0], [1, 1], [24.0, 25.0])
    driver_data = {
        1: DriverExportData(driver_index=1, completed_laps=[d1_lap1, d1_lap2]),
        2: DriverExportData(driver_index=2, completed_laps=[d2_lap1]),
    }
    return sample_session(), sample_sensors(), drivers, driver_data


def test_delete_laps_removes_specified_lap(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    result = delete_laps(dest, 1, [1])

    assert result.driver_index == 1
    assert result.deleted_lap_numbers == [1]
    assert result.driver_folder_removed is False

    laps = read_driver_laps(dest, 1)
    assert [lap.lap_number for lap in laps] == [2]
    with zipfile.ZipFile(dest) as zf:
        assert "drivers/01/lap_001.npz" not in zf.namelist()
        assert "drivers/01/lap_002.npz" in zf.namelist()


def test_delete_laps_removes_driver_folder_and_recomputes_session_best(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    # driver 2's only lap (91000) is the global best; deleting it should promote driver 1's 92000 lap
    result = delete_laps(dest, 2, [1])

    assert result.driver_folder_removed is True
    assert result.new_session_best == SessionBest(driver_index=1, lap_number=2, lap_time_ms=92000)
    assert result.new_laps_count == 2  # driver 1's remaining 2 laps, driver 2 has none left

    assert read_driver_laps(dest, 2) == []
    with zipfile.ZipFile(dest) as zf:
        assert not any(name.startswith("drivers/02/") for name in zf.namelist())

    parsed = read_session(dest)
    assert parsed.session.laps_count == 2
    assert parsed.session.session_best == SessionBest(driver_index=1, lap_number=2, lap_time_ms=92000)
    # drivers.json entry for driver 2 is unchanged even though their folder is gone
    assert any(d.driver_index == 2 for d in parsed.drivers)


def test_delete_laps_does_not_promote_new_good_lap(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    # driver 1's fastest lap (2, 92000) was auto-marked good by write_session
    assert {lap.lap_number: lap.is_good for lap in read_driver_laps(dest, 1)} == {1: False, 2: True}

    delete_laps(dest, 1, [2])  # delete the good lap

    laps = read_driver_laps(dest, 1)
    assert [lap.lap_number for lap in laps] == [1]
    assert laps[0].is_good is False  # not auto-promoted


def test_delete_laps_raises_for_empty_lap_numbers(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(ValueError):
        delete_laps(dest, 1, [])


def test_delete_laps_raises_for_unknown_lap_number(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(ValueError):
        delete_laps(dest, 1, [99])


def test_delete_laps_raises_for_unknown_driver(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(DriverNotFoundError):
        delete_laps(dest, 55, [1])


def test_delete_laps_skips_restricted_driver_during_recompute(tmp_path):
    # recompute_totals() must skip drivers with no drivers/{idx}/ folder at all, not
    # treat that as a malformed/missing laps.json.
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    result = delete_laps(dest, 1, [1])

    assert result.new_laps_count == 2  # driver 1's remaining laps only; driver 2 contributes nothing

# ----------------------------------------------------------------------------------------------------------------------
# mark_lap_good
# ----------------------------------------------------------------------------------------------------------------------

def test_mark_lap_good_marks_previously_not_good_lap(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert {lap.lap_number: lap.is_good for lap in read_driver_laps(dest, 1)} == {1: False, 2: True, 3: False}

    result = mark_lap_good(dest, 1, 1)

    assert result == type(result)(driver_index=1, lap_number=1, already_good=False)
    laps = {lap.lap_number: lap.is_good for lap in read_driver_laps(dest, 1)}
    assert laps[1] is True
    assert laps[2] is True  # untouched


def test_mark_lap_good_is_noop_if_already_good(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    before = dest.read_bytes()

    result = mark_lap_good(dest, 1, 2)  # already the auto-marked good lap

    assert result.already_good is True
    assert dest.read_bytes() == before  # file untouched


def test_mark_lap_good_raises_for_unknown_lap(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(ValueError):
        mark_lap_good(dest, 1, 99)


def test_mark_lap_good_raises_for_unknown_driver(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(DriverNotFoundError):
        mark_lap_good(dest, 55, 1)

# ----------------------------------------------------------------------------------------------------------------------
# rename_session
# ----------------------------------------------------------------------------------------------------------------------

def test_rename_session_updates_name_only(tmp_path):
    session = sample_session()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sample_sensors(), sample_drivers(), sample_driver_data())

    rename_session(dest, "Renamed Session")

    parsed = read_session(dest)
    assert parsed.session.session_name == "Renamed Session"
    assert parsed.session.session_uid == session.session_uid
    assert parsed.session.track == session.track
    assert [d.driver_index for d in parsed.drivers] == [1, 2]


def test_rename_session_missing_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "session.json")

    with pytest.raises(MalformedSessionError):
        rename_session(stripped, "New Name")


def test_rename_session_malformed_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_session(name, data):
        return b"not valid json {" if name == "session.json" else data

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_session)

    with pytest.raises(MalformedSessionError):
        rename_session(patched, "New Name")


# ----------------------------------------------------------------------------------------------------------------------
# Session data section (unified save)
# ----------------------------------------------------------------------------------------------------------------------

SESSION_DATA = SessionDataEntry("Test_Race_2026_10_28_12_00_00.json", b'{"a":1}')
DEFAULT_PATHS = {
    "session": "session.json", "sensor_manifest": "manifest.json",
    "drivers": "drivers.json", "drivers_dir": "drivers",
}


def _header(path):
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("header.json"))


def test_lap_only_header_lists_null_session_data(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert _header(dest) == {
        "format": "pngt", "version": 1,
        "contents": {"lap_telemetry": DEFAULT_PATHS, "session_data": None},
    }


def test_write_session_with_session_data_lists_both_sections(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  session_data=SESSION_DATA)

    assert _header(dest) == {
        "format": "pngt", "version": 1,
        "contents": {
            "lap_telemetry": DEFAULT_PATHS,
            "session_data": {"path": SESSION_DATA.entry_name},
        },
    }
    with zipfile.ZipFile(dest) as zf:
        assert zf.read(SESSION_DATA.entry_name) == SESSION_DATA.payload
    # Existing readers open it exactly as before
    assert read_session(dest).session.session_uid == sample_session().session_uid


def test_session_data_only_container_has_two_entries(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session_data_only(dest, SESSION_DATA)

    with zipfile.ZipFile(dest) as zf:
        assert set(zf.namelist()) == {"header.json", SESSION_DATA.entry_name}
        assert zf.read(SESSION_DATA.entry_name) == SESSION_DATA.payload
    assert _header(dest)["contents"] == {
        "lap_telemetry": None,
        "session_data": {"path": SESSION_DATA.entry_name},
    }


@pytest.mark.parametrize("name", ["", ".", "..", "a/b.json", "/abs.json", "../up.json", "a\\b.json"])
def test_session_data_entry_rejects_bad_file_names(name):
    with pytest.raises(ValueError):
        SessionDataEntry(name, b"{}")


def test_write_container_both_sections(tmp_path):
    dest = tmp_path / "session.pngt"
    args = (dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    write_container(dest, args, SESSION_DATA)

    assert _header(dest)["contents"]["lap_telemetry"] == DEFAULT_PATHS
    assert _header(dest)["contents"]["session_data"] == {"path": SESSION_DATA.entry_name}


def test_write_container_session_data_only(tmp_path):
    dest = tmp_path / "session.pngt"
    write_container(dest, None, SESSION_DATA)

    assert _header(dest)["contents"]["lap_telemetry"] is None
    assert _header(dest)["contents"]["session_data"] == {"path": SESSION_DATA.entry_name}


def test_write_container_lap_telemetry_only(tmp_path):
    dest = tmp_path / "session.pngt"
    args = (dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    write_container(dest, args, None)

    assert _header(dest)["contents"]["session_data"] is None
    assert read_session(dest).drivers


def test_write_container_rejects_nothing_to_write(tmp_path):
    with pytest.raises(ValueError):
        write_container(tmp_path / "session.pngt", None, None)


def test_write_container_args_survive_pickling(tmp_path):
    # run_in_process() sends these to a worker process, so they must pickle and still write
    import pickle
    dest = tmp_path / "session.pngt"
    args = (dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    sent = pickle.loads(pickle.dumps((dest, args, SESSION_DATA)))
    write_container(*sent)

    assert _header(dest)["contents"]["session_data"] == {"path": SESSION_DATA.entry_name}
    assert read_session(dest).drivers


# ----------------------------------------------------------------------------------------------------------------------
# Section-aware reads
# ----------------------------------------------------------------------------------------------------------------------

def _session_data_only(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session_data_only(dest, SESSION_DATA)
    return dest


def _both_sections(tmp_path):
    dest = tmp_path / "both.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  session_data=SESSION_DATA)
    return dest


def test_read_contents_lap_telemetry_only(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert read_contents(dest) == PngtContents(has_lap_telemetry=True, session_data_entry=None)


def test_read_contents_session_data_only(tmp_path):
    assert read_contents(_session_data_only(tmp_path)) == PngtContents(
        has_lap_telemetry=False, session_data_entry=SESSION_DATA.entry_name)


def test_read_contents_both_sections(tmp_path):
    assert read_contents(_both_sections(tmp_path)) == PngtContents(
        has_lap_telemetry=True, session_data_entry=SESSION_DATA.entry_name)


def test_read_contents_header_without_contents_is_lap_telemetry_only(tmp_path):
    src = tmp_path / "session.pngt"
    write_session(src, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    old = tmp_path / "old.pngt"
    _rebuild_zip(src, old, lambda n, d: json.dumps({"format": "pngt", "version": 1}).encode()
                 if n == "header.json" else d)

    assert read_contents(old) == PngtContents(has_lap_telemetry=True, session_data_entry=None)
    assert read_session(old).drivers


@pytest.mark.parametrize("contents", ["nope", {"session_data": {}}, {"session_data": {"path": 3}}, {"session_data": "nope"}])
def test_read_contents_rejects_bad_contents(tmp_path, contents):
    src = _session_data_only(tmp_path)
    bad = tmp_path / "bad.pngt"
    _rebuild_zip(src, bad, lambda n, d: json.dumps({"format": "pngt", "version": 1, "contents": contents}).encode()
                 if n == "header.json" else d)

    with pytest.raises(InvalidHeaderError):
        read_contents(bad)


def test_read_session_data_returns_payload(tmp_path):
    assert read_session_data(_session_data_only(tmp_path)) == {"a": 1}
    assert read_session_data(_both_sections(tmp_path)) == {"a": 1}


def test_read_session_data_without_section_raises(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(SectionNotPresentError) as exc:
        read_session_data(dest)
    assert exc.value.section == "session_data"


def test_read_session_data_missing_entry_raises_malformed(tmp_path):
    src = _session_data_only(tmp_path)
    broken = tmp_path / "broken.pngt"
    _strip_entry(src, broken, SESSION_DATA.entry_name)

    with pytest.raises(MalformedSessionError):
        read_session_data(broken)


@pytest.mark.parametrize("payload", [b"not json", b"[1, 2]"])
def test_read_session_data_rejects_non_object_json(tmp_path, payload):
    dest = tmp_path / "session.pngt"
    write_session_data_only(dest, SessionDataEntry("s.json", payload))

    with pytest.raises(MalformedSessionError):
        read_session_data(dest)


def test_lap_reads_on_session_data_only_file_raise_section_not_present(tmp_path):
    dest = _session_data_only(tmp_path)

    for call in (lambda: read_session(dest), lambda: read_driver_laps(dest, 1),
                 lambda: read_lap_telemetry(dest, 1, 1)):
        with pytest.raises(SectionNotPresentError) as exc:
            call()
        assert exc.value.section == "lap_telemetry"


def test_mutations_on_session_data_only_file_raise_section_not_present(tmp_path):
    dest = _session_data_only(tmp_path)
    before = dest.read_bytes()

    for call in (lambda: delete_laps(dest, 1, [1]), lambda: mark_lap_good(dest, 1, 1),
                 lambda: rename_session(dest, "New")):
        with pytest.raises(SectionNotPresentError):
            call()
    assert dest.read_bytes() == before


def test_rename_session_keeps_session_data(tmp_path):
    dest = _both_sections(tmp_path)
    rename_session(dest, "Renamed")

    assert read_session(dest).session.session_name == "Renamed"
    assert read_session_data(dest) == {"a": 1}
    assert read_contents(dest).session_data_entry == SESSION_DATA.entry_name


# ----------------------------------------------------------------------------------------------------------------------
# Lap coverage, completeness verdict, raw npz bytes
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("Lap coverage")
def test_measure_lap_coverage_ignores_pre_line_and_non_finite():
    cov = measure_lap_coverage([-20.0, float("nan"), 2.0, 10.0, 25.0, 25.0, 60.0])
    assert (cov.start_distance_m, cov.end_distance_m, cov.max_gap_m) == (2.0, 60.0, 35.0)


@allure.story("Lap coverage")
@allure.title("A gap after a rewind is measured from the furthest point reached")
def test_measure_lap_coverage_measures_gaps_from_the_furthest_point_reached():
    """A float32 lap, as the recorder exports it: 0, 10 and 20 m, a rewind to 5 m, then 60 m.

    Expected: the largest gap is 40 m, from 20 m (the furthest point reached) to 60 m, not 55 m from the 5 m
    sample."""
    cov = measure_lap_coverage(np.array([0.0, 10.0, 20.0, 5.0, 60.0], dtype=np.float32))
    assert (cov.start_distance_m, cov.end_distance_m, cov.max_gap_m) == (0.0, 60.0, 40.0)


@allure.story("Lap coverage")
def test_measure_lap_coverage_nothing_past_the_line():
    assert measure_lap_coverage([-5.0, -1.0]) == LapCoverage(None, None, None)
    assert measure_lap_coverage([]) == LapCoverage(None, None, None)


_COMPLETENESS_CASES = Path(__file__).parent.parent / "apps/external/f1-save-viewer/tests/fixtures/lap-completeness-cases.json"

@pytest.mark.skipif(not _COMPLETENESS_CASES.exists(), reason="f1-save-viewer submodule not checked out")
def test_judge_lap_coverage_matches_the_viewer_cases():
    for case in json.loads(_COMPLETENESS_CASES.read_text(encoding="utf-8"))["cases"]:
        cov = LapCoverage(case["start"], case["end"], case["gap"])
        verdict = judge_lap_coverage(case["lapTimeMs"], cov, case["trackLengthM"])
        assert (verdict.complete, verdict.reason) == (case["complete"], case["reason"]), case


def test_write_persists_coverage_and_old_files_read_as_none(tmp_path):
    path = tmp_path / "s.pngt"
    write_session(path, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    laps = {lap.lap_number: lap for lap in read_driver_laps(path, 1)}
    assert (laps[1].start_distance_m, laps[1].end_distance_m, laps[1].max_gap_m) == (0.0, 300.0, 100.0)

    stripped = tmp_path / "old.pngt"

    def _drop(name, data):
        if not name.endswith("laps.json"):
            return data
        doc = json.loads(data)
        for lap in doc["laps"]:
            for key in ("start_distance_m", "end_distance_m", "max_gap_m"):
                lap.pop(key)
        return json.dumps(doc).encode()

    _rebuild_zip(path, stripped, _drop)
    old = read_driver_laps(stripped, 1)[0]
    assert (old.start_distance_m, old.end_distance_m, old.max_gap_m) == (None, None, None)


def test_track_length_round_trips_and_defaults_to_none(tmp_path):
    path = tmp_path / "s.pngt"
    write_session(path, dataclasses.replace(sample_session(), track_length_m=4381), sample_sensors(),
                  sample_drivers(), sample_driver_data())
    assert read_session(path).session.track_length_m == 4381

    write_session(path, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert read_session(path).session.track_length_m is None


def test_session_and_lap_facts_round_trip_and_default_to_none(tmp_path):
    path = tmp_path / "s.pngt"
    session = dataclasses.replace(sample_session(), player_index=21, sector_starts_m=(1897.5, 3726.9),
                                  ers_max_capacity_j=4_000_000.0)
    data = sample_driver_data()
    lap = data[1].completed_laps[0]
    data[1].completed_laps[0] = dataclasses.replace(
        lap, metadata=dataclasses.replace(lap.metadata, sector_ends_ms=(35769, 68306)))
    write_session(path, session, sample_sensors(), sample_drivers(), data)

    read = read_session(path).session
    assert (read.player_index, read.sector_starts_m, read.ers_max_capacity_j) == (
        21, (1897.5, 3726.9), 4_000_000.0)
    laps = read_driver_laps(path, 1)
    assert laps[0].sector_ends_ms == (35769, 68306)
    assert laps[1].sector_ends_ms is None

    write_session(path, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    bare = read_session(path).session
    assert (bare.player_index, bare.sector_starts_m, bare.ers_max_capacity_j) == (None,) * 3


def test_read_lap_npz_bytes_matches_stored_arrays(tmp_path):
    path = tmp_path / "s.pngt"
    write_session(path, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    raw = read_lap_npz_bytes(path, 1, 2)
    with np.load(BytesIO(raw)) as npz:
        assert npz["lap_distance"].tolist() == [0.0, 150.0, 300.0]
    with pytest.raises(DriverNotFoundError):
        read_lap_npz_bytes(path, 1, 99)


@allure.story("Manifest and lap metadata")
@allure.title("A lap's valid flag is written as a bool (valid={valid})")
@pytest.mark.parametrize("valid", [0, 1])
def test_valid_is_written_as_a_bool(tmp_path, valid):
    """A lap whose valid flag arrives as an int is written to .pngt.

    Expected: laps.json holds a JSON bool."""
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=95000, valid=valid, tyre_compound="Medium", tyre_laps=1,
                             pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry={"lap_distance": [0.0, 100.0], "lap_time_ms": [0.0, 1000.0]},
    )
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), [], sample_drivers(),
                  {1: DriverExportData(driver_index=1, completed_laps=[lap], in_progress_lap=None)})

    with zipfile.ZipFile(dest) as zf:
        written = json.loads(zf.read("drivers/01/laps.json"))["laps"][0]["valid"]
    assert written is bool(valid)
