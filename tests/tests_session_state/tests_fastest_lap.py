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

"""The fastest lap's tyre, which the driver view shows next to the overall fastest lap: the one the lap was driven on."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Optional

import allure
import pytest

from lib.f1_types import SessionType24, VisualTyreCompound

from .harness import (FP, GARAGE, IN_LAP, LAP_TRACK_LENGTHS, ON_TRACK, OUT_LAP,
                      QUALI, RACE, PlayerCar, racing_status, title)
from .packet_helpers import ALL_FORMATS, classified, lap_time

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SOFT, MEDIUM, HARD = VisualTyreCompound.SOFT, VisualTyreCompound.MEDIUM, VisualTyreCompound.HARD

pytestmark = [allure.feature("Fastest lap"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def _drive_lap(car: PlayerCar, session: SessionType24, lap: int, compound: VisualTyreCompound) -> None:
    """A lap on compound, up to 10 m before its line."""
    length = LAP_TRACK_LENGTHS[car.track]
    for distance in (1.0, 200.0, length / 2, length - 10.0):
        await car.drive(racing_status(session), lap, distance)
        await car.car_status(fuel=50.0, compound=compound)


async def _stop_lap(car: PlayerCar, session: SessionType24, lap: int, old: VisualTyreCompound,
                    new: VisualTyreCompound) -> None:
    """A lap started on old, with new fitted during it: at a stop at its end in a race, else in the garage, which the
    car leaves on the same lap number."""
    length = LAP_TRACK_LENGTHS[car.track]
    with allure.step(f"Lap {lap}: {old} to {new}"):
        status = ON_TRACK if session == RACE else IN_LAP
        for distance in (1.0, length / 2):
            await car.drive(status, lap, distance)
            await car.car_status(fuel=50.0, compound=old)
        await car.drive(ON_TRACK if session == RACE else GARAGE, lap, length - 50.0, in_pits=True)
        await car.car_status(fuel=50.0, compound=new)
        if session != RACE:
            await car.drive(OUT_LAP, lap, length - 40.0)


async def _history(car: PlayerCar, *lap_times_ms: int) -> None:
    """The player's SESSION_HISTORY, with a valid lap for each time. 0 is the lap in progress."""
    done = [time_ms for time_ms in lap_times_ms if time_ms]
    await car.manager.inject(car.packets.session_history(
        car_idx=0, laps=[lap_time(time_ms, valid=True) for time_ms in lap_times_ms], session_uid=car.session_uid,
        best_lap=lap_times_ms.index(min(done)) + 1))


def _fastest_lap_tyre(car: PlayerCar) -> Optional[VisualTyreCompound]:
    """The overall fastest lap's tyre. The player is the only car with a lap, so it has to be theirs."""
    assert car.state.m_fastest_index == 0
    return car.driver.m_lap_info.m_best_lap_tyre

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Tyre")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("The fastest lap keeps its tyre when the driver changes tyres")
async def test_tyre_change_after_the_fastest_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Lap 1 on softs is the fastest. Mediums are fitted on lap 2, and a faster lap 3 is driven on them. Hards are fitted
    on lap 4. A SESSION_HISTORY comes after each step. As in f1_25_mp_fp_austria_full_spec (car 2, overall frame 30965),
    f1_25_mp_quali_sprint_austria_spec (car 1, 10537), and, for the player's own best lap, f1_25_sp_aus_5lap_1stop.

    Expected: soft until lap 3 is done, then medium, whatever is fitted."""
    with allure.step("Lap 1 on softs is the fastest"):
        await player_car.session(session)
        await _drive_lap(player_car, session, 1, SOFT)
        await player_car.drive(racing_status(session), 2, 1.0)
        await _history(player_car, 90000, 0)
        assert _fastest_lap_tyre(player_car) == SOFT

    with allure.step("Mediums fitted on lap 2, then lap 3 on them up to the line"):
        await _stop_lap(player_car, session, 2, SOFT, MEDIUM)
        await _history(player_car, 90000, 0)
        assert _fastest_lap_tyre(player_car) == SOFT, "mediums fitted"
        await _drive_lap(player_car, session, 3, MEDIUM)
        await _history(player_car, 90000, 110000, 0)
        assert _fastest_lap_tyre(player_car) == SOFT, "a lap on mediums, not done yet"

    with allure.step("Lap 3 done and the fastest, then hards fitted on lap 4"):
        await player_car.drive(racing_status(session), 4, 1.0)
        await _history(player_car, 90000, 110000, 89000, 0)
        assert _fastest_lap_tyre(player_car) == MEDIUM, "faster lap on mediums"
        await _stop_lap(player_car, session, 4, MEDIUM, HARD)
        await _history(player_car, 90000, 110000, 89000, 0)
        assert _fastest_lap_tyre(player_car) == MEDIUM, "hards fitted"


@allure.story("Tyre")
@pytest.mark.parametrize("session", [RACE])
@title("A fastest lap on the last lap has its tyre before the final classification")
async def test_fastest_lap_on_the_last_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. The last lap is the fastest. The car crosses the line and stays on its lap number, and SESSION_HISTORY names
    the lap as the best before the final classification: 31 s before, for car 2 in f1_25_sp_qatar_flashback_1stop (from
    overall frame 10130).

    Expected: medium, the last lap's tyre, before and after the final classification."""
    with allure.step("Last lap on mediums is the fastest, over the line and still on lap 2"):
        await player_car.session(session)
        await _drive_lap(player_car, session, 1, SOFT)
        await _drive_lap(player_car, session, 2, MEDIUM)
        await player_car.drive(ON_TRACK, 2, 1.0)
        await _history(player_car, 90000, 89000)
        assert _fastest_lap_tyre(player_car) == MEDIUM, "before the final classification"

    with allure.step("Final classification, then another session history"):
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=2), session_uid=player_car.session_uid))
        await _history(player_car, 90000, 89000)

    assert _fastest_lap_tyre(player_car) == MEDIUM, "after the final classification"


@allure.story("Tyre")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("A fastest lap from before the app was started has no tyre")
async def test_fastest_lap_from_before_the_app_started(player_car: PlayerCar, session: SessionType24) -> None:
    """The first packets seen are on lap 4, on mediums, and lap 2 is the fastest. As in f1_26_mp_austria_quali_partial.

    Expected: no tyre, since it isn't known."""
    await player_car.session(session)
    await _drive_lap(player_car, session, 4, MEDIUM)
    await _history(player_car, 91000, 89000, 90000, 0)

    assert _fastest_lap_tyre(player_car) is None
