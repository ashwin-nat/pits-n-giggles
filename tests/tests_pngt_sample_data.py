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

"""lib/pngt against the sample data in tests/pngt_sample_data/, as that folder's README describes."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import dataclasses
import json
from pathlib import Path

import allure
import numpy as np
import pytest

import lib.pngt as pngt
from lib.pngt import (SectionNotPresentError, decode_lap, read_contents,
                      read_driver_laps, read_lap_npz_bytes,
                      read_lap_telemetry, read_manifest, read_session,
                      read_session_data)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).resolve().parent / "pngt_sample_data"
EXPECTED = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(SAMPLE_DIR.glob("*.json"))}
READABLE = [name for name, expected in EXPECTED.items() if "error" not in expected]
REJECTED = [name for name, expected in EXPECTED.items() if "error" in expected]
WITH_LAPS = [name for name in READABLE if EXPECTED[name].get("telemetry")]

pytestmark = [allure.epic("Lap telemetry recording"), allure.feature(".pngt sample data")]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def _path(case: str) -> Path:
    return SAMPLE_DIR / f"{case}.pngt"


def _assert_same(actual, expected) -> None:
    """Equal as JSON text, so 1 and true differ, as they do for a JavaScript reader."""
    assert json.dumps(actual, sort_keys=True, indent=1) == json.dumps(expected, sort_keys=True, indent=1)


def _open(path: Path) -> None:
    """Everything a reader checks when it opens a file: the header, and for lap telemetry the manifest and the
    session, driver and lap metadata."""
    if read_contents(path).has_lap_telemetry:
        parsed = read_session(path)
        read_manifest(path)
        for driver in parsed.drivers:
            read_driver_laps(path, driver.driver_index)


def _session_view(path: Path) -> dict:
    session = read_session(path).session
    view = dataclasses.asdict(session)
    view["session_uid"] = str(view["session_uid"])
    view["laps"] = {"count": view.pop("laps_count"), "session_best": view.pop("session_best")}
    return view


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

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Readable files")
@allure.title("Reads {case} as expected")
@pytest.mark.parametrize("case", READABLE)
def test_reads_case(case: str) -> None:
    """Open a readable sample file and read every section it holds: the header's contents, session data, and for lap
    telemetry the version, session, sensors, drivers, each driver's laps and every lap's arrays.

    Expected: each matches the case's expected.json, arrays value for value after rounding to float32."""
    path, expected = _path(case), EXPECTED[case]
    contents = read_contents(path)
    _assert_same({"lap_telemetry": contents.has_lap_telemetry, "session_data": contents.session_data_entry},
                 expected["contents"])
    if expected["session_data"] is None:
        with pytest.raises(SectionNotPresentError):
            read_session_data(path)
    else:
        _assert_same(read_session_data(path), expected["session_data"])
    if not contents.has_lap_telemetry:
        with pytest.raises(SectionNotPresentError):
            read_session(path)
        return

    parsed = read_session(path)
    assert read_manifest(path).version == expected["version"]
    _assert_same(_session_view(path), expected["session"])
    _assert_same({s.key: {"label": s.label, "unit": s.unit, "type": s.type.value, "should_display": s.should_display,
                          "range": s.range} for s in parsed.sensors}, expected["sensors"])
    _assert_same([dataclasses.asdict(d) for d in parsed.drivers], expected["drivers"])
    for driver, laps in expected["laps"].items():
        _assert_same([dataclasses.asdict(lap) for lap in read_driver_laps(path, int(driver))], laps)
    for lap_id, arrays in expected["telemetry"].items():
        driver, lap = map(int, lap_id.split("/"))
        _assert_arrays(read_lap_telemetry(path, driver, lap), arrays)


@allure.story("Lap bytes on their own")
@allure.title("Decodes {case}'s lap bytes away from the archive, with its manifest")
@pytest.mark.parametrize("case", WITH_LAPS)
def test_decodes_lap_bytes_with_manifest(case: str) -> None:
    """Take each lap's .npz bytes as stored and the file's manifest, as a web client receives them, and decode the lap
    with decode_lap().

    Expected: the same arrays as reading the lap from the file."""
    path = _path(case)
    manifest = read_manifest(path)
    for lap_id, arrays in EXPECTED[case]["telemetry"].items():
        driver, lap = map(int, lap_id.split("/"))
        _assert_arrays(decode_lap(read_lap_npz_bytes(path, driver, lap), manifest), arrays)


@allure.story("Rejected files")
@allure.title("Rejects {case}")
@pytest.mark.parametrize("case", REJECTED)
def test_rejects_case(case: str) -> None:
    """Open a sample file that breaks the spec, and when the case says the break is in a lap, read that lap.

    Expected: the error the case names, raised where it says: on opening, or only when the lap is read."""
    path, expected = _path(case), EXPECTED[case]
    error = getattr(pngt, expected["error"])
    if expected["at"] == "open":
        with pytest.raises(error):
            _open(path)
        return
    _open(path)
    driver, lap = map(int, expected["lap"].split("/"))
    with pytest.raises(error):
        read_lap_telemetry(path, driver, lap)


@allure.story("Sample data")
@allure.title("Every sample file has its expected.json, and the reverse")
def test_sample_data_is_complete() -> None:
    """List the sample data folder.

    Expected: every .pngt has a .json beside it, every .json a .pngt, and there are readable and rejected cases."""
    pngt_files = {path.stem for path in SAMPLE_DIR.glob("*.pngt")}
    assert pngt_files == set(EXPECTED)
    assert READABLE and REJECTED and WITH_LAPS
