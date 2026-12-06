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
import zipfile
from pathlib import Path

import allure
import numpy as np
import pytest

# PNGT_MODULE=pngt runs these against an installed `pngt` package instead of the source
pngt = importlib.import_module(os.environ.get("PNGT_MODULE", "lib.pngt"))
DriverNotFoundError = pngt.DriverNotFoundError
InvalidManifestError = pngt.InvalidManifestError
SectionNotPresentError = pngt.SectionNotPresentError
UnsupportedVersionError = pngt.UnsupportedVersionError
decode_lap = pngt.decode_lap
parse_manifest = pngt.parse_manifest

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parent / "pngt_sample_data"
EXPECTED = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(SAMPLE_DIR.glob("*.json"))}
READABLE = [name for name, expected in EXPECTED.items() if "error" not in expected]
REJECTED = [name for name, expected in EXPECTED.items() if "error" in expected]
WITH_LAPS = [name for name in READABLE if EXPECTED[name].get("telemetry")]
REJECTED_AT_LAP = [name for name in REJECTED if EXPECTED[name]["at"] == "lap"]

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature(".pngt sample data")]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def _path(case: str) -> Path:
    return SAMPLE_DIR / f"{case}.pngt"


def _assert_same(actual, expected) -> None:
    """Equal as JSON text, so 1 and true differ, as they do for a JavaScript reader."""
    assert json.dumps(actual, sort_keys=True, indent=1) == json.dumps(expected, sort_keys=True, indent=1)


def _session_view(session: pngt.ParsedSessionMetadata) -> dict:
    view = dataclasses.asdict(session)
    view["session_uid"] = str(view["session_uid"])
    return view


def _lap_ids(case: str) -> list[tuple[int, int]]:
    return [tuple(map(int, lap_id.split("/"))) for lap_id in EXPECTED[case]["telemetry"]]


def _raw_manifest(case: str) -> bytes:
    """manifest.json as stored, as a web server hands it to a client beside the lap bytes."""
    with zipfile.ZipFile(_path(case)) as zf:
        return zf.read("manifest.json")


def _raw_lap(case: str, driver: int, lap: int) -> bytes:
    """A lap's .npz entry as stored."""
    with zipfile.ZipFile(_path(case)) as zf:
        return zf.read(f"drivers/{driver:02d}/lap_{lap:03d}.npz")


def _assert_arrays(decoded: dict[str, np.ndarray], expected: dict) -> None:
    assert set(decoded) == set(expected)
    for key, arrays in expected.items():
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
    data, and for lap telemetry the version, session, sensors, drivers, each driver's laps and every lap's arrays.

    Expected: each matches the case's expected.json, arrays value for value after rounding to float32."""
    expected = EXPECTED[case]
    with pngt.open(_path(case)) as f:
        _assert_same(dataclasses.asdict(f.contents), expected["contents"])
        _assert_same(f.session_data(), expected["session_data"])
        if not f.contents.lap_telemetry:
            with pytest.raises(SectionNotPresentError):
                _ = f.session
            return

        assert f.version == expected["version"]
        _assert_same(_session_view(f.session), expected["session"])
        _assert_same({key: {"label": s.label, "unit": s.unit, "type": s.type.value, "should_display": s.should_display,
                            "range": s.range} for key, s in f.sensors.items()}, expected["sensors"])
        _assert_same([dataclasses.asdict(d) for d in f.drivers], expected["drivers"])
        for driver, laps in expected["laps"].items():
            _assert_same([dataclasses.asdict(lap) for lap in f.laps(int(driver))], laps)
        for lap_id, arrays in expected["telemetry"].items():
            driver, lap = map(int, lap_id.split("/"))
            _assert_arrays(f.read_lap(driver, lap), arrays)


@allure.story("Lap bytes on their own")
@allure.title("Decodes {case}'s lap bytes away from the archive, with its manifest")
@pytest.mark.parametrize("case", WITH_LAPS)
def test_decodes_lap_bytes_with_manifest(case: str) -> None:
    """Take each lap's .npz bytes and manifest.json as stored, as a web client receives them, parse the manifest
    with parse_manifest() and the file's version, and decode each lap with decode_lap().

    Expected: the arrays expected.json lists for the lap, as reading it from the file gives."""
    manifest = parse_manifest(_raw_manifest(case), EXPECTED[case]["version"])
    for lap_id, arrays in EXPECTED[case]["telemetry"].items():
        driver, lap = map(int, lap_id.split("/"))
        _assert_arrays(decode_lap(_raw_lap(case, driver, lap), manifest), arrays)


@allure.story("Lap bytes on their own")
@allure.title("decode_lap() rejects {case}'s lap bytes")
@pytest.mark.parametrize("case", REJECTED_AT_LAP)
def test_decode_lap_rejects_bad_lap_bytes(case: str) -> None:
    """Take the bad lap's .npz bytes and manifest.json from a sample file whose break is in a lap, and decode them
    with decode_lap(), away from the archive.

    Expected: CorruptedTelemetryError naming the lap bytes, as reading the lap from the file raises. It is also a
    ValueError, which decode_lap() raised before 0.2.0."""
    with zipfile.ZipFile(_path(case)) as zf:
        version = json.loads(zf.read("header.json"))["version"]
    manifest = parse_manifest(_raw_manifest(case), version)
    driver, lap = map(int, EXPECTED[case]["lap"].split("/"))
    with pytest.raises(pngt.CorruptedTelemetryError, match="in lap bytes:") as exc:
        decode_lap(_raw_lap(case, driver, lap), manifest)
    assert isinstance(exc.value, ValueError)


@allure.story("Rejected files")
@allure.title("Rejects {case}")
@pytest.mark.parametrize("case", REJECTED)
def test_rejects_case(case: str) -> None:
    """Open a sample file that breaks the spec with pngt.open(), and when the case says the break is in a lap, read
    that lap.

    Expected: the error the case names, raised where it says: on opening, or only when the lap is read."""
    expected = EXPECTED[case]
    error = getattr(pngt, expected["error"])
    if expected["at"] == "open":
        with pytest.raises(error):
            pngt.open(_path(case))
        return
    driver, lap = map(int, expected["lap"].split("/"))
    with pngt.open(_path(case)) as f, pytest.raises(error):
        f.read_lap(driver, lap)


@allure.story("Sample data")
@allure.title("Every sample file has its expected.json, and the reverse")
def test_sample_data_is_complete() -> None:
    """List the sample data folder.

    Expected: every .pngt has a .json beside it, every .json a .pngt, and there are readable and rejected cases."""
    pngt_files = {path.stem for path in SAMPLE_DIR.glob("*.pngt")}
    assert pngt_files == set(EXPECTED)
    assert READABLE and REJECTED and WITH_LAPS

# ------------------------- TESTS: READ API ----------------------------------------------------------------------------

@allure.story("Sensor selection")
@allure.title("read_lap() and decode_lap() decode only the sensors asked for, on {case}")
@pytest.mark.parametrize("case", ["same_lap_v1", "same_lap_v2"])
def test_reads_only_the_sensors_asked_for(case: str) -> None:
    """Read each lap with sensors=[speed, a key no file holds], from the open file and from its bytes.

    Expected: lap_distance, lap_time_ms and speed come back, equal to a full read, and nothing else. A lone key
    string is refused with TypeError, since it would otherwise be read as a list of characters."""
    with pngt.open(_path(case)) as f:
        for driver, lap in _lap_ids(case):
            full = f.read_lap(driver, lap)
            for limited in (f.read_lap(driver, lap, sensors=["speed", "no.such.sensor"]),
                            decode_lap(_raw_lap(case, driver, lap), f.manifest, ["speed"])):
                assert set(limited) == {"lap_distance", "lap_time_ms", "speed"}
                for key, values in limited.items():
                    np.testing.assert_array_equal(values, full[key], err_msg=key)
            with pytest.raises(TypeError):
                f.read_lap(driver, lap, sensors="speed")


@allure.story("Drivers")
@allure.title("Drivers by index, the player, and a restricted driver's laps")
def test_drivers_and_their_laps() -> None:
    """Open restricted_driver: drivers 0, 1 and restricted 5, recorded by driver 0. Look drivers up by driver_index,
    read laps by index and by driver, and read a lap by its Lap.

    Expected: drivers[i] is the driver with that driver_index and player is driver 0. laps() gives the same list
    for an index or a driver, [] for restricted driver 5, and DriverNotFoundError for an index the file doesn't
    list, as does drivers[i]. A lap reads the same by number or by Lap."""
    with pngt.open(_path("restricted_driver")) as f:
        assert [d.driver_index for d in f.drivers] == [0, 1, 5]
        assert len(f.drivers) == 3 and 5 in f.drivers and 7 not in f.drivers
        assert f.drivers[5].driver_index == 5 and not f.drivers[5].is_telemetry_public
        assert f.drivers.player == f.drivers[0]
        assert f.laps(f.drivers.player) == f.laps(0) and len(f.laps(0)) == 2
        assert f.laps(5) == []
        for call in (lambda: f.drivers[7], lambda: f.laps(7)):
            with pytest.raises(DriverNotFoundError):
                call()
        lap = f.laps(0)[1]
        by_lap, by_number = f.read_lap(f.drivers[0], lap), f.read_lap(0, lap.lap_number)
        assert by_lap.keys() == by_number.keys()
        for key, values in by_lap.items():
            np.testing.assert_array_equal(values, by_number[key], err_msg=key)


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

    Expected: it opens, session_data() returns the stored JSON, and session, drivers, sensors, manifest, laps() and
    read_lap() each raise SectionNotPresentError naming lap_telemetry."""
    with pngt.open(_path("session_data_only")) as f:
        assert not f.contents.lap_telemetry
        _assert_same(f.session_data(), EXPECTED["session_data_only"]["session_data"])
        for call in (lambda: f.session, lambda: f.drivers, lambda: f.sensors, lambda: f.manifest,
                     lambda: f.laps(0), lambda: f.read_lap(0, 1)):
            with pytest.raises(SectionNotPresentError) as exc:
                call()
            assert exc.value.section == "lap_telemetry"


@allure.story("Lap bytes on their own")
@allure.title("parse_manifest() rejects version {version!r} for a version {file_version} manifest")
@pytest.mark.parametrize(("case", "file_version", "version", "error"), [
    ("same_lap_v2", 2, 3, "UnsupportedVersionError"),
    ("same_lap_v2", 2, True, "UnsupportedVersionError"),
    ("same_lap_v1", 1, 2, "InvalidManifestError"),
])
def test_parse_manifest_rejects_a_wrong_version(case: str, file_version: int, version, error: str) -> None:
    """Parse a sample file's manifest.json with a version other than its own: one no reader supports, a JSON true,
    and 2 for a version 1 manifest.

    Expected: UnsupportedVersionError for the unsupported ones, and InvalidManifestError for the version 1 manifest
    read as version 2, which has no mandatory_channels."""
    assert EXPECTED[case]["version"] == file_version
    with pytest.raises({"UnsupportedVersionError": UnsupportedVersionError,
                        "InvalidManifestError": InvalidManifestError}[error]):
        parse_manifest(_raw_manifest(case), version)


@allure.story("Lap bytes on their own")
@allure.title("parse_manifest() rejects text that is not a manifest")
@pytest.mark.parametrize("text", ["{not json", "[]", '{"sensors": []}'])
def test_parse_manifest_rejects_a_non_manifest(text: str) -> None:
    """Parse text that isn't a manifest: invalid JSON, a JSON array, and an object whose sensors isn't an object.

    Expected: InvalidManifestError each time."""
    with pytest.raises(InvalidManifestError):
        parse_manifest(text, 1)


@allure.story("Recipes")
@allure.title("Fastest valid lap's speed trace in a few lines")
def test_fastest_valid_lap_speed_trace() -> None:
    """Find the player's fastest valid lap in header_no_contents and read its speed trace, as a script would.

    Expected: lap 2 (89.5 s, the faster of the player's two valid laps), with a float32 speed trace as long as its
    lap_distance."""
    with pngt.open(_path("header_no_contents")) as f:
        best = min((lap for lap in f.laps(f.drivers.player) if lap.valid), key=lambda lap: lap.lap_time_ms)
        arrays = f.read_lap(f.drivers.player, best, sensors=["speed"])
    assert best.lap_number == 2
    assert arrays["speed"].dtype == np.float32 and arrays["speed"].shape == arrays["lap_distance"].shape

