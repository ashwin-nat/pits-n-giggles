# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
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

import math
from typing import List, NamedTuple, Tuple

from lib.track_geometry import Point

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

class _CarDims(NamedTuple):
    width_m: float
    length_m: float

# Real-world car dimensions keyed by formula type string
_CAR_DIMENSIONS_M: dict[str, _CarDims] = {
    "F1 Modern":      _CarDims(2.00, 5.63),
    "F1 Classic":     _CarDims(2.00, 5.63),
    "F1 Generic":     _CarDims(2.00, 5.63),
    "F1 World":       _CarDims(2.00, 5.63),
    "F1 Elimination": _CarDims(2.00, 5.63),
    "Esports":        _CarDims(2.00, 5.63),
    "F2":             _CarDims(1.90, 5.285),
    "F2 2021":        _CarDims(1.90, 5.285),
    "F1 26":          _CarDims(1.90, 5.40), # width confirmed 1900mm per FIA 2026 regs; length is estimated (TODO: verify from FIA tech regs Article 2)
}
_DEFAULT_CAR_DIMENSIONS_M = _CarDims(2.00, 5.63)

# Radar display constants — single source of truth for both Python and QML.
# QML reads radarAreaRatio via a property set in post_setup so the canvas
# geometry and the Python coordinate projection always agree.
_RADAR_BASE_WIDTH = 300    # must match baseWidth in track_radar.qml
_RADAR_AREA_RATIO = 0.85   # must match the 0.85 factor in track_radar.qml
_RADAR_AREA_PX    = _RADAR_BASE_WIDTH * _RADAR_AREA_RATIO

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def car_px(formula_type: str, range_m: float) -> tuple[float, float]:
    """Return (width_px, length_px) scaled to the radar coordinate system."""
    dims = _CAR_DIMENSIONS_M.get(formula_type, _DEFAULT_CAR_DIMENSIONS_M)
    px_per_m = (_RADAR_AREA_PX / 2.0) / range_m
    return round(dims.width_m * px_per_m, 1), round(dims.length_m * px_per_m, 1)


def relative_position(dx: float, dz: float, ref_yaw: float) -> tuple[float, float]:
    """Rotate a world offset from the reference car into its frame: (rel_x right, rel_z forward)."""
    cos_yaw = math.cos(-ref_yaw)
    sin_yaw = math.sin(-ref_yaw)
    # Swap axes: use Z as the primary forward axis
    return dz * sin_yaw + dx * cos_yaw, dz * cos_yaw - dx * sin_yaw


def to_radar_coords(rel_x: float, rel_z: float, range_m: float) -> tuple[float, float]:
    # Match legacy QML projection exactly:
    #   radarArea.center + local offset where radarArea was inset in 300x300 root.
    # This resolves to root center while keeping radarArea-sized scaling.
    center = _RADAR_BASE_WIDTH / 2
    scale = (_RADAR_AREA_PX / 2) / range_m
    return center - rel_x * scale, center - rel_z * scale


def world_to_radar_affine(ref_x: float, ref_z: float, ref_yaw: float, range_m: float
                          ) -> tuple[float, float, float, float, float, float]:
    """(m11, m12, m21, m22, tx, ty) mapping world (x, z) to radar pixels, matching to_radar_coords."""
    center = _RADAR_BASE_WIDTH / 2
    k = (_RADAR_AREA_PX / 2) / range_m
    c = math.cos(ref_yaw)
    s = math.sin(ref_yaw)
    return (-k * c, k * s,
            -k * s, -k * c,
            center + k * (c * ref_x - s * ref_z),
            center + k * (c * ref_z + s * ref_x))


def edge_loops(left: List[Point], right: List[Point]) -> List[List[Point]]:
    """The two white lines as closed polylines: each side with its first point repeated at the end."""
    return [[*side, side[0]] for side in (left, right)]


def road_quads(left: List[Point], right: List[Point]) -> List[Tuple[Point, Point, Point, Point]]:
    """One quad per span (L_i, L_i+1, R_i+1, R_i), wrapping at the end. All wind the same way, so WindingFill
    unions them, including where the road crosses itself."""
    n = len(left)
    return [(left[i], left[(i + 1) % n], right[(i + 1) % n], right[i]) for i in range(n)]
