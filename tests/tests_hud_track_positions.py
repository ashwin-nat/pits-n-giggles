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

"""Circuit info bar: the cars it draws (CircuitPosData) and their team colours (get_team_color)."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Any, Dict, Optional

import allure
import pytest

from apps.hud.common import TEAM_COLOR_DEFAULT, get_team_color
from apps.hud.ui.hf_types import CarTrackPosition, CircuitPosData

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

pytestmark = [allure.feature("Circuit info other cars")]

# F1 teams on the 2023 to 2026 grids, as the backend names them
GRID_TEAMS = [
    "Red Bull Racing", "Red Bull Racing '26", "Ferrari", "Ferrari '26", "Mercedes", "Mercedes '26",
    "McLaren", "Mclaren", "Mclaren '26", "Aston Martin", "Aston Martin '26", "Alpine", "Alpine '26",
    "Alpha Tauri", "Alfa Romeo", "Haas", "Haas '26", "Williams", "Williams '26", "Sauber", "VCARB", "RB", "RB '24",
    "Audi '26", "Cadillac '26",
]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def motion(index: int, distance: Optional[float], *, team: str = "Ferrari", pitting: bool = False,
           dnf: str = "") -> Dict[str, Any]:
    """One motion[] entry of the stream overlay message, with only the keys CircuitPosData reads."""
    return {"index": index, "lap-distance": distance, "is-pitting": pitting, "dnf-status": dnf, "team": team}


def positions(*cars: Dict[str, Any], ref_index: int = 0) -> CircuitPosData:
    """The overlay message with these cars, read as the circuit info bar reads it."""
    return CircuitPosData.from_json({"ref-index": ref_index, "motion": list(cars)})

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Which cars are drawn")
@allure.title("A car with {reason} is not drawn")
@pytest.mark.parametrize("reason, hidden", [
    pytest.param("no lap distance", motion(1, None), id="no-distance"),
    pytest.param("a pit lane status", motion(1, 500.0, pitting=True), id="pitting"),
    pytest.param("a DNF status", motion(1, 500.0, dnf="DNF"), id="dnf"),
    pytest.param("a DSQ status", motion(1, 500.0, dnf="DSQ"), id="dsq"),
])
def test_hidden_cars(reason: str, hidden: Dict[str, Any]) -> None:
    """The player and one other car, where the other car has the given reason to be left out.

    Expected: only the player is drawn.
    """
    data = positions(motion(0, 1000.0), hidden)

    assert data.cars == [CarTrackPosition(0, 1000.0, "Ferrari", True)]


@allure.story("Which cars are drawn")
@allure.title("The ref car is still drawn when it is {reason}")
@pytest.mark.parametrize("reason, ref", [
    pytest.param("in the pit lane", motion(0, 200.0, pitting=True), id="pitting"),
    pytest.param("retired", motion(0, 200.0, dnf="DNF"), id="dnf"),
])
def test_ref_car_kept(reason: str, ref: Dict[str, Any]) -> None:
    """The ref car is pitting or retired, with another car on track.

    Expected: both cars are drawn, so the ref car stays visible as it does today.
    """
    data = positions(ref, motion(1, 800.0))

    assert [car.is_ref for car in data.cars] == [False, True]


@allure.story("Which cars are drawn")
@allure.title("The ref car is the one at ref-index, not always the player")
def test_ref_car_is_ref_index() -> None:
    """Three cars with the spectated car being car 2.

    Expected: only car 2 is marked as the ref car.
    """
    data = positions(motion(0, 100.0, team="Ferrari"), motion(1, 200.0, team="Mercedes"),
                     motion(2, 300.0, team="Haas"), ref_index=2)

    assert [(car.team, car.is_ref) for car in data.cars] == [("Ferrari", False), ("Mercedes", False), ("Haas", True)]


@allure.story("Paint order")
@allure.title("Cars are in lap distance order with the ref car last, even when it is behind")
def test_paint_order() -> None:
    """The ref car is at 100 m, behind two cars at 900 m and 500 m that are listed out of order.

    Expected: 500 m, 900 m, then the ref car, so the ref car is painted on top.
    """
    data = positions(motion(1, 900.0), motion(0, 100.0), motion(2, 500.0))

    assert [(car.lap_distance, car.is_ref) for car in data.cars] == [(500.0, False), (900.0, False), (100.0, True)]


@allure.story("Team colours")
@allure.title("{team} is drawn in {colour}")
@pytest.mark.parametrize("team, colour", [
    pytest.param("Ferrari", "#e8002d", id="plain"),
    pytest.param("Ferrari '26", "#e8002d", id="season-suffix"),
    pytest.param("Ferrari 2020", "#e8002d", id="year-suffix"),
    pytest.param("Mclaren", "#ff8000", id="mclaren-lower-c"),
    pytest.param("McLaren", "#ff8000", id="mclaren-upper-l"),
    pytest.param("Red Bull Racing '24", "#3671c6", id="red-bull-suffix"),
    pytest.param("RB", "#6692ff", id="rb"),
    pytest.param("VCARB", "#6692ff", id="vcarb"),
    pytest.param("Audi '26", "#52e252", id="audi"),
    pytest.param("Cadillac '26", "#fbbf24", id="cadillac"),
    pytest.param("MY_TEAM", TEAM_COLOR_DEFAULT, id="my-team"),
    pytest.param("Art GP '24", TEAM_COLOR_DEFAULT, id="f2-team"),
    pytest.param("", TEAM_COLOR_DEFAULT, id="unknown"),
])
def test_team_color(team: str, colour: str) -> None:
    """A team name as the backend sends it.

    Expected: the team's colour, ignoring case and a season suffix, and grey for My Team, F2 and unknown teams.
    """
    assert get_team_color(team) == colour


@allure.story("Team colours")
@allure.title("{team} has a colour of its own")
@pytest.mark.parametrize("team", GRID_TEAMS)
def test_grid_teams_have_a_colour(team: str) -> None:
    """A team on the 2023 to 2026 grids.

    Expected: not the fallback grey, so a team missing from the table fails here and not on screen.
    """
    assert get_team_color(team) != TEAM_COLOR_DEFAULT
