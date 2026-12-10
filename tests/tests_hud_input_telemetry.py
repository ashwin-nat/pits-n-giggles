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

"""Input telemetry overlay: freshness gate and the extra fields it reads from the data stream."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from typing import Optional

import allure
import pytest

from apps.hud.ui.hf_types import InputTelemetryData
from apps.hud.ui.overlays.input_telemetry.input_telemetry import _is_new_sample

pytestmark = allure.feature("Input telemetry overlay")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Freshness gate")
@allure.title("prev={prev}, curr={curr} -> new sample: {expected}")
@pytest.mark.parametrize("prev, curr, expected", [
    (None, 10, True),    # first packet
    (10, 10, False),     # repeat of the last packet (game paused)
    (10, 11, True),      # normal progress
    (10, 5, True),       # flashback: frame ids go backwards
    (10, None, True),    # no id available: never freeze the trace
    (None, None, True),
])
def test_is_new_sample(prev: Optional[int], curr: Optional[int], expected: bool):
    """Only a repeat of the previous frame id is dropped; everything else is drawn."""
    assert _is_new_sample(prev, curr) is expected


@allure.story("Stream parsing")
@allure.title("from_json reads frame id, lap distance and pit lane flag")
def test_from_json_reads_new_fields():
    """The three new stream keys land on the matching dataclass fields."""
    data = InputTelemetryData.from_json({
        "car-telemetry": {"throttle": 50, "brake": 0, "steering": -10, "rev-lights-percent": 1,
                          "frame-id": 42},
        "hud": {"circuit-position": 123.5, "in-pit-lane": True},
    })
    assert data.frame_id == 42
    assert data.lap_distance == 123.5
    assert data.in_pit_lane is True
