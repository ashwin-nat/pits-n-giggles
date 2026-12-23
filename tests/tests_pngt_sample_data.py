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

"""lib/pngt's read API against the sample data in tests/pngt_sample_data/, as that folder's README describes."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import dataclasses
import importlib
import json
import os
import struct
import zipfile
from pathlib import Path

import allure
import numpy as np
import pytest

# PNGT_MODULE=pngt runs these against an installed `pngt` package instead of the source
pngt = importlib.import_module(os.environ.get("PNGT_MODULE", "lib.pngt"))

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parent / "pngt_sample_data"
EXPECTED = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(SAMPLE_DIR.glob("*.json"))}
READABLE = [name for name, expected in EXPECTED.items() if "error" not in expected]
REJECTED = [name for name, expected in EXPECTED.items() if "error" in expected]
WITH_LAPS = [name for name in READABLE if EXPECTED[name].get("telemetry")]
COLUMNS = ("lap_distance", "lap_time_ms", "frame_id")  # What a lap holds besides sensors. frame_id from v3 on

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature(".pngt sample data")]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def _path(case: str) -> Path:
    return SAMPLE_DIR / f"{case}.pngt"


def _assert_same(actual, expected) -> None:
    """Equal as JSON text, so 1 and true differ, as they do for a JavaScript reader."""
    assert json.dumps(actual, sort_keys=True, indent=1) == json.dumps(expected, sort_keys=True, indent=1)


def _assert_fields(actual, expected) -> None:
    """_assert_same(), where a field expected doesn't mention must be null."""
    _assert_same(_without_new_nulls(actual, expected), expected)


def _without_new_nulls(actual, expected):
    """actual without the null fields expected doesn't mention: ones added to the format after a frozen case was
    written. Any other value of such a field stays, so comparing with expected fails."""
    if isinstance(actual, dict) and isinstance(expected, dict):
        return {key: _without_new_nulls(value, expected.get(key)) for key, value in actual.items()
                if value is not None or key in expected}
    if isinstance(actual, (list, tuple)) and isinstance(expected, list) and len(actual) == len(expected):
        return [_without_new_nulls(a, e) for a, e in zip(actual, expected)]
    return actual


def _session_view(session: pngt.Session) -> dict:
    view = dataclasses.asdict(session)
    view["session_uid"] = str(view["session_uid"])
    return view


def _lap_ids(case: str) -> list[tuple[int, int]]:
    return [tuple(map(int, lap_id.split("/"))) for lap_id in EXPECTED[case]["telemetry"]]


def _all_arrays(f: pngt.PngtFile, lap: pngt.Lap) -> dict[str, np.ndarray]:
    """Every array of the lap by key: its columns, without frame_id if the file has none, then the file's sensors."""
    arrays = {key: lap.get_sensor(key) for key in (*COLUMNS, *f.sensors)}
    if arrays["frame_id"] is None:
        del arrays["frame_id"]
    return arrays


def _sensors_view(sensors: dict[str, pngt.Sensor]) -> dict:
    return {key: {"label": s.label, "unit": s.unit, "type": s.type.value, "should_display": s.should_display,
                  "range": s.range} for key, s in sensors.items()}


def _row(lap: pngt.Lap) -> dict:
    return dataclasses.asdict(lap)


def _copy_without(case: str, dest: Path, drop: set[str]) -> Path:
    """A copy of the case's file at dest, without the entries named in drop."""
    with zipfile.ZipFile(_path(case)) as src, zipfile.ZipFile(dest, "w") as out:
        for info in src.infolist():
            if info.filename not in drop:
                out.writestr(info, src.read(info))
    return dest


def _corrupt_copy(case: str, dest: Path, entry: str) -> Path:
    """A copy of the case's file at dest with one byte of the stored entry flipped, so its CRC fails."""
    data = bytearray(_path(case).read_bytes())
    with zipfile.ZipFile(_path(case)) as zf:
        info = zf.getinfo(entry)
    assert info.compress_type == zipfile.ZIP_STORED
    name_len, extra_len = struct.unpack("<HH", data[info.header_offset + 26:info.header_offset + 30])
    data[info.header_offset + 30 + name_len + extra_len + info.compress_size // 2] ^= 0xFF
    dest.write_bytes(data)
    return dest


def _assert_arrays(decoded: dict[str, np.ndarray], expected: dict) -> None:
    assert set(decoded) == set(expected)
    for key, arrays in expected.items():
        assert decoded[key] is not None, key
        want = np.array([np.nan if v is None else v for v in arrays["values"]], dtype=np.float32)
        assert decoded[key].dtype == np.float32, key
        np.testing.assert_array_equal(decoded[key], want, err_msg=key)
        if "written" in arrays:
            written = np.array([np.nan if v is None else v for v in arrays["written"]], dtype=np.float32)
            finite = ~np.isnan(written)
            error = np.abs(decoded[key][finite].astype(np.float64) - written[finite].astype(np.float64))
            assert np.all(error <= arrays["bound"] + np.spacing(np.abs(written[finite]))), key

# ------------------------- TESTS: SAMPLE DATA -------------------------------------------------------------------------

@allure.story("Readable files")
@allure.title("Reads {case} as expected")
@pytest.mark.parametrize("case", READABLE)
def test_reads_case(case: str) -> None:
    """Open a readable sample file with pngt.open() and read every section it holds: the header's contents, session
    data, and for lap telemetry the version, session, sensors, drivers, each driver's laps, every array of every
    lap, and the environment sensors and their telemetry.

    Expected: each matches the case's expected.json, arrays value for value after rounding to float32. A field or
    array expected.json doesn't mention is None, and environment sensors it doesn't mention are none."""
    expected = EXPECTED[case]
    with pngt.open(_path(case)) as f:
        _assert_fields(dataclasses.asdict(f.contents), expected["contents"])
        _assert_same(f.session_data(), expected["session_data"])
        if not f.contents.lap_telemetry:
            with pytest.raises(pngt.SectionNotPresentError):
                _ = f.session
            return

        assert f.version == expected["version"]
        _assert_fields(_session_view(f.session), expected["session"])
        _assert_fields(_sensors_view(f.sensors), expected["sensors"])
        _assert_fields([dataclasses.asdict(d) for d in f.drivers], expected["drivers"])
        for driver, laps in expected["laps"].items():
            _assert_fields([dataclasses.asdict(lap) for lap in f.laps(int(driver))], laps)
        for lap_id, arrays in expected["telemetry"].items():
            driver, lap = map(int, lap_id.split("/"))
            row = f.lap(driver, lap)
            # A column no reader knows yet is only read when asked for, by the key expected.json names
            _assert_arrays({**{key: row.get_sensor(key) for key in arrays}, **_all_arrays(f, row)}, arrays)
        _assert_fields(_sensors_view(f.environment_sensors), expected.get("environment_sensors", {}))
        keys = ("frame_id", *f.environment_sensors)
        environment_telemetry = {key: f.environment_telemetry.get_sensor(key) for key in keys}
        if expected.get("environment_telemetry") is None:
            assert environment_telemetry == {"frame_id": None}
        else:
            _assert_arrays(environment_telemetry, expected["environment_telemetry"])


@allure.story("Rejected files")
@allure.title("Rejects {case}")
@pytest.mark.parametrize("case", REJECTED)
def test_rejects_case(case: str) -> None:
    """Open a sample file that breaks the spec with pngt.open(), and when the case says the break is in a lap, read
    every array of that lap, or when it says it is in the environment telemetry, read that.

    Expected: the error the case names, raised where it says: on opening, or only when the lap's arrays or the
    environment telemetry are read."""
    expected = EXPECTED[case]
    error = getattr(pngt, expected["error"])
    if expected["at"] == "open":
        with pytest.raises(error):
            pngt.open(_path(case))
        return
    if expected["at"] == "environment_telemetry":
        with pngt.open(_path(case)) as f:
            with pytest.raises(error):
                f.environment_telemetry.get_sensor("frame_id")
        return
    driver, lap_number = map(int, expected["lap"].split("/"))
    with pngt.open(_path(case)) as f:
        lap = f.lap(driver, lap_number)
        with pytest.raises(error):
            _all_arrays(f, lap)


@allure.story("Sample data")
@allure.title("Every sample file has its expected.json, and the reverse")
def test_sample_data_is_complete() -> None:
    """List the sample data folder.

    Expected: every .pngt has a .json beside it, every .json a .pngt, and there are readable and rejected cases."""
    pngt_files = {path.stem for path in SAMPLE_DIR.glob("*.pngt")}
    assert pngt_files == set(EXPECTED)
    assert READABLE and REJECTED and WITH_LAPS

# ------------------------- TESTS: READ API ----------------------------------------------------------------------------

@allure.story("Laps")
@allure.title("lap() and the matching laps() entry hold the same row and values, on {case}")
@pytest.mark.parametrize("case", ["same_lap_v1", "same_lap_v2"])
def test_lap_and_laps_hold_the_same_lap(case: str) -> None:
    """For every driver, list the laps with laps() and look each one up with lap(), by driver and by driver_index.

    Expected: each call gives a new Lap, equal to the laps() entry in its laps.json fields and in every array."""
    with pngt.open(_path(case)) as f:
        for driver in f.drivers:
            for listed in f.laps(driver):
                for looked_up in (f.lap(driver, listed.lap_number), f.lap(driver.driver_index, listed.lap_number)):
                    assert isinstance(looked_up, pngt.Lap) and looked_up is not listed and looked_up != listed
                    assert _row(looked_up) == _row(listed)
                    expected = _all_arrays(f, listed)
                    for key, values in _all_arrays(f, looked_up).items():
                        np.testing.assert_array_equal(values, expected[key], err_msg=key)


@allure.story("Laps")
@allure.title("A laps.json row without its lap file is not a lap")
def test_lap_row_without_telemetry_is_left_out() -> None:
    """Open lap_row_without_telemetry, whose driver 0 laps.json lists laps 1 and 2 but which holds no file for lap 1.

    Expected: laps(0) lists lap 2 only, is_lap_available(0, 1) is False, and lap(0, 1) raises LapNotFoundError
    with [2] available. The session best, lap 2, is a lap."""
    with pngt.open(_path("lap_row_without_telemetry")) as f:
        assert [lap.lap_number for lap in f.laps(0)] == [2]
        assert f.is_lap_available(0, 2) and not f.is_lap_available(0, 1)
        with pytest.raises(pngt.LapNotFoundError) as exc:
            f.lap(0, 1)
        assert (exc.value.driver_index, exc.value.lap, exc.value.available) == (0, 1, [2])
        best = f.session.laps.session_best
        assert f.is_lap_available(best.driver_index, best.lap_number)


@allure.story("Laps")
@allure.title("A driver whose laps.json rows all lack a lap file has no laps")
def test_driver_folder_without_lap_files(tmp_path: Path) -> None:
    """Copy restricted_driver without driver 1's only lap file, so driver 1 keeps its folder and laps.json row.

    Expected: driver 1 is not available, laps(1) is [], lap(1, 1) raises LapNotFoundError with nothing available,
    and an unlisted driver's DriverNotFoundError lists only driver 0 as available."""
    path = _copy_without("restricted_driver", tmp_path / "copy.pngt", {"drivers/01/lap_001.npz"})
    with pngt.open(path) as f:
        assert not f.is_driver_available(1) and not f.is_lap_available(1, 1)
        assert f.laps(1) == []
        with pytest.raises(pngt.LapNotFoundError) as exc:
            f.lap(1, 1)
        assert (exc.value.driver_index, exc.value.lap, exc.value.available) == (1, 1, [])
        with pytest.raises(pngt.DriverNotFoundError) as exc:
            f.lap(7, 1)
        assert exc.value.available == [0]


@allure.story("Sensors")
@allure.title("Every lap holds every sensor and the columns of its version, num_points long, on {case}")
@pytest.mark.parametrize("case", WITH_LAPS)
def test_every_lap_holds_every_sensor(case: str) -> None:
    """Read lap_distance, lap_time_ms, frame_id where the file has it, and each key of f.sensors from every lap.

    Expected: each is a float32 array of the lap's num_points samples. f.sensors lists none of the first three."""
    with pngt.open(_path(case)) as f:
        assert not set(COLUMNS) & set(f.sensors)
        for driver, lap_number in _lap_ids(case):
            lap = f.lap(driver, lap_number)
            for key, values in _all_arrays(f, lap).items():
                assert values.dtype == np.float32 and values.shape == (lap.num_points,), key


@allure.story("Columns")
@allure.title("frame_id on {case}: {frames}")
@pytest.mark.parametrize(("case", "frames"), [
    ("same_lap_v1", None),
    ("same_lap_v2", None),
    ("v3_without_frame_id", None),
    ("v3_session", [1000, 1001, 1002, 1003, 1004, 1005, 1006, 1007]),
])
def test_frame_id(case: str, frames: list) -> None:
    """Read frame_id from driver 0's lap 1 of a version 1 and a version 2 file, a version 3 file without the column,
    and an ordinary version 3 file.

    Expected: None in the first three, and the recorded frames in the last, as whole numbers."""
    with pngt.open(_path(case)) as f:
        read = f.lap(0, 1).get_sensor("frame_id")
    assert (None if read is None else read.tolist()) == frames


@allure.story("Columns")
@allure.title("frame_id lines up the samples of two drivers")
def test_frame_id_is_shared_by_drivers() -> None:
    """Read frame_id and lap_distance from lap 1 of drivers 0 and 1 of v3_session, who drove it in the same frames.

    Expected: the same frames in both laps, at each driver's own distances."""
    with pngt.open(_path("v3_session")) as f:
        first, second = f.lap(0, 1), f.lap(1, 1)
        assert first.get_sensor("frame_id").tolist() == second.get_sensor("frame_id").tolist()
        assert first.get_sensor("lap_distance").tolist() != second.get_sensor("lap_distance").tolist()


@allure.story("Columns")
@allure.title("A column no reader knows yet can be read, and is not listed as a sensor")
def test_unknown_column_is_readable() -> None:
    """Open v3_unknown_hidden_column, whose manifest lists later_column in mandatory_channels.

    Expected: the file opens, get_sensor("later_column") returns its values, and f.sensors doesn't list it."""
    with pngt.open(_path("v3_unknown_hidden_column")) as f:
        assert "later_column" not in f.sensors
        assert f.lap(0, 1).get_sensor("later_column").tolist() == [20.0, 20.5, 21.0, 21.5, 22.0, 22.5, 23.0, 23.5]


@allure.story("Sample data")
@allure.title("A field expected.json doesn't mention must be null: {value}")
@pytest.mark.parametrize(("value", "passes"), [(None, True), (0, False), (False, False), ("rain", False)])
def test_unmentioned_field_must_be_null(value, passes: bool) -> None:
    """Compare a lap with an extra `weather` field, at the top and nested in a list, with an expectation that
    doesn't mention it.

    Expected: equal only when the extra field is None. 0 and False are real values, so they fail."""
    actual = {"lap_number": 1, "weather": value, "parts": [{"id": 2, "weather": value}]}
    expected = {"lap_number": 1, "parts": [{"id": 2}]}
    assert (_without_new_nulls(actual, expected) == expected) is passes


@allure.story("Sensors")
@allure.title("get_sensor() returns None for a key the manifest doesn't list")
@pytest.mark.parametrize("key", ["no.such.sensor", "Speed", ""])
def test_get_sensor_unknown_key_is_none(key: str) -> None:
    """Ask a lap of same_lap_v2 for a key its manifest doesn't list: an unknown one, a miscased one, and ''.

    Expected: None, not an error."""
    with pngt.open(_path("same_lap_v2")) as f:
        assert f.lap(0, 1).get_sensor(key) is None


@allure.story("Sensors")
@allure.title("get_sensor() decodes a key once and returns the same array after")
def test_get_sensor_caches_each_key() -> None:
    """Read speed from one lap of same_lap_v2 twice.

    Expected: the same array object each time."""
    with pngt.open(_path("same_lap_v2")) as f:
        lap = f.lap(0, 1)
        first = lap.get_sensor("speed")
        assert lap.get_sensor("speed") is first


@allure.story("Missing drivers and laps")
@allure.title("Unknown, restricted and stored drivers, by lap(), laps() and the availability checks")
def test_missing_drivers_and_laps() -> None:
    """Open restricted_driver: drivers 0 and 1 with laps 1 and 2 and laps 1, and driver 5, listed with restricted
    telemetry and no folder. Driver 7 isn't listed.

    Expected: driver 7 raises DriverNotFoundError from lap() and laps(), with drivers 0 and 1 available, and both
    checks are False. Driver 5's laps() is [], its checks are False, and lap() raises LapNotFoundError with nothing
    available. Driver 0's lap 99 raises LapNotFoundError with laps 1 and 2 available."""
    with pngt.open(_path("restricted_driver")) as f:
        for call in (lambda: f.lap(7, 1), lambda: f.laps(7)):
            with pytest.raises(pngt.DriverNotFoundError) as exc:
                call()
            assert (exc.value.driver_index, exc.value.available) == (7, [0, 1])
        assert not f.is_driver_available(7) and not f.is_lap_available(7, 1)

        assert f.laps(5) == []
        assert not f.is_driver_available(5) and not f.is_lap_available(5, 1)
        with pytest.raises(pngt.LapNotFoundError) as exc:
            f.lap(5, 1)
        assert (exc.value.driver_index, exc.value.lap, exc.value.available) == (5, 1, [])

        assert f.is_driver_available(0) and f.is_lap_available(0, 2) and not f.is_lap_available(0, 99)
        with pytest.raises(pngt.LapNotFoundError) as exc:
            f.lap(0, 99)
        assert (exc.value.driver_index, exc.value.lap, exc.value.available) == (0, 99, [1, 2])
        assert all(issubclass(e, pngt.PngtError) for e in (pngt.DriverNotFoundError, pngt.LapNotFoundError))


@allure.story("Drivers")
@allure.title("Drivers by index, the player, and laps by driver")
def test_drivers_and_their_laps() -> None:
    """Open restricted_driver: drivers 0, 1 and restricted 5, recorded by driver 0. Look drivers up by driver_index
    and read laps by index and by driver.

    Expected: drivers[i] is the driver with that driver_index and player is driver 0. laps() and lap() give the
    same laps for an index or a driver. drivers[i] raises DriverNotFoundError for an index the file doesn't list,
    with every listed driver available, restricted driver 5 included."""
    with pngt.open(_path("restricted_driver")) as f:
        assert [d.driver_index for d in f.drivers] == [0, 1, 5]
        assert len(f.drivers) == 3 and 5 in f.drivers and 7 not in f.drivers
        assert f.drivers[5].driver_index == 5 and not f.drivers[5].is_telemetry_public
        assert f.drivers.player == f.drivers[0]
        assert [_row(lap) for lap in f.laps(f.drivers.player)] == [_row(lap) for lap in f.laps(0)]
        assert len(f.laps(0)) == 2
        assert _row(f.lap(f.drivers[0], 2)) == _row(f.lap(0, 2))
        with pytest.raises(pngt.DriverNotFoundError) as exc:
            _ = f.drivers[7]
        assert (exc.value.driver_index, exc.value.available) == (7, [0, 1, 5])


@allure.story("Drivers")
@allure.title("No player in a file that doesn't name one")
def test_player_is_none_when_unknown() -> None:
    """Open older_optional_fields_absent, whose session.json has no player_index.

    Expected: drivers.player is None, and the drivers are still listed."""
    with pngt.open(_path("older_optional_fields_absent")) as f:
        assert f.drivers.player is None
        assert len(f.drivers) == 2


@allure.story("Section-aware reads")
@allure.title("A session-data-only file opens, and its lap reads raise SectionNotPresentError")
def test_session_data_only_file_opens() -> None:
    """Open session_data_only, which holds session data and no lap telemetry, and touch every lap-telemetry part of
    the handle.

    Expected: it opens, session_data() returns the stored JSON, and session, drivers, sensors, manifest, lap(),
    laps() and both availability checks each raise SectionNotPresentError naming lap_telemetry."""
    with pngt.open(_path("session_data_only")) as f:
        assert not f.contents.lap_telemetry
        _assert_same(f.session_data(), EXPECTED["session_data_only"]["session_data"])
        for call in (lambda: f.session, lambda: f.drivers, lambda: f.sensors, lambda: f.manifest,
                     lambda: f.lap(0, 1), lambda: f.laps(0), lambda: f.is_driver_available(0),
                     lambda: f.is_lap_available(0, 1)):
            with pytest.raises(pngt.SectionNotPresentError) as exc:
                call()
            assert exc.value.section == "lap_telemetry"


@allure.story("Recipes")
@allure.title("Fastest valid lap's speed trace in a few lines")
def test_fastest_valid_lap_speed_trace() -> None:
    """Find the player's fastest valid lap in header_no_contents and read its speed trace, as a script would.

    Expected: lap 2 (89.5 s, the faster of the player's two valid laps), with a float32 speed trace as long as its
    lap_distance."""
    with pngt.open(_path("header_no_contents")) as f:
        best = min((lap for lap in f.laps(f.drivers.player) if lap.valid), key=lambda lap: lap.lap_time_ms)
        speed, distance = best.get_sensor("speed"), best.get_sensor("lap_distance")
    assert best.lap_number == 2
    assert speed.dtype == np.float32 and speed.shape == distance.shape

# ------------------------- TESTS: PYTHON ONLY -------------------------------------------------------------------------

@allure.story("Closed files")
@allure.title("A lap read for the first time after close() raises FileClosedError")
def test_lap_after_close() -> None:
    """Read speed from driver 0's lap 1 of restricted_driver inside the `with` block, then after it read speed
    again, and then lap 2, which wasn't read before.

    Expected: lap 1's speed is still returned, and lap 2 raises FileClosedError, a PngtError."""
    with pngt.open(_path("restricted_driver")) as f:
        read, unread = f.lap(0, 1), f.lap(0, 2)
        speed = read.get_sensor("speed")
    assert read.get_sensor("speed") is speed
    with pytest.raises(pngt.FileClosedError):
        unread.get_sensor("speed")
    assert issubclass(pngt.FileClosedError, pngt.PngtError)


@allure.story("Closed files")
@allure.title("session_data() after close() raises FileClosedError")
def test_session_data_after_close() -> None:
    """Open session_data_only, close it, then call session_data().

    Expected: FileClosedError, not the zipfile error a closed archive raises."""
    f = pngt.open(_path("session_data_only"))
    f.close()
    with pytest.raises(pngt.FileClosedError):
        f.session_data()


@allure.story("Corrupted laps")
@allure.title("A lap entry that fails its zip CRC raises CorruptedTelemetryError")
def test_lap_entry_with_bad_crc(tmp_path: Path) -> None:
    """Copy same_lap_v2 with one byte of driver 0's lap 1 entry flipped, then read speed from that lap.

    Expected: the file opens, and get_sensor() raises CorruptedTelemetryError naming the driver and lap."""
    path = _corrupt_copy("same_lap_v2", tmp_path / "copy.pngt", "drivers/00/lap_001.npz")
    with pngt.open(path) as f:
        lap = f.lap(0, 1)
        with pytest.raises(pngt.CorruptedTelemetryError, match="driver_index 0, lap 1"):
            lap.get_sensor("speed")


@allure.story("Laps")
@allure.title("Laps compare by identity")
def test_laps_compare_by_identity() -> None:
    """Look up driver 0's lap 1 of same_lap_v2 twice, and put both in a set.

    Expected: the two Laps are not equal and the set holds both, though their laps.json fields match."""
    with pngt.open(_path("same_lap_v2")) as f:
        first, second = f.lap(0, 1), f.lap(0, 1)
    assert first == first and first != second and len({first, second}) == 2


@allure.story("Sensors")
@allure.title("get_sensor() arrays are read-only")
def test_get_sensor_arrays_are_read_only() -> None:
    """Write into a speed array get_sensor() returned.

    Expected: ValueError, so a caller can't change what the next get_sensor() returns."""
    with pngt.open(_path("same_lap_v2")) as f:
        speed = f.lap(0, 1).get_sensor("speed")
    with pytest.raises(ValueError):
        speed[0] = 0.0


@allure.story("Environment telemetry")
@allure.title("Environment telemetry arrays are read-only, and the environment sensors aren't lap sensors")
def test_environment_telemetry_is_read_only_and_apart_from_laps() -> None:
    """Open v3_session, which has environment sensors, and read its environment telemetry and a lap.

    Expected: each environment telemetry array is read-only. The environment sensors are not in f.sensors, and a lap
    returns None for their keys."""
    with pngt.open(_path("v3_session")) as f:
        arrays = [f.environment_telemetry.get_sensor(key) for key in ("frame_id", *f.environment_sensors)]
        assert all(not array.flags.writeable for array in arrays)
        assert not set(f.environment_sensors) & set(f.sensors)
        assert all(f.lap(0, 1).get_sensor(key) is None for key in f.environment_sensors)


@allure.story("Environment telemetry")
@allure.title("A file without environment sensors has no environment telemetry")
def test_no_environment_telemetry() -> None:
    """Open v3_nan_samples, written without environment telemetry.

    Expected: environment_sensors is empty and environment_telemetry.get_sensor() returns None, for frame_id too."""
    with pngt.open(_path("v3_nan_samples")) as f:
        assert f.environment_sensors == {}
        assert f.environment_telemetry.get_sensor("frame_id") is None
