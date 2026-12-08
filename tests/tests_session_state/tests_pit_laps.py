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

"""Pit lap scenarios: which recorded laps are flagged as in-laps (ended in the pits) and out-laps (began in them).
The pit lane always crosses the start/finish line, so a stop spans two laps.

Pit sequences follow test_data/f1_26_sp_hungary_35_laps.f1pcap (race: the pit lane crosses the line) and
f1_25_mp_quali_sprint_austria_spec.f1pcap (quali).

Tests are only run against race sessions since FP/Quali don't have a "pit stop" in the traditional sense
The car is pulled into the garage and changes are made
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import allure
import pytest

from lib.f1_types import SessionType24

from .harness import FP, IN_LAP, ON_TRACK, QUALI, RACE, PlayerCar, title
from .packet_helpers import ALL_FORMATS, FIRST_SOFT_IDX

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

pytestmark = [allure.feature("Pit laps"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

NEITHER, IN, OUT = (False, False), (True, False), (False, True)

# ------------------------- RACE ---------------------------------------------------------------------------------------

@allure.story("Race")
@pytest.mark.parametrize("session", [RACE])
@title("A stop across the line is an in-lap then an out-lap")
async def test_stop_across_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. The car enters the pit lane late on lap 2, crosses the line in it, and leaves early on lap 3.

    Expected: lap 2 is an in-lap, lap 3 an out-lap, and laps 1 and 4 are neither."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 1, 1000.0, 3000.0)
    await player_car.drive(ON_TRACK, 2, 1.0, 1000.0)
    await player_car.drive(ON_TRACK, 2, 3000.0, 3200.0, in_pits=True)
    await player_car.drive(ON_TRACK, 3, 1.0, 200.0, in_pits=True)
    await player_car.drive(ON_TRACK, 3, 400.0, 3000.0)
    await player_car.drive(ON_TRACK, 4, 1.0)

    assert player_car.pit_flags() == {1: NEITHER, 2: IN, 3: OUT, 4: NEITHER}


@allure.story("Race")
@pytest.mark.parametrize("session", [RACE])
@title("A pit lane start is an out-lap only")
async def test_pit_lane_start(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. The car is in the pit lane at the start, so the lap 0 snapshot is taken there, then it joins the track.
    No recording has one, so the sequence is built.

    Expected: lap 1 is an out-lap, not an in-lap, and lap 2 is neither."""
    await player_car.session(session)
    await player_car.baseline(ON_TRACK, 100.0, fuel=100.0, wear=0.0, fitted_idx=FIRST_SOFT_IDX, in_pits=True)
    await player_car.drive(ON_TRACK, 1, 400.0, 3000.0)
    await player_car.drive(ON_TRACK, 2, 1.0)

    assert player_car.pit_flags() == {1: OUT, 2: NEITHER}

# ------------------------- PRACTICE AND QUALI -------------------------------------------------------------------------

@allure.story("Practice and quali")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("An unfinished in lap is flagged as an in-lap")
async def test_in_progress_in_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. A save is taken while the car is in the pit lane on its in lap, before the garage.

    Expected: the in-progress lap is an in-lap."""
    await player_car.session(session)
    await player_car.drive(IN_LAP, 2, 1.0, 2000.0)
    await player_car.drive(IN_LAP, 2, 3000.0, 3200.0, in_pits=True)

    assert player_car.pit_flags() == {2: IN}

# ------------------------- FLASHBACKS ---------------------------------------------------------------------------------

@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@title("A flashback to before pit entry clears the in-lap flag")
async def test_flashback_before_pit_entry(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. The car enters the pit lane on lap 2, then a flashback lands on the same lap before the entry and the car
    stays out.

    Expected: an in-lap before the flashback, neither after it."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 2, 1.0, 2000.0)
    await player_car.drive(ON_TRACK, 2, 3000.0, 3200.0, in_pits=True)
    assert player_car.pit_flags() == {2: IN}

    await player_car.flashback(ON_TRACK, 2, 2500.0)
    await player_car.drive(ON_TRACK, 2, 3000.0, 3200.0)
    await player_car.drive(ON_TRACK, 3, 1.0)
    assert player_car.pit_flags() == {2: NEITHER, 3: NEITHER}


@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@title("A flashback back across the line re-derives the earlier lap's flags")
@pytest.mark.parametrize("landing, expected", [(2500.0, NEITHER), (3100.0, IN)])
async def test_flashback_across_the_line(player_car: PlayerCar, session: SessionType24, landing: float,
                                         expected: tuple) -> None:
    """Race. Lap 2 ends in the pit lane and lap 3 starts in it (f1_26_sp_hungary_35_laps, car 1 rewinds like this).
    A flashback then lands on lap 2, either before the pit entry or after it.

    Expected: landing before the entry and staying out, lap 2 is neither. Landing in the pit lane, it stays an
    in-lap."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 2, 1.0, 2000.0)
    await player_car.drive(ON_TRACK, 2, 3000.0, 3200.0, in_pits=True)
    await player_car.drive(ON_TRACK, 3, 1.0, in_pits=True)
    assert player_car.pit_flags() == {2: IN, 3: OUT}

    in_pits = expected == IN
    await player_car.flashback(ON_TRACK, 2, landing, in_pits=in_pits)
    await player_car.drive(ON_TRACK, 2, 3250.0, in_pits=in_pits)
    await player_car.drive(ON_TRACK, 3, 1.0, in_pits=in_pits)
    assert player_car.pit_flags() == {2: expected, 3: (False, in_pits)}
