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
import importlib.util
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

from lib.pngt import (DEFAULT_ENCODING, MANDATORY_TELEMETRY_ENCODINGS,
                      SensorEncoding, read_manifest,
                      CompletedLap, CorruptedTelemetryError,
                      DriverExportData, DriverNotFoundError, DriverRecord,
                      InvalidHeaderError, InvalidManifestError, LapMetadata, LapNotFoundError, LapRow,
                      MalformedSessionError, NotAZipFileError, Contents,
                      SectionNotPresentError, Sensor, SensorType,
                      SessionBest, SessionDataEntry, SessionLaps, SessionMetadata,
                      EnvironmentTelemetryData, Track, UnsupportedFormatError,
                      UnsupportedVersionError, LapCoverage, delete_laps,
                      judge_lap_coverage, lap_rows, mark_lap_good, measure_lap_coverage,
                      read_contents, read_driver_laps,
                      read_lap_telemetry, read_session, read_session_data,
                      rename_session, write_container, write_session,
                      write_session_data_only)
import lib.pngt
from lib.pngt import public as pngt_public
from lib.pngt.dto import INT32_MAX

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature(".pngt file format")]

# ----------------------------------------------------------------------------------------------------------------------
# Fixtures
#
# Deliberately made-up, non-F1 sensor/driver/track names ("widget_speed", "gizmo.left.temp",
# "Test Driver A"/"Nullteam", "fakecircuit") rather than real F1 terms. This is a structural
# proof that lib/pngt carries zero embedded F1 domain knowledge -- using real sensor keys
# here could make a future reader mistake this for hardcoded F1 awareness, which it deliberately
# lacks: write_session() serializes whatever Sensor list it's given.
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
        track=Track(id=999, name="Fake Circuit"),
    )


def sample_sensors():
    return [
        Sensor(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS,
                     encoding=SensorEncoding(scale=0.01, order=1)),
        Sensor(key="gizmo_state", label="Gizmo State", unit="", type=SensorType.DISCRETE,
                     encoding=SensorEncoding(scale=1, order=0)),
        Sensor(key="gizmo.left.temp", label="Gizmo Left Temp", unit="C", type=SensorType.CONTINUOUS,
                     encoding=SensorEncoding(scale=0.1, order=2)),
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
            "lap_time_ms": [i * 17.0 for i in range(len(distances))],
            "frame_id": list(range(5000, 5000 + len(distances))),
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


SAMPLE_DIR = Path(__file__).resolve().parent / "pngt_sample_data"


def _sample_copy(case, dest):
    """A writable copy of a sample file. The v1 and v2 ones stand in for older files, which the library no longer
    writes."""
    dest.write_bytes((SAMPLE_DIR / f"{case}.pngt").read_bytes())
    return dest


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

@allure.story("Round trip")
@allure.title("Everything written reads back")
def test_round_trip(tmp_path):
    """Write a two-driver session (one restricted) with two completed laps and an in-progress lap, then read
    the session, drivers, sensors, laps and telemetry back.

    Expected: every value written comes back, NaN, frame_id, the sensors' encodings and the pit flags included."""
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
    assert parsed.session.laps == SessionLaps(  # driver 1's 2 completed + 1 in-progress lap; driver 2 has none
        count=3, session_best=SessionBest(driver_index=1, lap_number=2, lap_time_ms=90000))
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
    assert [(lap.pit_in_lap, lap.pit_out_lap) for lap in laps] == [(False, True), (False, False), (False, False)]

    telemetry1 = read_lap_telemetry(dest, 1, 1)
    assert set(telemetry1.keys()) == {"lap_distance", "lap_time_ms", "frame_id", "widget_speed", "gizmo_state",
                                      "gizmo.left.temp"}
    assert telemetry1["frame_id"].tolist() == [5000, 5001, 5002, 5003]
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

@allure.story("header.json validation")
def test_rejects_non_zip_file(tmp_path):
    dest = tmp_path / "bad.pngt"
    dest.write_bytes(b"not a zip file at all")
    with pytest.raises(NotAZipFileError):
        read_session(dest)


@allure.story("header.json validation")
def test_rejects_truncated_zip_with_valid_magic(tmp_path):
    # Magic bytes alone aren't enough -- a corrupt/truncated archive past the header
    # must still come back as NotAZipFileError, not a raw zipfile.BadZipFile.
    dest = tmp_path / "truncated.pngt"
    dest.write_bytes(b"PK\x03\x04" + b"\x00" * 20)
    with pytest.raises(NotAZipFileError):
        read_session(dest)


@allure.story("header.json validation")
def test_rejects_wrong_format(tmp_path):
    dest = tmp_path / "wrong_format.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "other", "version": 1}))
    with pytest.raises(UnsupportedFormatError):
        read_session(dest)


@allure.story("header.json validation")
@allure.title("A header version this reader doesn't know is rejected (version {version})")
@pytest.mark.parametrize("version", [0, 4, True, "2"])
def test_rejects_wrong_version(tmp_path, version):
    """A header naming a version outside 1 to 3 (a future one, a bool, a string) is read.

    Expected: UnsupportedVersionError before anything else is parsed."""
    dest = tmp_path / "wrong_version.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "pngt", "version": version}))
    with pytest.raises(UnsupportedVersionError):
        read_session(dest)


@allure.story("header.json validation")
def test_rejects_missing_header_keys(tmp_path):
    dest = tmp_path / "no_keys.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", json.dumps({"format": "pngt"}))
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


@allure.story("header.json validation")
def test_rejects_missing_header_entry(tmp_path):
    # A well-formed ZIP that simply has no header.json member at all.
    dest = tmp_path / "no_header.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"sensors": {}}))
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


@allure.story("header.json validation")
def test_rejects_malformed_header_json(tmp_path):
    dest = tmp_path / "malformed_header.pngt"
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("header.json", b"not valid json {")
    with pytest.raises(InvalidHeaderError):
        read_session(dest)


@allure.story("header.json validation")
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

@allure.story("manifest.json validation")
@allure.title("The manifest's sensors and encodings read back")
def test_read_session_returns_sensor_registry(tmp_path):
    """Write sensors with non-default encodings, then read the manifest back through read_session() and
    read_manifest().

    Expected: the sensors as written, encodings included, and the encodings of the three mandatory columns."""
    sensors = sample_sensors()
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sensors, sample_drivers(), sample_driver_data())

    assert read_session(dest).sensors == sensors
    manifest = read_manifest(dest)
    assert (manifest.version, manifest.sensors) == (3, {sensor.key: sensor for sensor in sensors})
    assert manifest.mandatory_encodings == MANDATORY_TELEMETRY_ENCODINGS
    assert list(manifest.mandatory_encodings) == ["lap_distance", "lap_time_ms", "frame_id"]


@allure.story("manifest.json validation")
@allure.title("A version {version} file's manifest has no frame_id")
@pytest.mark.parametrize("version", [1, 2])
def test_older_manifest_has_no_frame_id(version):
    """Read the manifest of a version 1 and a version 2 sample file.

    Expected: the mandatory columns are lap_distance and lap_time_ms only. Version 1 reads DEFAULT_ENCODING for
    them and for every sensor; version 2 reads the encodings the file holds."""
    manifest = read_manifest(SAMPLE_DIR / f"same_lap_v{version}.pngt")
    assert manifest.version == version
    assert manifest.mandatory_encodings == {
        key: DEFAULT_ENCODING if version == 1 else MANDATORY_TELEMETRY_ENCODINGS[key]
        for key in ("lap_distance", "lap_time_ms")}
    assert {sensor.encoding == DEFAULT_ENCODING for sensor in manifest.sensors.values()} == (
        {True} if version == 1 else {True, False})


@allure.story("manifest.json validation")
def test_manifest_missing_raises_invalid_manifest_error(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "manifest.json")

    with pytest.raises(InvalidManifestError):
        read_session(stripped)


@allure.story("manifest.json validation")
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


@allure.story("manifest.json validation")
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


@allure.story("manifest.json validation")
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

@allure.story("Malformed input")
def test_read_session_missing_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "session.json")

    with pytest.raises(MalformedSessionError):
        read_session(stripped)


@allure.story("Malformed input")
def test_read_session_malformed_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_session(name, data):
        return b"not valid json {" if name == "session.json" else data

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_session)

    with pytest.raises(MalformedSessionError):
        read_session(patched)


@allure.story("Malformed input")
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


@allure.story("Malformed input")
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


@allure.story("Malformed input")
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


@allure.story("Malformed input")
@allure.title("A lap the file doesn't hold raises LapNotFoundError with the stored laps")
def test_read_lap_telemetry_missing_lap_raises_lap_not_found(tmp_path):
    """Read lap 99 of a driver whose file holds laps 1 to 3.

    Expected: LapNotFoundError naming the driver and lap, with the stored lap numbers."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(LapNotFoundError) as exc:
        read_lap_telemetry(dest, 1, 99)
    assert (exc.value.driver_index, exc.value.lap, exc.value.available) == (1, 99, [1, 2, 3])


@allure.story("Malformed input")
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

@allure.story("Restricted drivers")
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

@allure.story("Lap decoding")
@allure.title("A lap array the manifest doesn't list is rejected")
def test_lap_array_without_manifest_entry_raises(tmp_path):
    """Add a `future_sensor` array to lap 1's .npz that manifest.json doesn't list, then read the lap.

    Expected: CorruptedTelemetryError naming it."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def patch_lap1_npz(name, data):
        if name != "drivers/01/lap_001.npz":
            return data
        with np.load(BytesIO(data)) as npz:
            arrays = {arr_name: npz[arr_name] for arr_name in npz.files}
        arrays["future_sensor"] = np.array([1, 2, 3, 4], dtype="<i2")
        buf = BytesIO()
        np.savez(buf, **arrays)
        return buf.getvalue()

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=patch_lap1_npz)

    with pytest.raises(CorruptedTelemetryError, match="future_sensor"):
        read_lap_telemetry(patched, 1, 1)


@allure.story("Lap keys")
@allure.title("A lap holds exactly the manifest's sensors plus lap_distance, lap_time_ms and frame_id")
def test_lap_keys_are_manifest_sensors_and_mandatory(tmp_path):
    """Write a file whose manifest lists one sensor, widget_speed, and read its one lap back.

    Expected: the lap's arrays are lap_distance, lap_time_ms, frame_id and widget_speed, nothing else."""
    sensors = [Sensor(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS,
                      encoding=SensorEncoding(scale=0.01, order=1))]
    drivers = sample_drivers()
    lap = CompletedLap(
        metadata=LapMetadata(
            lap_number=1, lap_time_ms=95000, valid=True, tyre_compound="Medium", tyre_laps=1,
            pit_in_lap=False, pit_out_lap=True, ers_harvest_limit_j=None,
        ),
        telemetry={"lap_distance": [0.0, 100.0], "lap_time_ms": [0.0, 17.0], "frame_id": [0, 1],
                   "widget_speed": [100.0, 150.0]},
    )
    driver_data = {1: DriverExportData(driver_index=1, completed_laps=[lap], in_progress_lap=None)}
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sensors, drivers, driver_data)

    telemetry = read_lap_telemetry(dest, 1, 1)
    assert set(telemetry.keys()) == {"lap_distance", "lap_time_ms", "frame_id", "widget_speed"}


@allure.story("Forward compatibility")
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


@allure.story("Forward compatibility")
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

@allure.story("In-progress lap")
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

@allure.story("Default good lap")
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


@allure.story("Default good lap")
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

@allure.story("Write validation")
def test_completed_lap_rejects_mismatched_telemetry_lengths():
    # Array-length agreement is CompletedLap's own invariant -- checked at construction,
    # not deferred to write_session().
    good_lap = sample_driver_data()[1].completed_laps[0]
    with pytest.raises(ValueError):
        dataclasses.replace(good_lap, telemetry={**good_lap.telemetry, "widget_speed": [1.0, 2.0]})


@allure.story("Write validation")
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


@allure.story("Write validation")
@allure.title("write_session() rejects a lap without the {key} array")
@pytest.mark.parametrize("key", ["widget_speed", "gizmo.left.temp", "lap_time_ms", "frame_id"])
def test_write_session_rejects_lap_missing_a_key(tmp_path, key):
    """Write a session whose first lap lacks one array: a registered sensor, lap_time_ms or frame_id.

    Expected: ValueError naming the key, and no file, since readers rely on every lap holding every sensor."""
    driver_data = sample_driver_data()
    good_lap = driver_data[1].completed_laps[0]
    bad_lap = dataclasses.replace(good_lap, telemetry={k: v for k, v in good_lap.telemetry.items() if k != key})
    driver_data[1] = dataclasses.replace(driver_data[1], completed_laps=[bad_lap, *driver_data[1].completed_laps[1:]])
    dest = tmp_path / "session.pngt"

    with pytest.raises(ValueError, match=key):
        write_session(dest, sample_session(), sample_sensors(), sample_drivers(), driver_data)
    assert not dest.exists()


@allure.story("Write validation")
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


@allure.story("Write validation")
@allure.title("A Sensor whose {field} is a plain value fails its dev-time assert")
@pytest.mark.parametrize("field", ["type", "encoding"])
def test_sensor_config_asserts_field_types(field):
    """Build a Sensor with type as the string "continuous" instead of the enum, or encoding as a dict
    instead of a SensorEncoding: a coding mistake, since file data is parsed into both before construction.

    Expected: AssertionError at construction."""
    value = {"type": "continuous", "encoding": {"scale": 1, "order": 0}}[field]
    with pytest.raises(AssertionError):
        dataclasses.replace(sample_sensors()[0], **{field: value})


@allure.story("Write validation")
def test_write_session_rejects_duplicate_sensor_keys(tmp_path):
    # manifest.json's {key: {...}} dict would otherwise silently keep only the last of
    # a duplicate-keyed pair, discarding a sensor definition the caller expected written.
    dupe_sensors = sample_sensors() + [dataclasses.replace(sample_sensors()[0], label="Duplicate")]
    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", sample_session(), dupe_sensors,
                       sample_drivers(), sample_driver_data())


@allure.story("Write validation")
def test_write_session_rejects_driver_data_for_unknown_driver_index(tmp_path):
    # driver_data is the source of truth for which drivers are public -- an entry for a
    # driver_index that isn't even in `drivers` can't be reconciled into drivers.json.
    drivers = sample_drivers()
    driver_data = sample_driver_data()
    driver_data[99] = DriverExportData(driver_index=99, completed_laps=[])

    with pytest.raises(ValueError):
        write_session(tmp_path / "session.pngt", sample_session(), sample_sensors(), drivers, driver_data)


@allure.story("Write validation")
def test_write_session_does_not_validate_session_type(tmp_path):
    # session_type is deliberately NOT a closed enum -- see writer.py's _validate_sensors
    # comment. Any string must round-trip untouched.
    session = dataclasses.replace(sample_session(), session_type="not_a_real_session_type")
    dest = write_session(tmp_path / "session.pngt", session, sample_sensors(), sample_drivers(), sample_driver_data())

    assert read_session(dest).session.session_type == "not_a_real_session_type"


@allure.story("Write validation")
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


@allure.story("Write validation")
def test_is_telemetry_public_round_trips_as_bool(tmp_path):
    # is_telemetry_public is derived from driver_data key presence, not a caller-set
    # field -- confirm it round-trips correctly for both drivers.
    dest = write_session(tmp_path / "session.pngt", sample_session(), sample_sensors(),
                          sample_drivers(), sample_driver_data())

    parsed = read_session(dest)
    assert parsed.drivers[0].is_telemetry_public is True
    assert parsed.drivers[1].is_telemetry_public is False


@allure.story("Write validation")
def test_driver_export_data_rejects_in_progress_lap_with_lap_time():
    # Whether a lap is "in progress" is DriverExportData's own structure, so the
    # constraint that follows -- no final time, not valid -- is checked at construction.
    data = sample_driver_data()[1]
    bad_metadata = dataclasses.replace(data.in_progress_lap.metadata, lap_time_ms=1000)
    with pytest.raises(ValueError):
        dataclasses.replace(data, in_progress_lap=dataclasses.replace(data.in_progress_lap, metadata=bad_metadata))


@allure.story("Write validation")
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


@allure.story("delete_laps")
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


@allure.story("delete_laps")
@allure.title("Deleting a driver's last lap removes their folder and recomputes the session's laps")
def test_delete_laps_removes_driver_folder_and_recomputes_session_best(tmp_path):
    """Delete driver 2's only lap, which is the session best, then delete from a driver the file doesn't list.

    Expected: driver 2's folder is gone, the result and session.json both give 2 laps with driver 1's 92 s lap
    as the session best, and the unknown driver raises DriverNotFoundError."""
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    # driver 2's only lap (91000) is the global best; deleting it should promote driver 1's 92000 lap
    result = delete_laps(dest, 2, [1])

    assert result.driver_folder_removed is True
    expected = SessionLaps(count=2, session_best=SessionBest(driver_index=1, lap_number=2, lap_time_ms=92000))
    assert result.laps == expected  # driver 1's remaining 2 laps, driver 2 has none left

    assert read_driver_laps(dest, 2) == []
    with zipfile.ZipFile(dest) as zf:
        assert not any(name.startswith("drivers/02/") for name in zf.namelist())

    parsed = read_session(dest)
    assert parsed.session.laps == expected
    # drivers.json entry for driver 2 is unchanged even though their folder is gone
    assert any(d.driver_index == 2 for d in parsed.drivers)


@allure.story("delete_laps")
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


@allure.story("delete_laps")
def test_delete_laps_raises_for_empty_lap_numbers(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(ValueError):
        delete_laps(dest, 1, [])


@allure.story("delete_laps")
def test_delete_laps_raises_for_unknown_lap_number(tmp_path):
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(ValueError):
        delete_laps(dest, 1, [99])


@allure.story("delete_laps")
@allure.title("delete_laps() raises DriverNotFoundError for a driver with no folder")
def test_delete_laps_raises_for_unknown_driver(tmp_path):
    """Delete a lap of driver 55 from a file with drivers 1 and 2, both with laps.

    Expected: DriverNotFoundError for driver 55, with drivers 1 and 2 available."""
    session, sensors, drivers, driver_data = _two_driver_dataset()
    dest = tmp_path / "session.pngt"
    write_session(dest, session, sensors, drivers, driver_data)

    with pytest.raises(DriverNotFoundError) as exc:
        delete_laps(dest, 55, [1])
    assert (exc.value.driver_index, exc.value.available) == (55, [1, 2])


@allure.story("delete_laps")
@allure.title("Recounting laps after a delete skips a restricted driver")
def test_delete_laps_skips_restricted_driver_during_recompute(tmp_path):
    """Delete one of driver 1's laps in a file where driver 2 is restricted and has no folder.

    Expected: the count is driver 1's remaining 2 laps, with no error for driver 2's missing laps.json."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    result = delete_laps(dest, 1, [1])

    assert result.laps.count == 2  # driver 1's remaining laps only; driver 2 contributes nothing

# ----------------------------------------------------------------------------------------------------------------------
# mark_lap_good
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("mark_lap_good")
def test_mark_lap_good_marks_previously_not_good_lap(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert {lap.lap_number: lap.is_good for lap in read_driver_laps(dest, 1)} == {1: False, 2: True, 3: False}

    result = mark_lap_good(dest, 1, 1)

    assert result == type(result)(driver_index=1, lap_number=1, already_good=False)
    laps = {lap.lap_number: lap.is_good for lap in read_driver_laps(dest, 1)}
    assert laps[1] is True
    assert laps[2] is True  # untouched


@allure.story("mark_lap_good")
def test_mark_lap_good_is_noop_if_already_good(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    before = dest.read_bytes()

    result = mark_lap_good(dest, 1, 2)  # already the auto-marked good lap

    assert result.already_good is True
    assert dest.read_bytes() == before  # file untouched


@allure.story("mark_lap_good")
def test_mark_lap_good_raises_for_unknown_lap(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(ValueError):
        mark_lap_good(dest, 1, 99)


@allure.story("mark_lap_good")
@allure.title("mark_lap_good() raises DriverNotFoundError listing only drivers with a folder")
def test_mark_lap_good_raises_for_unknown_driver(tmp_path):
    """Mark a lap of driver 55 good in a file where driver 1 has laps and driver 2 is restricted, with no folder.

    Expected: DriverNotFoundError for driver 55, with only driver 1 available."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(DriverNotFoundError) as exc:
        mark_lap_good(dest, 55, 1)
    assert (exc.value.driver_index, exc.value.available) == (55, [1])

# ----------------------------------------------------------------------------------------------------------------------
# rename_session
# ----------------------------------------------------------------------------------------------------------------------

@allure.story("rename_session")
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


@allure.story("rename_session")
def test_rename_session_missing_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    stripped = tmp_path / "stripped.pngt"
    _strip_entry(dest, stripped, "session.json")

    with pytest.raises(MalformedSessionError):
        rename_session(stripped, "New Name")


@allure.story("rename_session")
def test_rename_session_malformed_session_json_raises_malformed(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def corrupt_session(name, data):
        return b"not valid json {" if name == "session.json" else data

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=corrupt_session)

    with pytest.raises(MalformedSessionError):
        rename_session(patched, "New Name")


_MUTATIONS = {
    "delete_laps": lambda dest: delete_laps(dest, 1, [1]),
    "mark_lap_good": lambda dest: mark_lap_good(dest, 1, 1),
    "rename_session": lambda dest: rename_session(dest, "Renamed"),
}


@allure.story("Archive edits")
@allure.title("{op} keeps the version, the manifest and every remaining lap byte for byte (version {version})")
@pytest.mark.parametrize(("version", "case"), [
    (1, "restricted_driver"), (2, "lap_row_without_telemetry"), (3, "v3_session")])
@pytest.mark.parametrize("op", list(_MUTATIONS))
def test_mutation_keeps_laps_and_manifest_byte_identical(tmp_path, op, version, case):
    """Take a sample file of each version, then delete driver 1's lap 1, mark it good or rename the session.

    Expected: the header (version included), manifest (encodings included) and every lap .npz left in the
    file are the bytes it had; the laps still decode to what they did before."""
    dest = _sample_copy(case, tmp_path / "session.pngt")
    assert read_manifest(dest).version == version
    with zipfile.ZipFile(dest) as zf:
        before = {name: zf.read(name) for name in zf.namelist()
                  if name.endswith(".npz") or name in ("header.json", "manifest.json")}
    decoded_before = read_lap_telemetry(dest, 0, 2)

    _MUTATIONS[op](dest)

    with zipfile.ZipFile(dest) as zf:
        after = {name: zf.read(name) for name in zf.namelist() if name in before}
    deleted = {"drivers/01/lap_001.npz"} if op == "delete_laps" else set()
    assert after == {name: data for name, data in before.items() if name not in deleted}
    decoded = read_lap_telemetry(dest, 0, 2)
    assert decoded.keys() == decoded_before.keys()
    assert all(np.array_equal(decoded[key], values, equal_nan=True) for key, values in decoded_before.items())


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


@allure.story("Session data section")
@allure.title("A lap-telemetry-only file's header lists its sections, session data null")
def test_lap_only_header_lists_null_session_data(tmp_path):
    """Write the sample session with no session data.

    Expected: a version 3 header naming the lap telemetry paths, with session_data null."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert _header(dest) == {
        "format": "pngt", "version": 3,
        "contents": {"lap_telemetry": DEFAULT_PATHS, "session_data": None},
    }


@allure.story("Session data section")
@allure.title("A file with both sections lists both in its header")
def test_write_session_with_session_data_lists_both_sections(tmp_path):
    """Write the sample session with session data.

    Expected: a version 3 header naming both sections, the session data stored as given, and the
    lap telemetry still readable."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  session_data=SESSION_DATA)

    assert _header(dest) == {
        "format": "pngt", "version": 3,
        "contents": {
            "lap_telemetry": DEFAULT_PATHS,
            "session_data": {"path": SESSION_DATA.entry_name},
        },
    }
    with zipfile.ZipFile(dest) as zf:
        assert zf.read(SESSION_DATA.entry_name) == SESSION_DATA.payload
    # Existing readers open it exactly as before
    assert read_session(dest).session.session_uid == sample_session().session_uid


@allure.story("Session data section")
@allure.title("A session-data-only file holds the header and its one entry")
def test_session_data_only_container_has_two_entries(tmp_path):
    """Write a container with session data and no lap telemetry.

    Expected: two entries, a version 3 header with lap_telemetry null, the payload stored as given."""
    dest = tmp_path / "session.pngt"
    write_session_data_only(dest, SESSION_DATA)

    with zipfile.ZipFile(dest) as zf:
        assert set(zf.namelist()) == {"header.json", SESSION_DATA.entry_name}
        assert zf.read(SESSION_DATA.entry_name) == SESSION_DATA.payload
    assert _header(dest) == {
        "format": "pngt", "version": 3,
        "contents": {"lap_telemetry": None, "session_data": {"path": SESSION_DATA.entry_name}},
    }


@allure.story("Session data section")
@pytest.mark.parametrize("name", ["", ".", "..", "a/b.json", "/abs.json", "../up.json", "a\\b.json"])
def test_session_data_entry_rejects_bad_file_names(name):
    with pytest.raises(ValueError):
        SessionDataEntry(name, b"{}")


@allure.story("Session data section")
def test_write_container_both_sections(tmp_path):
    dest = tmp_path / "session.pngt"
    args = (dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    write_container(dest, args, SESSION_DATA)

    assert _header(dest)["contents"]["lap_telemetry"] == DEFAULT_PATHS
    assert _header(dest)["contents"]["session_data"] == {"path": SESSION_DATA.entry_name}


@allure.story("Session data section")
def test_write_container_session_data_only(tmp_path):
    dest = tmp_path / "session.pngt"
    write_container(dest, None, SESSION_DATA)

    assert _header(dest)["contents"]["lap_telemetry"] is None
    assert _header(dest)["contents"]["session_data"] == {"path": SESSION_DATA.entry_name}


@allure.story("Session data section")
def test_write_container_lap_telemetry_only(tmp_path):
    dest = tmp_path / "session.pngt"
    args = (dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    write_container(dest, args, None)

    assert _header(dest)["contents"]["session_data"] is None
    assert read_session(dest).drivers


@allure.story("Session data section")
def test_write_container_rejects_nothing_to_write(tmp_path):
    with pytest.raises(ValueError):
        write_container(tmp_path / "session.pngt", None, None)


@allure.story("Session data section")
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


@allure.story("Section-aware reads")
@allure.title("lap_rows() gives plain rows, [] for a restricted driver, and raises for an unlisted one")
def test_lap_rows():
    """Open restricted_driver: drivers 0 and 1 with laps, driver 5 listed with restricted telemetry, and driver 7
    not listed. Read each one's rows from the open file.

    Expected: drivers 0 and 1 give the rows read_driver_laps() does, as LapRow and not Lap, which would keep the
    file referenced. Driver 5 gives [], and driver 7 raises DriverNotFoundError."""
    path = SAMPLE_DIR / "restricted_driver.pngt"
    with lib.pngt.open(path) as f:
        for driver_index in (0, 1):
            rows = lap_rows(f, driver_index)
            assert rows and rows == read_driver_laps(path, driver_index)
            assert {type(row) for row in rows} == {LapRow}
        assert lap_rows(f, 5) == []
        with pytest.raises(DriverNotFoundError):
            lap_rows(f, 7)


@allure.story("Section-aware reads")
@allure.title("read_contents() on a file with only lap telemetry")
def test_read_contents_lap_telemetry_only(tmp_path):
    """Write a session with write_session() and no session data.

    Expected: lap_telemetry is True and session_data is None."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert read_contents(dest) == Contents(lap_telemetry=True, session_data=None)


@allure.story("Section-aware reads")
@allure.title("read_contents() on a file with only session data")
def test_read_contents_session_data_only(tmp_path):
    """Write a file with write_session_data_only().

    Expected: lap_telemetry is False and session_data names the session data entry."""
    assert read_contents(_session_data_only(tmp_path)) == Contents(
        lap_telemetry=False, session_data=SESSION_DATA.entry_name)


@allure.story("Section-aware reads")
@allure.title("read_contents() on a file with both sections")
def test_read_contents_both_sections(tmp_path):
    """Write a session with write_session() and session data.

    Expected: lap_telemetry is True and session_data names the session data entry."""
    assert read_contents(_both_sections(tmp_path)) == Contents(
        lap_telemetry=True, session_data=SESSION_DATA.entry_name)


@allure.story("Section-aware reads")
@allure.title("A header without contents reads as lap telemetry only")
def test_read_contents_header_without_contents_is_lap_telemetry_only(tmp_path):
    """Rewrite header.json as an older file's, with format and version but no contents.

    Expected: lap_telemetry is True, session_data is None, and the session still reads."""
    src = tmp_path / "session.pngt"
    write_session(src, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    old = tmp_path / "old.pngt"
    _rebuild_zip(src, old, lambda n, d: json.dumps({"format": "pngt", "version": 1}).encode()
                 if n == "header.json" else d)

    assert read_contents(old) == Contents(lap_telemetry=True, session_data=None)
    assert read_session(old).drivers


@allure.story("Section-aware reads")
@pytest.mark.parametrize("contents", ["nope", {"session_data": {}}, {"session_data": {"path": 3}}, {"session_data": "nope"}])
def test_read_contents_rejects_bad_contents(tmp_path, contents):
    src = _session_data_only(tmp_path)
    bad = tmp_path / "bad.pngt"
    _rebuild_zip(src, bad, lambda n, d: json.dumps({"format": "pngt", "version": 1, "contents": contents}).encode()
                 if n == "header.json" else d)

    with pytest.raises(InvalidHeaderError):
        read_contents(bad)


@allure.story("Section-aware reads")
def test_read_session_data_returns_payload(tmp_path):
    assert read_session_data(_session_data_only(tmp_path)) == {"a": 1}
    assert read_session_data(_both_sections(tmp_path)) == {"a": 1}


@allure.story("Section-aware reads")
def test_read_session_data_without_section_raises(tmp_path):
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with pytest.raises(SectionNotPresentError) as exc:
        read_session_data(dest)
    assert exc.value.section == "session_data"


@allure.story("Section-aware reads")
def test_read_session_data_missing_entry_raises_malformed(tmp_path):
    src = _session_data_only(tmp_path)
    broken = tmp_path / "broken.pngt"
    _strip_entry(src, broken, SESSION_DATA.entry_name)

    with pytest.raises(MalformedSessionError):
        read_session_data(broken)


@allure.story("Section-aware reads")
@pytest.mark.parametrize("payload", [b"not json", b"[1, 2]"])
def test_read_session_data_rejects_non_object_json(tmp_path, payload):
    dest = tmp_path / "session.pngt"
    write_session_data_only(dest, SessionDataEntry("s.json", payload))

    with pytest.raises(MalformedSessionError):
        read_session_data(dest)


@allure.story("Section-aware reads")
def test_lap_reads_on_session_data_only_file_raise_section_not_present(tmp_path):
    dest = _session_data_only(tmp_path)

    for call in (lambda: read_session(dest), lambda: read_driver_laps(dest, 1),
                 lambda: read_lap_telemetry(dest, 1, 1)):
        with pytest.raises(SectionNotPresentError) as exc:
            call()
        assert exc.value.section == "lap_telemetry"


@allure.story("Section-aware reads")
def test_mutations_on_session_data_only_file_raise_section_not_present(tmp_path):
    dest = _session_data_only(tmp_path)
    before = dest.read_bytes()

    for call in (lambda: delete_laps(dest, 1, [1]), lambda: mark_lap_good(dest, 1, 1),
                 lambda: rename_session(dest, "New")):
        with pytest.raises(SectionNotPresentError):
            call()
    assert dest.read_bytes() == before


@allure.story("Section-aware reads")
@allure.title("Renaming a session keeps its session data")
def test_rename_session_keeps_session_data(tmp_path):
    """Rename a session in a file that also holds session data.

    Expected: the new name reads back, and the session data and its entry are unchanged."""
    dest = _both_sections(tmp_path)
    rename_session(dest, "Renamed")

    assert read_session(dest).session.session_name == "Renamed"
    assert read_session_data(dest) == {"a": 1}
    assert read_contents(dest).session_data == SESSION_DATA.entry_name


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

@allure.story("Lap coverage")
@allure.title("The completeness verdict matches the save viewer's shared cases")
@pytest.mark.skipif(not _COMPLETENESS_CASES.exists(), reason="f1-save-viewer submodule not checked out")
def test_judge_lap_coverage_matches_the_viewer_cases():
    """Judges every case in the fixture the save viewer's judgeLapCoverage is tested against.

    Expected: the same verdict and reason string for each, standing starts included."""
    for case in json.loads(_COMPLETENESS_CASES.read_text(encoding="utf-8"))["cases"]:
        cov = LapCoverage(case["start"], case["end"], case["gap"])
        verdict = judge_lap_coverage(case["lapTimeMs"], cov, case["trackLengthM"],
                                     standing_start=case.get("standingStart"))
        assert (verdict.complete, verdict.reason) == (case["complete"], case["reason"]), case


@allure.story("Lap coverage")
@allure.title("An untimed lap recorded to {end_m} m is judged {expected}")
@pytest.mark.parametrize(("end_m", "expected"), [
    (975.3, "first 980 m only"),
    (4379.0, "no lap time"),
])
def test_untimed_lap_reason_says_what_was_recorded(end_m, expected):
    """Judges a 4381 m lap with no lap time, recorded from the line to end_m.

    Expected: a lap that stopped short says how much was recorded; a fully recorded one says it has no time."""
    verdict = judge_lap_coverage(None, LapCoverage(1.0, end_m, 9.0), 4381)
    assert (verdict.complete, verdict.reason) == (False, expected)


@allure.story("Lap coverage")
@allure.title("Coverage is persisted, and files without it read as None")
def test_write_persists_coverage_and_old_files_read_as_none(tmp_path):
    """Writes the sample session, then strips the coverage keys from a copy's laps.json.

    Expected: the written file reads back each lap's start, end and largest gap; the stripped copy reads None
    for all of them, standing_start included."""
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
            for key in ("start_distance_m", "end_distance_m", "max_gap_m", "standing_start"):
                lap.pop(key)
        return json.dumps(doc).encode()

    _rebuild_zip(path, stripped, _drop)
    old = read_driver_laps(stripped, 1)[0]
    assert (old.start_distance_m, old.end_distance_m, old.max_gap_m, old.standing_start) == (None, None, None, None)


@allure.story("Overtake mode")
@allure.title("The writer persists overtake_active, and files without it read as None")
def test_write_persists_overtake_active(tmp_path):
    """Writes laps with overtake_active True, False and None, then strips the key from a copy's laps.json.

    Expected: the written file reads back all three; the stripped copy reads None for every lap."""
    def lap(number, overtake_active):
        return CompletedLap(
            metadata=LapMetadata(lap_number=number, lap_time_ms=95000, valid=True, tyre_compound="Soft",
                                 tyre_laps=0, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None,
                                 overtake_active=overtake_active),
            telemetry={"lap_distance": [0.5, 2000.0], "lap_time_ms": [10.0, 30000.0], "frame_id": [0, 1]})

    path = tmp_path / "s.pngt"
    write_session(path, sample_session(), [], sample_drivers()[:1],
                  {1: DriverExportData(driver_index=1,
                                       completed_laps=[lap(1, True), lap(2, False), lap(3, None)])})
    assert [row.overtake_active for row in read_driver_laps(path, 1)] == [True, False, None]

    def _drop(name, data):
        if not name.endswith("laps.json"):
            return data
        doc = json.loads(data)
        for row in doc["laps"]:
            row.pop("overtake_active")
        return json.dumps(doc).encode()

    stripped = tmp_path / "old.pngt"
    _rebuild_zip(path, stripped, _drop)
    assert [row.overtake_active for row in read_driver_laps(stripped, 1)] == [None, None, None]


@allure.story("Standing start")
@allure.title("The writer persists standing_start, which makes a lap past the line complete")
def test_write_persists_standing_start(tmp_path):
    """Writes a lap marked as a standing start, its first sample 160 m past the line, and an unmarked flying lap.

    Expected: standing_start reads back True and False, and both laps are judged complete. Without the flag the
    grid lap would be "last 4220 m only"."""
    def lap(number, distances, times, standing_start):
        return CompletedLap(
            metadata=LapMetadata(lap_number=number, lap_time_ms=95000, valid=True, tyre_compound="Soft",
                                 tyre_laps=0, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None,
                                 standing_start=standing_start),
            telemetry={"lap_distance": distances, "lap_time_ms": times, "frame_id": list(range(len(times)))})

    grid = lap(1, [160.0, 160.5, 2000.0, 4000.0, 4381.0], [0.0, 300.0, 30000.0, 60000.0, 94990.0], True)
    flying = lap(2, [0.5, 2000.0, 4000.0, 4381.0], [10.0, 30000.0, 60000.0, 94990.0], False)
    path = tmp_path / "s.pngt"
    write_session(path, sample_session(), [], sample_drivers()[:1],
                  {1: DriverExportData(driver_index=1, completed_laps=[grid, flying])})
    laps = read_driver_laps(path, 1)
    assert [row.standing_start for row in laps] == [True, False]
    verdicts = [judge_lap_coverage(row.lap_time_ms, LapCoverage(row.start_distance_m, row.end_distance_m, 0.0),
                                   4381, standing_start=row.standing_start) for row in laps]
    assert [v.complete for v in verdicts] == [True, True]
    late = judge_lap_coverage(95000, LapCoverage(160.0, 4381.0, 0.0), 4381)
    assert late.reason == "last 4220 m only"


@allure.story("Standing start")
@allure.title("A standing start first recorded {start_m} m past the line is judged {expected}")
@pytest.mark.parametrize(("start_m", "expected"), [
    (160.0, "complete"),
    (500.0, "complete"),
    (3000.0, "last 2810 m only"),
])
def test_standing_start_exemption_stops_at_the_grid(start_m, expected):
    """Judges a 5809 m lap marked as a standing start, its first sample start_m past the line, recorded to the end.

    Expected: complete up to 500 m, the furthest a grid sits past the line. Beyond that the lap is missing its
    opening (recording began mid-lap, the start lights already seen) and is judged late like any other lap."""
    verdict = judge_lap_coverage(101300, LapCoverage(start_m, 5809.97, 3.08), 5809, standing_start=True)
    assert (verdict.reason or "complete") == expected


@allure.story("Manifest and lap metadata")
def test_track_length_round_trips_and_defaults_to_none(tmp_path):
    path = tmp_path / "s.pngt"
    write_session(path, dataclasses.replace(sample_session(), track_length_m=4381), sample_sensors(),
                  sample_drivers(), sample_driver_data())
    assert read_session(path).session.track_length_m == 4381

    write_session(path, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())
    assert read_session(path).session.track_length_m is None


@allure.story("Manifest and lap metadata")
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


@allure.story("Manifest and lap metadata")
@allure.title("A lap's valid flag is written as a bool (valid={valid})")
@pytest.mark.parametrize("valid", [0, 1])
def test_valid_is_written_as_a_bool(tmp_path, valid):
    """A lap whose valid flag arrives as an int is written to .pngt.

    Expected: laps.json holds a JSON bool."""
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=95000, valid=valid, tyre_compound="Medium", tyre_laps=1,
                             pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry={"lap_distance": [0.0, 100.0], "lap_time_ms": [0.0, 1000.0], "frame_id": [0, 60]},
    )
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), [], sample_drivers(),
                  {1: DriverExportData(driver_index=1, completed_laps=[lap], in_progress_lap=None)})

    with zipfile.ZipFile(dest) as zf:
        written = json.loads(zf.read("drivers/01/laps.json"))["laps"][0]["valid"]
    assert written is bool(valid)


# ----------------------------------------------------------------------------------------------------------------------
# Encoding
# ----------------------------------------------------------------------------------------------------------------------

def _sensor(key, scale, order):
    return Sensor(key=key, label=key, unit="", type=SensorType.CONTINUOUS,
                        encoding=SensorEncoding(scale=scale, order=order))


def _write_one_lap(path, telemetry, sensors):
    """A one-driver session whose only lap holds `telemetry`, with a frame_id counting up from 0 if it has none."""
    telemetry = {"frame_id": range(len(telemetry["lap_distance"])), **telemetry}
    lap = CompletedLap(
        metadata=LapMetadata(lap_number=1, lap_time_ms=90000, valid=True, tyre_compound="Soft", tyre_laps=1,
                             pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
        telemetry=telemetry,
    )
    return write_session(path, sample_session(), sensors, sample_drivers(),
                         {1: DriverExportData(driver_index=1, completed_laps=[lap])})


def _stored(path, driver_index=1):
    """The arrays of the driver's lap 1 exactly as stored, by .npz entry name minus .npy."""
    with zipfile.ZipFile(path) as zf:
        raw = zf.read(f"drivers/{driver_index:02d}/lap_001.npz")
    with np.load(BytesIO(raw)) as npz:
        return {name: npz[name] for name in npz.files}


def _assert_within_bound(decoded, written, scale):
    """decoded is float32, NaN where written is, and elsewhere within scale / 2 of written as float32,
    plus the float32 rounding of the decoded value."""
    expected = np.asarray(written, dtype=np.float32).astype(np.float64)
    nan = np.isnan(expected)
    assert decoded.dtype == np.float32
    assert np.array_equal(np.isnan(decoded), nan)
    error = np.abs(decoded[~nan].astype(np.float64) - expected[~nan])
    assert np.all(error <= scale / 2 + np.spacing(np.abs(expected[~nan]).astype(np.float32)))


def _encoding_of(key, sensors):
    return MANDATORY_TELEMETRY_ENCODINGS.get(key) or next(s.encoding for s in sensors if s.key == key)


@allure.story("Encoding round trip")
@allure.title("Values read back within half a step at order {order}, integers exactly")
@pytest.mark.parametrize("order", [0, 1, 2])
def test_encoded_round_trip(tmp_path, order):
    """Write a smooth float array at scale 0.01 and an integer array at scale 1, both at the given order.

    Expected: the float array reads back within scale / 2 of what was written, and the integer array
    exactly."""
    t = np.arange(2000)
    telemetry = {
        "lap_distance": t * 2.5 - 40.0,
        "lap_time_ms": t * 17.0,
        "widget_speed": 150 + 120 * np.sin(t / 90) + np.sin(t * 7.3) * 0.37,
        "gizmo_count": np.repeat(np.arange(-500, 500, 50), 100).astype(float),
    }
    sensors = [_sensor("widget_speed", 0.01, order), _sensor("gizmo_count", 1, order)]
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, sensors)

    decoded = read_lap_telemetry(dest, 1, 1)
    _assert_within_bound(decoded["widget_speed"], telemetry["widget_speed"], 0.01)
    assert np.array_equal(decoded["gizmo_count"], telemetry["gizmo_count"])


@allure.story("Integer width")
@allure.title("An encoded range reaching {value} is stored as {dtype}")
@pytest.mark.parametrize(("value", "dtype"), [
    (127, "|i1"), (128, "<i2"), (-128, "|i1"), (-129, "<i2"),
    (32767, "<i2"), (32768, "<i4"), (-32768, "<i2"), (-32769, "<i4"),
])
def test_narrowest_integer_width(tmp_path, value, dtype):
    """Write an array holding 0 and `value` at scale 1, order 0.

    Expected: it is stored in the narrowest of int8, int16 and int32 that holds both, and reads back
    exactly."""
    telemetry = {"lap_distance": [0.0, 1.0], "lap_time_ms": [0.0, 17.0], "gizmo_count": [0.0, float(value)]}
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, [_sensor("gizmo_count", 1, 0)])

    assert _stored(dest)["gizmo_count"].dtype.str == dtype
    assert read_lap_telemetry(dest, 1, 1)["gizmo_count"].tolist() == [0.0, float(value)]


@allure.story("NaN samples")
@allure.title("NaN samples read back where they were, and a lap without any has no NaN entry")
def test_nan_indices_round_trip(tmp_path):
    """Write a lap with one array partly NaN (leading, inner and trailing), one all NaN, and the
    mandatory columns with none.

    Expected: NaN reads back at exactly the written indices, other values within the bound, and only
    the two arrays with NaN get a `.nan.npy` entry."""
    nan = float("nan")
    telemetry = {
        "lap_distance": [0.0, 10.0, 20.0, 30.0, 40.0, 50.0],
        "lap_time_ms": [0.0, 17.0, 34.0, 51.0, 68.0, 85.0],
        "widget_speed": [nan, 1.5, nan, nan, 4.25, nan],
        "gizmo.left.temp": [nan] * 6,
    }
    sensors = [_sensor("widget_speed", 0.01, 1), _sensor("gizmo.left.temp", 0.1, 2)]
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, sensors)

    stored = _stored(dest)
    assert stored["widget_speed.nan"].tolist() == [0, 2, 3, 5]
    assert stored["gizmo.left.temp.nan"].tolist() == list(range(6))
    assert stored["widget_speed.nan"].dtype.str == "<u4"
    assert set(stored) == {"lap_distance", "lap_time_ms", "frame_id", "widget_speed", "gizmo.left.temp",
                           "widget_speed.nan", "gizmo.left.temp.nan"}
    decoded = read_lap_telemetry(dest, 1, 1)
    assert set(decoded) == {"lap_distance", "lap_time_ms", "frame_id", "widget_speed", "gizmo.left.temp"}
    _assert_within_bound(decoded["widget_speed"], telemetry["widget_speed"], 0.01)
    assert np.isnan(decoded["gizmo.left.temp"]).all()


@allure.story("Format version")
@allure.title("Files are written as version 3, with every array's encoding in the manifest")
def test_written_format_version(tmp_path):
    """Write the sample session.

    Expected: header.json names version 3. The manifest holds the encodings of the three mandatory columns and of
    each sensor, doesn't list frame_id as a sensor, and the lap's arrays are stored as integers."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with zipfile.ZipFile(dest) as zf:
        assert json.loads(zf.read("header.json"))["version"] == 3
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["mandatory_channels"] == {
        "lap_distance": {"encoding": {"scale": 0.01, "order": 2}},
        "lap_time_ms": {"encoding": {"scale": 1, "order": 1}},
        "frame_id": {"encoding": {"scale": 1, "order": 1}},
    }
    assert list(manifest["sensors"]) == ["widget_speed", "gizmo_state", "gizmo.left.temp"]
    assert manifest["sensors"]["widget_speed"]["encoding"] == {"scale": 0.01, "order": 1}
    assert {array.dtype.str for array in _stored(dest).values()} <= {"|i1", "<i2", "<i4", "<u4"}


@allure.story("Unencodable samples")
@allure.title("Unencodable samples are written as NaN and printed ({case})")
@pytest.mark.parametrize("case", ["past int32", "past the order 1 limit", "past the order 2 limit", "+inf", "-inf"])
def test_unencodable_samples_written_as_nan(tmp_path, capsys, case):
    """Write a lap whose array has two samples its encoding can't hold, next to a NaN and finite values.
    The limit is int32 halved per order, so a value of 3e9 fails at order 0, 1.5e9 at order 1 and 6e8 at
    order 2, and infinity at any order.

    Expected: the write succeeds, the two samples read back as NaN with the existing NaN, every other value
    reads back exactly, and one stdout line names the file, the driver, lap and array, and a count of 2."""
    bad, order = {"past int32": (3e9, 0), "past the order 1 limit": (-1.5e9, 1), "past the order 2 limit": (6e8, 2),
                  "+inf": (float("inf"), 1), "-inf": (float("-inf"), 2)}[case]
    nan = float("nan")
    values = [5.0, bad, 7.0, nan, bad, -3.0]
    telemetry = {"lap_distance": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0], "lap_time_ms": [0.0, 17.0, 34.0, 51.0, 68.0, 85.0],
                 "gizmo_count": values}
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, [_sensor("gizmo_count", 1, order)])

    assert capsys.readouterr().out == f"{dest}: wrote 2 unencodable sample(s) as NaN: driver 1 lap 1 gizmo_count x2\n"
    decoded = read_lap_telemetry(dest, 1, 1)["gizmo_count"]
    assert np.isnan(decoded).tolist() == [False, True, False, True, True, False]
    assert decoded[[0, 2, 5]].tolist() == [5.0, 7.0, -3.0]
    assert list(tmp_path.iterdir()) == [dest]


@allure.story("Unencodable samples")
@allure.title("Values at the order {order} limit, alternating in sign, read back exactly")
@pytest.mark.parametrize("order", [0, 1, 2])
def test_values_at_the_limit_round_trip(tmp_path, capsys, order):
    """Write a lap alternating in sign at the largest float32 within int32 max >> order, at scale 1: the
    largest differences that order can produce.

    Expected: nothing is printed, the array is stored as int32, and it reads back exactly."""
    # The limit itself rounds up to a power of two in float32
    top = float(np.nextafter(np.float32(INT32_MAX >> order), np.float32(0)))
    assert top <= INT32_MAX >> order
    values = [top, -top, top, -top]
    telemetry = {"lap_distance": [0.0, 1.0, 2.0, 3.0], "lap_time_ms": [0.0, 17.0, 34.0, 51.0], "gizmo_count": values}
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, [_sensor("gizmo_count", 1, order)])

    assert capsys.readouterr().out == ""
    assert _stored(dest)["gizmo_count"].dtype.str == "<i4"
    assert read_lap_telemetry(dest, 1, 1)["gizmo_count"].astype(np.float64).tolist() == values


@allure.story("Unencodable samples")
@allure.title("A write prints nothing when every value fits")
def test_nothing_printed_without_unencodable_samples(tmp_path, capsys):
    """Write the sample session, whose values all fit their encodings.

    Expected: nothing on stdout."""
    write_session(tmp_path / "session.pngt", sample_session(), sample_sensors(), sample_drivers(),
                  sample_driver_data())

    assert capsys.readouterr().out == ""


@allure.story("Unencodable samples")
@allure.title("The unencodable line names 10 arrays and counts the rest")
def test_unencodable_line_capped(tmp_path, capsys):
    """Write a lap with 12 arrays, each holding one infinite sample.

    Expected: one stdout line with a total of 12, the first 10 arrays by name, and "and 2 more"."""
    keys = [f"gizmo_{i:02}" for i in range(12)]
    telemetry = {"lap_distance": [0.0, 1.0], "lap_time_ms": [0.0, 17.0], **{key: [1.0, float("inf")] for key in keys}}
    dest = tmp_path / "session.pngt"
    _write_one_lap(dest, telemetry, [_sensor(key, 1, 1) for key in keys])

    named = ", ".join(f"driver 1 lap 1 {key} x1" for key in keys[:10])
    assert capsys.readouterr().out == f"{dest}: wrote 12 unencodable sample(s) as NaN: {named}, and 2 more\n"


@allure.story("Lap decoding")
@allure.title("A v1 lap reads back exactly as stored ({case})")
@pytest.mark.parametrize("case", ["same_lap_v1", "nan_samples_v1", "negative_lap_distance"])
def test_v1_lap_decodes_to_stored_values(case):
    """Read driver 0's lap 1 from a version 1 sample file, whose arrays read with DEFAULT_ENCODING.

    Expected: the arrays equal the stored float32 arrays bit for bit, NaN included, as the reader before v2
    returned them. There is no frame_id."""
    path = SAMPLE_DIR / f"{case}.pngt"
    decoded, stored = read_lap_telemetry(path, 0, 1), _stored(path, driver_index=0)
    assert decoded.keys() == stored.keys()
    assert "frame_id" not in decoded
    for key, values in stored.items():
        assert decoded[key].dtype == values.dtype == np.float32
        assert np.array_equal(decoded[key], values, equal_nan=True)


@allure.story("Encoding round trip")
@allure.title("A long lap reads back within the bound, its frames exactly (lap starts at {start_m} m)")
@pytest.mark.parametrize("start_m", [0.0, -250.0])
def test_long_lap_reads_back_within_bound(tmp_path, start_m):
    """Write one long lap (to 7004 m, Spa's length), starting at the line or before it, with float, integer and NaN
    samples. Its frames start at 700,000, over three hours into a session at 60 Hz, and skip 2,000 frames halfway,
    as a flashback leaves them.

    Expected: each array is within its encoding's scale / 2 of the float32 written, NaN at the same indices, and
    frame_id reads back exactly."""
    rng = np.random.default_rng(7)
    n = 6000
    t = np.arange(n)
    speed = 150 + 120 * np.sin(t / 300) + rng.normal(0, 0.2, n)
    speed[[0, 1500, 1501, n - 1]] = np.nan
    telemetry = {
        "lap_distance": np.linspace(start_m, 7004.0, n) + rng.uniform(0, 0.3, n),
        "lap_time_ms": np.round(np.linspace(0, 105_000, n)),
        "frame_id": 700_000 + t + np.where(t < n // 2, 0, 2000),
        "widget_speed": speed,
        "gizmo_state": np.repeat(np.arange(1, 9), n // 8).astype(float),
        "gizmo.left.temp": 85 + 10 * np.sin(t / 900) + rng.normal(0, 0.05, n),
    }
    sensors = sample_sensors()
    dest = _write_one_lap(tmp_path / "session.pngt", telemetry, sensors)

    decoded = read_lap_telemetry(dest, 1, 1)
    assert decoded.keys() == telemetry.keys()
    for key, written in telemetry.items():
        _assert_within_bound(decoded[key], written, _encoding_of(key, sensors).scale)
    assert np.array_equal(decoded["frame_id"], telemetry["frame_id"])


@allure.story("Manifest encodings")
@allure.title("A manifest missing an encoding is rejected ({case})")
@pytest.mark.parametrize("case", ["sensor without encoding", "no mandatory_channels",
                                  "mandatory column without encoding", "invalid order", "invalid scale"])
def test_manifest_without_encoding_raises(tmp_path, case):
    """Edit a file's manifest.json: drop a sensor's encoding, the mandatory_channels section or a
    column's entry in it, or give a sensor order 3 or scale 0.

    Expected: InvalidManifestError from read_session()."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def patch_manifest(name, data):
        if name != "manifest.json":
            return data
        manifest = json.loads(data)
        if case == "sensor without encoding":
            del manifest["sensors"]["widget_speed"]["encoding"]
        elif case == "no mandatory_channels":
            del manifest["mandatory_channels"]
        elif case == "mandatory column without encoding":
            del manifest["mandatory_channels"]["lap_time_ms"]
        elif case == "invalid order":
            manifest["sensors"]["widget_speed"]["encoding"]["order"] = 3
        else:
            manifest["sensors"]["widget_speed"]["encoding"]["scale"] = 0
        return json.dumps(manifest).encode()

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=patch_manifest)
    with pytest.raises(InvalidManifestError):
        read_session(patched)


@allure.story("Lap decoding")
@allure.title("A lap array stored in a way the format doesn't allow is rejected ({case})")
@pytest.mark.parametrize("case", ["float32", "NaN index past the end"])
def test_lap_with_disallowed_storage_raises(tmp_path, case):
    """Rewrite lap 1's widget_speed as float32, or with a NaN index beyond the array.

    Expected: CorruptedTelemetryError naming widget_speed."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    def patch_lap1_npz(name, data):
        if name != "drivers/01/lap_001.npz":
            return data
        with np.load(BytesIO(data)) as npz:
            arrays = {arr_name: npz[arr_name] for arr_name in npz.files}
        if case == "float32":
            arrays["widget_speed"] = arrays["widget_speed"].astype("<f4")
        else:
            arrays["widget_speed.nan"] = np.array([99], dtype="<u4")
        buf = BytesIO()
        np.savez(buf, **arrays)
        return buf.getvalue()

    patched = tmp_path / "patched.pngt"
    _rebuild_zip(dest, patched, patch_entry=patch_lap1_npz)
    with pytest.raises(CorruptedTelemetryError, match="widget_speed"):
        read_lap_telemetry(patched, 1, 1)


@allure.story("Manifest encodings")
@allure.title("An invalid encoding is refused: {case}")
@pytest.mark.parametrize("case", ["order 3", "order -1", "scale 0", "scale -1", "scale nan", "scale inf",
                                  "range past int32", "range past the order 2 limit"])
def test_invalid_encoding_rejected(case):
    """Build a SensorEncoding with an order outside 0-2 or a scale that isn't a finite positive number, or a
    Sensor whose range doesn't fit int32 at its scale, or fits int32 but not int32 max >> order.

    Expected: ValueError at construction."""
    with pytest.raises(ValueError):
        if case.startswith("range"):
            scale, order, high = (0.001, 1, 3e6) if case == "range past int32" else (1, 2, 6e8)
            Sensor(key="widget_speed", label="Widget Speed", unit="u/s", type=SensorType.CONTINUOUS,
                         encoding=SensorEncoding(scale=scale, order=order), range=(0, high))
        else:
            what, value = case.split()
            SensorEncoding(scale=float(value) if what == "scale" else 1, order=int(value) if what == "order" else 0)


@allure.story("Published package")
@allure.title("The published package's exports are lib.pngt's own objects")
def test_public_exports_are_lib_pngt_exports():
    """Compare lib/pngt/public.py, which the pngt wheel ships as its __init__.py, with lib.pngt.

    Expected: every name in public.__all__ is also in lib.pngt.__all__ and is the same object, so the two
    inits can't drift apart."""
    missing = sorted(set(pngt_public.__all__) - set(lib.pngt.__all__))
    assert not missing
    for name in pngt_public.__all__:
        assert getattr(pngt_public, name) is getattr(lib.pngt, name), name


@allure.story("Published package")
@allure.title("lib/pngt/SENSORS.md is what scripts/pngt_sensor_catalogue.py writes")
def test_sensor_catalogue_is_current():
    """Render the sensor catalogue from F1_SENSORS with scripts/pngt_sensor_catalogue.py and compare it with
    the committed lib/pngt/SENSORS.md.

    Expected: identical. A sensor added or changed without rerunning the script fails here."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "pngt_sensor_catalogue.py"
    spec = importlib.util.spec_from_file_location("pngt_sensor_catalogue", script)
    catalogue = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalogue)
    assert catalogue.CATALOGUE_PATH.read_text(encoding="utf-8") == catalogue.render()

# ----------------------------------------------------------------------------------------------------------------------
# Environment telemetry
# ----------------------------------------------------------------------------------------------------------------------

def _environment_telemetry(**telemetry) -> EnvironmentTelemetryData:
    """Two made-up environment sensors, sampled on frames 10, 40 and 70 unless telemetry says otherwise."""
    sensors = [Sensor(key="sky_state", label="Sky State", unit="", type=SensorType.DISCRETE,
                      encoding=SensorEncoding(scale=1, order=0)),
               Sensor(key="ground.temp", label="Ground Temp", unit="C", type=SensorType.CONTINUOUS,
                      encoding=SensorEncoding(scale=1, order=1))]
    return EnvironmentTelemetryData(sensors=sensors, telemetry={
        "frame_id": [10.0, 40.0, 70.0], "sky_state": [0.0, 2.0, 2.0], "ground.temp": [31.0, float("nan"), 30.0],
        **telemetry})


@allure.story("Environment telemetry")
@allure.title("Environment telemetry is written beside the laps and reads back as written")
def test_environment_telemetry_round_trip(tmp_path):
    """Write a session with environment telemetry: a discrete and a continuous sensor on three frames, one sample
    missing.

    Expected: the manifest lists the environment sensors under environment_sensors and frame_id under
    environment_channels, not among the lap sensors. The file reads back the environment sensors and every array as
    written, NaN included."""
    dest = tmp_path / "session.pngt"
    environment_telemetry = _environment_telemetry()
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  environment_telemetry)

    with zipfile.ZipFile(dest) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert list(manifest["environment_sensors"]) == ["sky_state", "ground.temp"]
    assert manifest["environment_channels"] == {"frame_id": {"encoding": {"scale": 1, "order": 1}}}
    assert not set(manifest["environment_sensors"]) & set(manifest["sensors"])
    with lib.pngt.open(dest) as f:
        assert list(f.environment_sensors.values()) == environment_telemetry.sensors
        read = {key: f.environment_telemetry.get_sensor(key) for key in ("frame_id", *f.environment_sensors)}
    assert {key: np.where(np.isnan(v), -1, v).tolist() for key, v in read.items()} == {
        "frame_id": [10, 40, 70], "sky_state": [0, 2, 2], "ground.temp": [31, -1, 30]}


@allure.story("Environment telemetry")
@allure.title("A session written without environment telemetry has none")
def test_environment_telemetry_absent(tmp_path):
    """Write a session without environment telemetry.

    Expected: no environment_telemetry.npz and no environment sections in the manifest. environment_sensors is empty and
    environment_telemetry.get_sensor() returns None, for frame_id too."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data())

    with zipfile.ZipFile(dest) as zf:
        assert "environment_telemetry.npz" not in zf.namelist()
        assert not {"environment_sensors", "environment_channels"} & set(json.loads(zf.read("manifest.json")))
    with lib.pngt.open(dest) as f:
        assert f.environment_sensors == {} and f.environment_telemetry.get_sensor("frame_id") is None


@allure.story("Environment telemetry")
@allure.title("environment_telemetry.get_sensor() caches, returns None for an unknown key, and needs the file open "
              "once")
def test_environment_telemetry_get_sensor(tmp_path):
    """Write a session with environment telemetry. Open it, ask for a sensor twice and for a key it doesn't hold, then
    close it and ask again. Open it again and close it before the first read.

    Expected: both calls return the same array, and the unknown key gives None. After close, samples already read
    are still returned, but a first read raises FileClosedError."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  _environment_telemetry())
    with lib.pngt.open(dest) as f:
        environment_telemetry = f.environment_telemetry
        sky_state = environment_telemetry.get_sensor("sky_state")
        assert environment_telemetry.get_sensor("sky_state") is sky_state
        assert f.environment_telemetry is environment_telemetry
        assert environment_telemetry.get_sensor("speed") is None
    assert environment_telemetry.get_sensor("sky_state") is sky_state

    f = lib.pngt.open(dest)
    environment_telemetry = f.environment_telemetry
    f.close()
    with pytest.raises(lib.pngt.FileClosedError):
        environment_telemetry.get_sensor("sky_state")


@allure.story("Environment telemetry")
@allure.title("Environment telemetry whose bytes fail the CRC raises CorruptedEnvironmentTelemetryError")
def test_environment_telemetry_bad_crc(tmp_path):
    """Write a session with environment telemetry, then flip a byte inside environment_telemetry.npz, which is stored
    uncompressed, so the ZIP's CRC check fails on read.

    Expected: the file still opens, and environment_telemetry.get_sensor() raises CorruptedEnvironmentTelemetryError."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  _environment_telemetry())
    with zipfile.ZipFile(dest) as zf:
        info = zf.getinfo("environment_telemetry.npz")
    data = bytearray(dest.read_bytes())
    # Past the 30-byte local header and its name and extra fields, well inside the entry's data
    data[info.header_offset + 30 + len(info.filename) + len(info.extra) + 64] ^= 0xFF
    dest.write_bytes(bytes(data))

    with lib.pngt.open(dest) as f:
        with pytest.raises(lib.pngt.CorruptedEnvironmentTelemetryError):
            f.environment_telemetry.get_sensor("frame_id")


@allure.story("Environment telemetry")
@allure.title("EnvironmentTelemetryData refuses telemetry {case}")
@pytest.mark.parametrize("case", ["without frame_id", "without a sensor's array", "with an unknown array",
                                  "of uneven lengths", "without sensors"])
def test_environment_telemetry_refuses_bad_telemetry(case):
    """Build EnvironmentTelemetryData whose telemetry lacks frame_id or a sensor's array, has an array no sensor
    names, has arrays of different lengths, or has no sensors at all.

    Expected: ValueError."""
    good = _environment_telemetry().telemetry
    sensors = [] if case == "without sensors" else _environment_telemetry().sensors
    telemetry = {"without frame_id": {k: v for k, v in good.items() if k != "frame_id"},
                 "without a sensor's array": {k: v for k, v in good.items() if k != "sky_state"},
                 "with an unknown array": {**good, "wind": [0.0, 0.0, 0.0]},
                 "of uneven lengths": {**good, "sky_state": [0.0, 2.0]},
                 "without sensors": {"frame_id": good["frame_id"]}}[case]
    with pytest.raises(ValueError):
        EnvironmentTelemetryData(sensors=sensors, telemetry=telemetry)


@allure.story("Environment telemetry")
@allure.title("An environment sample the encoding can't hold is written as NaN and printed")
def test_unencodable_session_sample(tmp_path, capsys):
    """Write environment telemetry with an infinite ground temperature.

    Expected: it reads back as NaN, and the stdout line names the environment telemetry, the array and a count of 1."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  _environment_telemetry(**{"ground.temp": [31.0, float("inf"), 30.0]}))

    assert capsys.readouterr().out == \
        f"{dest}: wrote 1 unencodable sample(s) as NaN: environment telemetry ground.temp x1\n"
    with lib.pngt.open(dest) as f:
        assert np.isnan(f.environment_telemetry.get_sensor("ground.temp")).tolist() == [False, True, False]


@allure.story("Environment telemetry")
@allure.title("{edit} keeps the environment telemetry")
@pytest.mark.parametrize("edit", ["rename_session", "mark_lap_good", "delete_laps"])
def test_edits_keep_environment_telemetry(tmp_path, edit):
    """Write a session with environment telemetry, then rename it, mark a lap good, or delete a lap.

    Expected: the environment telemetry reads back as before the edit."""
    dest = tmp_path / "session.pngt"
    write_session(dest, sample_session(), sample_sensors(), sample_drivers(), sample_driver_data(),
                  _environment_telemetry())
    keys = ("frame_id", "sky_state", "ground.temp")
    with lib.pngt.open(dest) as f:
        before = {key: f.environment_telemetry.get_sensor(key) for key in keys}
    {"rename_session": lambda: rename_session(dest, "Renamed"), "mark_lap_good": lambda: mark_lap_good(dest, 1, 1),
     "delete_laps": lambda: delete_laps(dest, 1, [2])}[edit]()

    with lib.pngt.open(dest) as f:
        after = {key: f.environment_telemetry.get_sensor(key) for key in keys}
    for key, values in after.items():
        np.testing.assert_array_equal(values, before[key], err_msg=key)
