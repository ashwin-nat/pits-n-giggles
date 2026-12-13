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

import math
import os
import sys
from pathlib import Path

import allure
import numpy as np
import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from apps.dev_tools.extract_track_data import FORMAT_VERSION
from lib.track_geometry import (GEOMETRY_VERSION, POINTS_PER_GATE, Point,
                                TrackGeometryDatabase, smooth_closed)

pytestmark = [allure.epic("Track data"), allure.feature("Geometry loader")]

TRACK_DIR = Path(__file__).resolve().parents[1] / "assets" / "track-data"
SHIPPED = sorted(p.name for p in TRACK_DIR.glob("c*.npz"))


def _circle(n: int, radius: float = 100.0) -> list:
    return [Point(radius * math.cos(2 * math.pi * i / n), radius * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _write_npz(path: Path, gates: int = 10, version: int = GEOMETRY_VERSION) -> None:
    """A ring of gates, left line at r=100 and right at r=110, in the extractor's layout."""
    left, right = _circle(gates, 100.0), _circle(gates, 110.0)
    edges = np.array([[l.x, 0.0, l.z, r.x, 0.0, r.z] for l, r in zip(left, right)], dtype=np.float32)
    np.savez_compressed(path, edges=edges, frac=np.linspace(0, 1, gates, endpoint=False, dtype=np.float32),
                        version=np.int32(version), source_year=np.int32(25))


@allure.story("Shipped data")
@allure.title("Shipped geometry {file_name} loads as plain, finite points")
@pytest.mark.parametrize("file_name", SHIPPED)
def test_shipped_file_loads(file_name):
    """
    Every c<n>.npz in assets/track-data loads. Left and right each hold POINTS_PER_GATE points per gate, all
    finite, as plain Python floats (callers never see numpy types).
    """
    circuit = int(file_name[1:-len(".npz")])
    with np.load(TRACK_DIR / file_name) as data:
        gates = data["edges"].shape[0]
        source_year = int(data["source_year"])

    edges = TrackGeometryDatabase(TRACK_DIR).get(circuit)

    assert edges is not None
    assert len(edges.left) == len(edges.right) == POINTS_PER_GATE * gates
    for p in edges.left + edges.right:
        assert type(p.x) is float and type(p.z) is float
        assert math.isfinite(p.x) and math.isfinite(p.z)
    assert edges.source_year == source_year


@allure.story("Shipped data")
@allure.title("Loader and extractor agree on the format version")
def test_version_matches_extractor():
    """GEOMETRY_VERSION equals the FORMAT_VERSION that apps/dev_tools/extract_track_data.py writes."""
    assert GEOMETRY_VERSION == FORMAT_VERSION


@allure.story("Smoothing")
@allure.title("Smoothed loop passes through every input point ({per_gate} per gate)")
@pytest.mark.parametrize("per_gate", [1, 4, 7])
def test_smooth_passes_through_inputs(per_gate):
    """At k = 0 each span starts on its own input point (the Catmull-Rom interpolation property)."""
    points = _circle(12)

    out = smooth_closed(points, per_gate)

    assert len(out) == per_gate * len(points)
    for i, p in enumerate(points):
        assert out[i * per_gate] == pytest.approx(p)


@allure.story("Smoothing")
@allure.title("Mid-span samples are the Catmull-Rom midpoint")
def test_smooth_midpoint_matches_catmull_rom():
    """
    At t = 0.5 a Catmull-Rom span through p1 and p2 is (-p0 + 9 p1 + 9 p2 - p3) / 16. Checked on an irregular loop
    so a no-op smoother (repeating each input point) cannot pass. Expected: every span's middle sample matches.
    """
    points = [Point(0.0, 0.0), Point(10.0, 0.0), Point(15.0, 5.0), Point(12.0, 14.0), Point(3.0, 12.0),
              Point(-4.0, 6.0)]
    n = len(points)

    out = smooth_closed(points, per_gate=4)

    for i in range(n):
        p0, p1, p2, p3 = points[(i - 1) % n], points[i], points[(i + 1) % n], points[(i + 2) % n]
        expected = Point((-p0.x + 9 * p1.x + 9 * p2.x - p3.x) / 16, (-p0.z + 9 * p1.z + 9 * p2.z - p3.z) / 16)
        assert out[i * 4 + 2] == pytest.approx(expected)


@allure.story("Smoothing")
@allure.title("Smoothing is closed: rotating the input rotates the output")
def test_smooth_is_closed():
    """
    Starting the loop one point later gives the same curve started one span later, so the last span joins the
    last point to the first exactly like any other span.
    """
    points = _circle(9)

    out = smooth_closed(points)
    rotated = smooth_closed(points[1:] + points[:1])

    expected = out[POINTS_PER_GATE:] + out[:POINTS_PER_GATE]
    assert [c for p in rotated for c in p] == pytest.approx([c for p in expected for c in p])


@allure.story("Lookup")
@allure.title("A circuit without a file gives no edges")
def test_missing_file(tmp_path):
    """get() returns None when there is no c<n>.npz for the circuit."""
    assert TrackGeometryDatabase(tmp_path).get(7) is None


@allure.story("Lookup")
@allure.title("No circuit gives no edges")
def test_no_circuit(tmp_path):
    """
    get(None) returns None without touching the cache. The HUD sees circuit_num None while a new session's
    circuit has not arrived yet.
    """
    _write_npz(tmp_path / "c7.npz")
    db = TrackGeometryDatabase(tmp_path)

    assert db.get(None) is None
    assert db.get(7) is not None


@allure.story("Lookup")
@allure.title("A file with format version {version} gives no edges")
@pytest.mark.parametrize("version", [0, GEOMETRY_VERSION + 1])
def test_other_version(tmp_path, version):
    """A c<n>.npz written in another format version is not read and get() returns None."""
    _write_npz(tmp_path / "c7.npz", version=version)

    assert TrackGeometryDatabase(tmp_path).get(7) is None


@allure.story("Lookup")
@allure.title("An unreadable file raises")
def test_unreadable_file_raises(tmp_path):
    """The files are written by our extractor and shipped with the app, so a broken one surfaces as an error."""
    (tmp_path / "c7.npz").write_text("not an npz")

    with pytest.raises(ValueError):
        TrackGeometryDatabase(tmp_path).get(7)


@allure.story("Lookup")
@allure.title("A written file loads with its left and right lines")
def test_written_file_loads(tmp_path):
    """Left comes from columns x, z of the first three and right from the last three; elevation is dropped."""
    _write_npz(tmp_path / "c7.npz", gates=10)

    edges = TrackGeometryDatabase(tmp_path).get(7)

    assert edges is not None
    assert edges.source_year == 25
    assert edges.left[0] == pytest.approx(Point(100.0, 0.0))
    assert edges.right[0] == pytest.approx(Point(110.0, 0.0))


@allure.story("Cache")
@allure.title("A second lookup returns the cached edges")
def test_hit_is_cached(tmp_path):
    """The file is read once per circuit: the second get() returns the same object."""
    _write_npz(tmp_path / "c7.npz")
    db = TrackGeometryDatabase(tmp_path)

    assert db.get(7) is db.get(7)


@allure.story("Cache")
@allure.title("A miss is cached too")
def test_miss_is_cached(tmp_path):
    """A circuit with no file is not looked up again, even if the file appears later."""
    db = TrackGeometryDatabase(tmp_path)
    assert db.get(7) is None

    _write_npz(tmp_path / "c7.npz")

    assert db.get(7) is None
