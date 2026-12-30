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

"""Lap times MFD page: the colour of each time. The page is pure Python, so there is no QApplication or window."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import logging
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import allure
import pytest

from apps.hud.ui.overlays.mfd.pages.lap_times.lap_times import LapTimesPage
from lib.f1_types import LapHistoryData

pytestmark = [allure.epic("HUD"), allure.feature("Lap times page")]

# -------------------------------------- HELPERS -----------------------------------------------------------------------

PURPLE, GREEN, RED, WHITE = "magenta", "lime", "red", "#e0e0e0"


class FakePageItem:
    """Stands in for the page's QQuickItem, keeping the last value of each property."""

    def __init__(self) -> None:
        self.properties: Dict[str, Any] = {}

    def setProperty(self, name: str, value: Any) -> None:  # pylint: disable=invalid-name
        self.properties[name] = value


def s1_colours(laps: List[Tuple[int, bool]], best_s1_lap: int, fastest_s1_ms: int) -> List[str]:
    """The page's sector 1 colours, lap 1 first, for laps of (sector 1 time in ms, valid). best_s1_lap is the player's
    best sector 1 lap and fastest_s1_ms the session's fastest sector 1."""
    page = LapTimesPage(SimpleNamespace(logger=logging.getLogger(__name__), icons=None))
    item = FakePageItem()
    page._on_page_activated(item)  # pylint: disable=protected-access
    history = [LapHistoryData.from_values(s1_ms + 60_000, valid=valid, s1_time_ms=s1_ms, s2_time_ms=35_000,
                                          s3_time_ms=25_000) for s1_ms, valid in laps]
    # Activation already sent a blank table, so force the next one to carry every row and not just the changes
    page._differ.invalidate()  # pylint: disable=protected-access
    page.dispatch_event("stream_overlay_update", {"lap-time-history": {
        "fastest-lap-number": None, "fastest-s1-lap-number": best_s1_lap, "fastest-s2-lap-number": None,
        "fastest-s3-lap-number": None, "global-fastest-lap-ms": None, "global-fastest-s1-ms": fastest_s1_ms,
        "global-fastest-s2-ms": None, "global-fastest-s3-ms": None,
        "lap-time-history-data": [{"lap-number": num, **lap.toJSON()} for num, lap in enumerate(history, start=1)]}})
    rows = {row["lapText"]: row["s1Colour"] for row in item.properties["tableUpdate"]["rows"]}
    return [rows[str(num)] for num in range(1, len(laps) + 1)]

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Colours")
@allure.title("Sector colours: {case}")
@pytest.mark.parametrize("case, laps, best_s1_lap, fastest_s1_ms, expected", [
    ("session best, personal best and neither", [(29_000, True), (28_000, True)], 2, 28_000, [WHITE, PURPLE]),
    ("a rival holds the session best", [(29_000, True), (28_000, True)], 2, 27_000, [WHITE, GREEN]),
    ("session best over a minute", [(62_000, True), (61_000, True)], 2, 61_000, [WHITE, PURPLE]),
    ("same milliseconds, a minute apart", [(61_000, True), (1_000, True)], 2, 1_000, [WHITE, PURPLE]),
    ("invalid time ties the session best", [(28_000, True), (28_000, False)], 1, 28_000, [PURPLE, RED]),
    ("invalid time", [(28_000, True), (27_000, False)], 1, 28_000, [PURPLE, RED]),
])
def test_sector_colours(case: str, laps: List[Tuple[int, bool]], best_s1_lap: int, fastest_s1_ms: int,
                        expected: List[str]):
    """Two laps are shown, with the player's best sector 1 lap and the session's fastest sector 1 time.

    Expected: purple for a valid time equal to the session's fastest, green for the player's best, red for an invalid
    time, white for the rest. Sectors over a minute compare on their full time."""
    assert s1_colours(laps, best_s1_lap, fastest_s1_ms) == expected
