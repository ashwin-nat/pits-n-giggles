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

"""Overtake mode per recorded lap, for every formula. Only F1_26 cars are on the 2026 regulations: the laps of any
other formula have no value. CAR_TELEMETRY_2 is format 2026 only.

The flag the packets carry changes at the activation line, before the finish line, so it already shows the next lap's
value at the end of a lap. At Spa it changes just after the finish line instead.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Optional

import allure
import pytest

from lib.f1_types import PacketSessionData, SessionType24
from lib.f1_types.packet_2_lap_data import LapData

from .harness import FLYING, FP, ON_TRACK, RACE, PlayerCar, title
from .packet_helpers import ALL_FORMATS, classified

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SECTOR2, SECTOR3 = LapData.Sector.SECTOR2, LapData.Sector.SECTOR3

F1_26 = PacketSessionData.FormulaType.F1_26
FORMULAS = PacketSessionData.FormulaType.declared_members()
EVERY_FORMULA = pytest.mark.parametrize("formula", FORMULAS)

pytestmark = allure.feature("Overtake mode")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def stored(formula: PacketSessionData.FormulaType, value: bool) -> Optional[bool]:
    """What a lap of formula stores when its F1_26 value would be value."""
    return value if formula == F1_26 else None

async def drive_lap(player_car: PlayerCar, lap: int, active: bool, next_active: bool) -> None:
    """A lap with overtake mode as active, which turns into next_active in sector 3."""
    await player_car.drive(ON_TRACK, lap, 0.6)
    await player_car.overtake(active)
    await player_car.drive(ON_TRACK, lap, 2900.0, sector=SECTOR2)
    await player_car.overtake(active)
    await player_car.drive(ON_TRACK, lap, 5800.0, sector=SECTOR3)
    await player_car.overtake(next_active)

# ------------------------- PER LAP ------------------------------------------------------------------------------------

@allure.story("Per lap")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@title("Each lap keeps its own overtake mode, not the next lap's, {formula.name}")
async def test_each_lap_keeps_its_own_overtake_mode(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Race. Lap 1 without overtake mode, lap 2 with it, lap 3 without. The flag changes to the next lap's value in
    sector 3 of each lap.

    Expected: off, on, off in F1_26, with lap 3 still in progress. No value in any other formula, which sends the flag
    off with 2026 regulations false, as on every frame of f1_26_sp_race_old_regs_spain and f1_26_sp_race_f2_austria."""
    await player_car.session(session, formula)
    await drive_lap(player_car, 1, False, True)
    await drive_lap(player_car, 2, True, False)
    await player_car.drive(ON_TRACK, 3, 0.6)
    await player_car.overtake(False)

    assert player_car.overtake_laps() == {lap: stored(formula, value)
                                          for lap, value in ((1, False), (2, True), (3, False))}


@allure.story("Per lap")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@pytest.mark.parametrize("active", [True, False])
@title("A flag that changes just after the line counts as {active}, {formula.name}")
async def test_flag_changing_after_the_line(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType, active: bool) -> None:
    """Race, as at Spa (f1_26_sp_0ai_spa_incomplete): the first sample of lap 2 still has lap 1's value, and the flag
    changes to lap 2's a few metres later.

    Expected: lap 2 is stored with the value after the change."""
    await player_car.session(session, formula)
    await drive_lap(player_car, 1, not active, not active)
    await player_car.drive(ON_TRACK, 2, 0.6)
    await player_car.overtake(not active)
    await player_car.drive(ON_TRACK, 2, 20.0)
    await player_car.overtake(active)
    await player_car.drive(ON_TRACK, 3, 0.6)

    assert player_car.overtake_laps()[2] is stored(formula, active)


@allure.story("Unknown")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@title("A lap first seen after sector 1 has no overtake mode value, {formula.name}")
async def test_lap_without_a_sector_1_sample(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Race. Recording starts in sector 2 of lap 3, with overtake mode on.

    Expected: lap 3 is stored with no value."""
    await player_car.session(session, formula)
    await player_car.drive(ON_TRACK, 3, 2900.0, sector=SECTOR2)
    await player_car.overtake(True)
    await player_car.drive(ON_TRACK, 3, 5800.0, sector=SECTOR3)
    await player_car.drive(ON_TRACK, 4, 0.6)

    assert player_car.overtake_laps()[3] is None


@allure.story("Unknown")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("formula", [formula for formula in FORMULAS if formula != F1_26])
@pytest.mark.parametrize("packet_format", [fmt for fmt in ALL_FORMATS if fmt < 2026], indirect=True)
@title("A game without CAR_TELEMETRY_2 stores no overtake mode, {formula.name}")
async def test_no_car_telemetry_2(player_car: PlayerCar, session: SessionType24,
                                  formula: PacketSessionData.FormulaType) -> None:
    """Race on a game older than 2026, which has no CAR_TELEMETRY_2 packet and no F1_26 formula. Two laps.

    Expected: both laps are stored with no value."""
    await player_car.session(session, formula)
    await player_car.drive(ON_TRACK, 1, 0.6, 2900.0)
    await player_car.drive(ON_TRACK, 1, 5800.0, sector=SECTOR3)
    await player_car.drive(ON_TRACK, 2, 0.6)

    assert player_car.overtake_laps() == {1: None, 2: None}

# ------------------------- LAP CUT-OFFS -------------------------------------------------------------------------------

@allure.story("Race end")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@title("The final lap keeps its overtake mode past the flag, {formula.name}")
async def test_final_lap_past_the_flag(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Race, as car 5 in f1_26_sp_race_suzuka_flashback_over_line. Lap 2 is the last: overtake mode on, off from
    sector 3. Past the flag the lap number stays 2 and the sector is 1 again. Then the final classification.

    Expected: lap 2 is stored as having had overtake mode."""
    await player_car.session(session, formula)
    await drive_lap(player_car, 1, False, True)
    await drive_lap(player_car, 2, True, False)
    await player_car.drive(ON_TRACK, 2, 0.6)
    await player_car.overtake(False)
    await player_car.manager.inject(player_car.packets.final_classification(
        classified(position=1, num_laps=2), session_uid=player_car.session_uid))

    assert player_car.overtake_laps()[2] is stored(formula, True)


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [FP])
@EVERY_FORMULA
@title("A session fast-forward does not carry the cut off lap's overtake mode over, {formula.name}")
async def test_session_fast_forward(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Practice. Overtake mode on in sector 1 of lap 4, then the session is skipped to its end: the car jumps to lap 10
    in sector 2 without reaching the line.

    Expected: lap 10 has no value."""
    await player_car.session(session, formula)
    await player_car.drive(FLYING, 4, 0.4)
    await player_car.overtake(True)
    await player_car.drive(FLYING, 4, 3253.0, sector=SECTOR2)
    await player_car.drive(FLYING, 10, 3254.0, 3255.0, sector=SECTOR2)

    assert player_car.overtake_laps()[10] is None

# ------------------------- FLASHBACKS ---------------------------------------------------------------------------------

@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@title("A rewind over the line, landing after sector 1, gives the redone lap its own value back, {formula.name}")
async def test_flashback_over_the_line(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Race. Lap 1 with overtake mode, lap 2 without. From sector 1 of lap 2 a flashback lands in sector 3 of lap 1,
    where no packet can set the value again, and the car crosses the line once more.

    Expected: lap 1 is still stored as having had overtake mode."""
    await player_car.session(session, formula)
    await drive_lap(player_car, 1, True, False)
    await player_car.drive(ON_TRACK, 2, 0.6)
    await player_car.overtake(False)

    await player_car.flashback(ON_TRACK, 1, 5800.0, sector=SECTOR3)
    await player_car.overtake(False)
    await player_car.drive(ON_TRACK, 2, 0.6)

    assert player_car.overtake_laps()[1] is stored(formula, True)


@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@EVERY_FORMULA
@title("A rewind into a lap that was never recorded leaves it without a value, {formula.name}")
async def test_flashback_into_an_unrecorded_lap(player_car: PlayerCar, session: SessionType24,
        formula: PacketSessionData.FormulaType) -> None:
    """Race. Recording starts in sector 1 of lap 3 with overtake mode on. A flashback lands in sector 3 of lap 2, and
    the car crosses the line again.

    Expected: lap 2 is stored with no value, not lap 3's."""
    await player_car.session(session, formula)
    await player_car.drive(ON_TRACK, 3, 0.6)
    await player_car.overtake(True)
    await player_car.flashback(ON_TRACK, 2, 5800.0, sector=SECTOR3, after=player_car.lap_data()[-1])
    await player_car.drive(ON_TRACK, 3, 0.6)

    assert player_car.overtake_laps()[2] is None
