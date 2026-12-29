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

"""Save viewer state: what the server makes of a loaded save."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from typing import Any, Dict, List, Tuple

import allure
import pytest

from apps.web.save_viewer_state import getTelemetryInfoFrom

pytestmark = [allure.epic("Web app"), allure.feature("Save viewer")]

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def time_trial_save(laps: List[Tuple[int, int]], best_lap_num: int) -> Dict[str, Any]:
    """A time trial save with only the fields the telemetry info reads. laps are (lap time in ms, valid flags)."""
    return {
        "game-year": 25,
        "packet-format": 2025,
        "session-info": {
            "track-id": "Monza", "session-type": "Time Trial", "track-temperature": 30, "air-temperature": 25,
            "total-laps": 1, "safety-car-status": "NO_SAFETY_CAR", "pit-speed-limit": 80,
            "weather-forecast-samples": [],
        },
        "classification-data": [{
            "driver-name": "Player",
            "current-lap": len(laps),
            "lap-data": {"current-lap-num": len(laps)},
            "per-lap-info": [],
            "session-history": {
                "best-lap-time-lap-num": best_lap_num,
                "lap-history-data": [{"lap-time-in-ms": lap_ms, "lap-valid-bit-flags": flags} for lap_ms, flags in laps],
            },
        }],
    }

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Time trial")
@allure.title("Saved time trial fastest lap: {case}")
@pytest.mark.parametrize("case, laps, best_lap_num, expected_ms", [
    ("game names the best lap", [(90_000, 15), (89_000, 15), (0, 15)], 2, 89_000),
    ("game sent 199", [(90_000, 15), (89_000, 15), (0, 15)], 199, 89_000),
    ("faster lap is invalid", [(90_000, 15), (86_000, 14), (0, 15)], 199, 90_000),
    ("no valid lap", [(86_000, 0), (0, 15)], 199, 0),
    ("no laps", [], 0, 0),
])
def test_time_trial_fastest_lap(case: str, laps: List[Tuple[int, int]], best_lap_num: int, expected_ms: int):
    """A time trial save is loaded. Its Session History names the best lap, or has the game's 199.

    Expected: the fastest lap is the fastest valid one, or 0 if there isn't one."""
    assert getTelemetryInfoFrom(time_trial_save(laps, best_lap_num))["fastest-lap-overall"] == expected_ms
