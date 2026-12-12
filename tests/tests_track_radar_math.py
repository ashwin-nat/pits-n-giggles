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

import math
import os
import sys

import allure
import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from apps.hud.ui.overlays.track_radar._radar_math import (
    _RADAR_BASE_WIDTH, relative_position, to_radar_coords, world_to_radar_affine)

pytestmark = [allure.epic("HUD"), allure.feature("Track radar projection")]

CENTER = _RADAR_BASE_WIDTH / 2


def _apply(affine, x: float, z: float) -> tuple:
    m11, m12, m21, m22, tx, ty = affine
    return m11 * x + m12 * z + tx, m21 * x + m22 * z + ty


@allure.story("Road and cars agree")
@allure.title("Affine matches the car path at yaw {yaw} rad, range {range_m} m, ref {ref}")
@pytest.mark.parametrize("yaw", [0.0, 0.3, math.pi / 2, -math.pi / 2, math.pi, -math.pi + 0.01, 2.5])
@pytest.mark.parametrize("range_m", [5.0, 25.0, 35.0])
@pytest.mark.parametrize("ref", [(0.0, 0.0), (-312.5, 840.25)])
def test_affine_matches_car_path(yaw, range_m, ref):
    """The world-to-radar affine puts a world point where relative_position + to_radar_coords puts a car, so the road
    and the cars cannot drift apart. Expected: equal within 1e-6 px for several offsets around the ref car."""
    affine = world_to_radar_affine(ref[0], ref[1], yaw, range_m)
    for dx, dz in [(3.0, -7.0), (-12.5, 4.25), (0.0, 20.0), (-30.0, -30.0)]:
        rel_x, rel_z = relative_position(dx, dz, yaw)
        expected = to_radar_coords(rel_x, rel_z, range_m)
        actual = _apply(affine, ref[0] + dx, ref[1] + dz)
        assert actual == pytest.approx(expected, abs=1e-6)


@allure.story("Road and cars agree")
@allure.title("Ref car maps to the radar centre at yaw {yaw} rad")
@pytest.mark.parametrize("yaw", [0.0, 1.1, math.pi, -2.0])
def test_ref_car_maps_to_centre(yaw):
    """The reference car's own world position lands on the radar centre. Expected: (150, 150)."""
    ref = (-312.5, 840.25)
    affine = world_to_radar_affine(ref[0], ref[1], yaw, 25.0)
    assert _apply(affine, *ref) == pytest.approx((CENTER, CENTER), abs=1e-6)


@allure.story("Road and cars agree")
@allure.title("Affine is a rotation plus uniform scale, not a reflection, at yaw {yaw} rad")
@pytest.mark.parametrize("yaw", [0.0, 0.7, math.pi / 2, -2.0])
def test_affine_is_not_a_reflection(yaw):
    """The determinant is k squared. Expected: positive, so the road is not mirrored against the cars."""
    m11, m12, m21, m22, _, _ = world_to_radar_affine(10.0, 20.0, yaw, 25.0)
    assert m11 * m22 - m12 * m21 > 0
