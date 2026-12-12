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

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

import numpy as np

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

GEOMETRY_VERSION = 1  # same as GEOMETRY_VERSION in apps/lap-analyzer/src/lib/trackGeometry.ts
POINTS_PER_GATE = 4   # same as POINTS_PER_GATE in apps/lap-analyzer/src/lib/mapGeometry.ts

# -------------------------------------- TYPES -------------------------------------------------------------------------

class Point(NamedTuple):
    """World position in metres; z becomes screen y in the radar and in SVG."""
    x: float
    z: float

@dataclass(frozen=True, slots=True)
class TrackEdges:
    """Smoothed left and right white lines of one layout, as closed loops (the last point joins the first)."""
    left: List[Point]
    right: List[Point]  # same length as left, index-aligned
    source_year: int

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def _catmull_rom(a: float, b: float, c: float, d: float, t: float) -> float:
    t2 = t * t
    return 0.5 * (2 * b + (-a + c) * t + (2 * a - 5 * b + 4 * c - d) * t2 + (-a + 3 * b - 3 * c + d) * t2 * t)

def smooth_closed(points: List[Point], per_gate: int = POINTS_PER_GATE) -> List[Point]:
    """Closed Catmull-Rom through points, per_gate samples per span."""
    n = len(points)
    out: List[Point] = []
    for i in range(n):
        p0, p1, p2, p3 = points[(i - 1) % n], points[i], points[(i + 1) % n], points[(i + 2) % n]
        for k in range(per_gate):
            t = k / per_gate
            out.append(Point(_catmull_rom(p0.x, p1.x, p2.x, p3.x, t), _catmull_rom(p0.z, p1.z, p2.z, p3.z, t)))
    return out

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class TrackGeometryDatabase:
    """Loads c<n>.npz from track_dir on demand; caches by circuit number, misses included.

    get() returns None for no circuit, a missing file or another format version.
    A file that exists but cannot be read raises.
    """

    def __init__(self, track_dir: Path) -> None:
        self._track_dir = Path(track_dir)
        self._cache: Dict[int, Optional[TrackEdges]] = {}

    def get(self, circuit_num: Optional[int]) -> Optional[TrackEdges]:
        """The smoothed edges for circuit_num, or None when there are none to draw (circuit_num None included)."""
        if circuit_num is None:
            return None
        if circuit_num not in self._cache:
            self._cache[circuit_num] = self._load(circuit_num)
        return self._cache[circuit_num]

    def _load(self, circuit_num: int) -> Optional[TrackEdges]:
        path = self._track_dir / f"c{circuit_num}.npz"
        if not path.is_file():
            return None
        with np.load(path) as data:
            if int(data["version"]) != GEOMETRY_VERSION:
                return None
            edges = data["edges"]
            source_year = int(data["source_year"])
            # Columns 0, 2 and 3, 5 are left x, z and right x, z; y (elevation) is dropped.
            left = [Point(x, z) for x, z in edges[:, [0, 2]].tolist()]
            right = [Point(x, z) for x, z in edges[:, [3, 5]].tolist()]
        return TrackEdges(left=smooth_closed(left), right=smooth_closed(right), source_year=source_year)
