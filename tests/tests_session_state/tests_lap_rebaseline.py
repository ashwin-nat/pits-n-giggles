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

"""Per-lap re-baseline scenarios: what DataPerDriver.onLapStart moves to the line when an out lap becomes a flying
lap without a lap number change. That's the lap-0 snapshot, a fresh stint's starting wear and the per-lap stats.

Fuel, wear and ERS values are from test_data/f1_26_sp_quali_suzuka_multi_run.f1pcap: two runs, with a set change in
the garage between them.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import allure
import pytest

from lib.f1_types import SessionType24

from .harness import (FLYING, FP, GARAGE, IN_LAP, ON_TRACK, OUT_LAP, QUALI, RACE,
                      PlayerCar, title)
from .packet_helpers import ALL_FORMATS, FIRST_SOFT_IDX

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

RUN_1_SET, RUN_2_SET = FIRST_SOFT_IDX, FIRST_SOFT_IDX + 1

pytestmark = [allure.feature("Per-lap re-baseline"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def first_run(player_car: PlayerCar, session: SessionType24) -> None:
    """Run 1 on RUN_1_SET, in a session of type session: garage, out lap, flying lap 1, then the in lap on lap 2 and
    back to the garage. Lap 1 ends at 3.359 % wear."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.car_damage(1.429)
    await player_car.drive(FLYING, 1, 0.4, 2900.0, 5800.0)
    await player_car.car_damage(3.359)
    await player_car.drive(FLYING, 2, 0.3)
    await player_car.drive(IN_LAP, 2, 5636.8)
    await player_car.drive(GARAGE, 2, 185.7)
    await player_car.tyre_sets(RUN_1_SET)

# ------------------------- LAP 1 BASELINE -----------------------------------------------------------------------------

@allure.story("Lap-0 snapshot")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("Lap 1's fuel baseline is taken at the line, not in the garage")
async def test_lap_1_baseline_is_taken_at_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The lap-0 snapshot is first taken in the garage at 5.0 kg, before the fuel load shows. The out
    lap reaches the line at 5.685 kg, and lap 1 ends at 4.364 kg.

    Expected: the line retakes the lap-0 snapshot, so it holds 5.685 kg and lap 1 used 1.321 kg."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=5.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.car_status(fuel=7.0)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    assert player_car.fuel(0) == 5.0

    await player_car.car_status(fuel=5.685)
    await player_car.drive(FLYING, 1, 0.4, 2900.0, 5800.0)
    await player_car.car_status(fuel=4.364)
    await player_car.drive(FLYING, 2, 0.3)
    assert player_car.fuel(0) == 5.685
    assert round(player_car.fuel(0) - player_car.fuel(1), 3) == 1.321


@allure.story("Lap-0 snapshot")
@pytest.mark.parametrize("session", [RACE])
@title("A race's lap 1 baseline stays on the grid")
async def test_race_lap_1_baseline_stays_the_grid(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. The lap-0 snapshot is taken on the grid at 10.0 kg. The car is ON_TRACK from the grid onwards, as in
    f1_26_sp_race_suzuka_flashback_over_line, and lap 1 starts past the line.

    Expected: nothing in lap 1 is a lap start, so the lap-0 snapshot keeps the grid's 10.0 kg."""
    await player_car.session(session)
    await player_car.baseline(ON_TRACK, 184.1, fuel=10.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.car_status(fuel=9.9)
    await player_car.drive(ON_TRACK, 1, 500.0, 2900.0, 5800.0)
    await player_car.car_status(fuel=9.11)
    await player_car.drive(ON_TRACK, 2, 1.5)

    assert player_car.fuel(0) == 10.0
    assert player_car.fuel(1) == 9.11

# ------------------------- TYRE STINT START ---------------------------------------------------------------------------

@allure.story("Tyre stint start")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A fresh stint's starting wear moves to the line")
async def test_fresh_stint_starting_wear_moves_to_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The stint starts in the garage at 0.0 % wear, and the out lap reaches the line at 1.429 %.

    Expected: the stint's starting point becomes 1.429 %, and keeps its lap number (0)."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.car_damage(1.429)
    await player_car.drive(FLYING, 1, 0.4)

    assert player_car.stints() == [(RUN_1_SET, [(0, 1.429)])]


@allure.story("Tyre stint start")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A run on a new set re-baselines the new stint at the line")
async def test_run_on_a_new_set_rebaselines_the_new_stint(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali, as in f1_26_sp_quali_suzuka_multi_run. Run 1's flying lap 1 ends at 3.359 % wear, and the
    car goes back to the garage on lap 2. There the set is changed to a fresh one at 0.0 %. Run 2's out lap reaches
    the line at 1.648 %.

    On a weird track (Monaco) the change used to wait for a lap change as well, as a race pit stop does. A garage
    change never gets one at the line, so run 2's flying lap was finalised under run 1's stint.

    Expected: the change completes in the garage on either track. The new stint starts at lap 1's end with 0.0 %, and
    at the line its starting wear moves to 1.648 %, keeping that lap number. Run 1's stint is untouched."""
    with allure.step("Run 1 on its set: flying lap 1 ends at 3.359 %, then back to the garage on lap 2"):
        await first_run(player_car, session)
    with allure.step("Garage, lap 2: a fresh set is fitted, at 0.0 %"):
        await player_car.tyre_sets(RUN_2_SET)
        await player_car.car_damage(0.0)
    assert player_car.stints() == [(RUN_1_SET, [(0, 1.429), (1, 3.359)]), (RUN_2_SET, [(1, 0.0)])]

    with allure.step("Run 2's out lap reaches the line at 1.648 %"):
        await player_car.drive(OUT_LAP, 2, 222.0, 3000.0, 5809.7)
        await player_car.car_damage(1.648)
        await player_car.drive(FLYING, 2, 1.0)
    assert player_car.stints() == [(RUN_1_SET, [(0, 1.429), (1, 3.359)]), (RUN_2_SET, [(1, 1.648)])]


@allure.story("Tyre stint start")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A run on a used set keeps the previous lap's end as is")
async def test_run_on_a_used_set_keeps_the_previous_lap_end(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. A second run on run 1's set: the stint already has a completed lap. The second out lap reaches
    the line at 5.9 %.

    Expected: the stint history is unchanged. This is the accepted limit: the in lap's and out lap's wear stays in
    the stint."""
    await first_run(player_car, session)
    await player_car.drive(OUT_LAP, 2, 222.0, 3000.0, 5809.7)
    await player_car.car_damage(5.9)
    await player_car.drive(FLYING, 2, 1.0)

    assert player_car.stints() == [(RUN_1_SET, [(0, 1.429), (1, 3.359)])]


@allure.story("Tyre stint start")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A pending tyre change skips the stint re-baseline")
async def test_pending_tyre_change_skips_the_rebaseline(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. In the garage the wear reads 1.0 %, then a new set is detected but the CAR_DAMAGE that
    completes the change hasn't arrived when the out lap reaches the line.

    Expected: the old stint's starting point is not moved to 1.0 %, and no new stint has started."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.car_damage(1.0)
    await player_car.tyre_sets(RUN_2_SET)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.drive(FLYING, 1, 0.4)

    assert player_car.driver.m_pending_tyre_change is not None
    assert player_car.stints() == [(RUN_1_SET, [(0, 0.0)])]

# ------------------------- PER-LAP STATS ------------------------------------------------------------------------------

@allure.story("Per-lap stats")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("Top speed and ERS harvest restart at the line")
async def test_per_lap_stats_reset_at_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The out lap reaches 283 km/h and harvests 7.003 MJ through the MGU-K. The flying lap after the
    line tops out at 276 km/h and harvests 6.793 MJ.

    Expected: the flying lap's snapshot has its own 276 km/h and 6.793 MJ, not the out lap's."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0)
    await player_car.speed(283)
    await player_car.car_status(fuel=6.0, mguk_mj=7.003)
    await player_car.drive(OUT_LAP, 1, -1.2)

    await player_car.drive(FLYING, 1, 0.4, 2900.0)
    await player_car.speed(276)
    await player_car.car_status(fuel=5.0, mguk_mj=6.793)
    await player_car.drive(FLYING, 1, 5800.0)
    await player_car.drive(FLYING, 2, 0.3)

    snapshot = player_car.driver.m_per_lap_snapshots[1]
    assert snapshot.m_top_speed_kmph == 276
    assert round(snapshot.m_ers_harv_mguk_j / 1e6, 3) == 6.793

# ------------------------- SECOND CROSSING ----------------------------------------------------------------------------

@allure.story("Second crossing")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback onto the out lap makes the next crossing re-baseline again")
async def test_second_crossing_rebaselines_again(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The out lap reaches the line at 5.685 kg and 1.429 % wear, and the car is 149 m into the
    flying lap when a flashback lands back on the out lap. It reaches the line again at 5.702 kg and 1.411 %.

    Expected: the lap-0 snapshot and the stint's starting point hold the second crossing's values."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=RUN_1_SET)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.car_status(fuel=5.685)
    await player_car.car_damage(1.429)
    await player_car.drive(FLYING, 1, 0.4, 149.0)
    assert player_car.fuel(0) == 5.685

    await player_car.flashback(OUT_LAP, 1, -248.8)
    await player_car.drive(OUT_LAP, 1, -100.0, -1.2)
    await player_car.car_status(fuel=5.702)
    await player_car.car_damage(1.411)
    await player_car.drive(FLYING, 1, 0.4)

    assert player_car.fuel(0) == 5.702
    assert player_car.stints() == [(RUN_1_SET, [(0, 1.411)])]

# ------------------------- LATER RUN FUEL -----------------------------------------------------------------------------

async def garage_visit_between_runs(player_car: PlayerCar, session: SessionType24) -> None:
    """Car 22's fuel on laps 8 and 9 of test_data/f1_26_sp_fp_suzuka_career.f1pcap, as laps 2 and 3. Lap 2 ends at
    5.700 kg (overall frame 72089). 62.4 m into lap 3 the car goes back to the garage at 5.583 kg (72458), where the
    game sets the fuel to 8.220 kg (75607). The out lap stays on lap 3 and reaches the line at 6.855 kg (77089).
    Ends 1.2 m into the timed lap 3."""

    with allure.step("Run 1: laps 1 and 2, lap 2 ends at 5.700 kg"):
        await player_car.session(session)
        await player_car.baseline(GARAGE, 188.4, fuel=9.6, wear=0.0, fitted_idx=RUN_1_SET)
        await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
        await player_car.car_status(fuel=8.288)
        await player_car.drive(FLYING, 1, 0.4, 2900.0)
        await player_car.session_tick()
        await player_car.drive(FLYING, 1, 5800.0)
        await player_car.car_status(fuel=7.001)
        await player_car.drive(FLYING, 2, 0.3, 2900.0)
        await player_car.session_tick()
        await player_car.drive(FLYING, 2, 5800.0)
        await player_car.car_status(fuel=5.700)
        await player_car.drive(FLYING, 3, 1.2)

    with allure.step("Back to the garage 62.4 m into lap 3, and the fuel set to 8.220 kg there"):
        await player_car.car_status(fuel=5.583)
        await player_car.drive(GARAGE, 3, 62.4)
        await player_car.car_status(fuel=8.220)
        await player_car.drive(GARAGE, 3, 62.4)

    with allure.step("Run 2: the out lap reaches the line on lap 3 at 6.855 kg"):
        await player_car.drive(OUT_LAP, 3, 222.0, 3000.0, 5809.7)
        await player_car.car_status(fuel=6.855)
        await player_car.drive(FLYING, 3, 1.2)


async def finish_timed_lap_3(player_car: PlayerCar, end_fuel: float) -> None:
    """Drive the rest of the timed lap 3 and cross the line at end_fuel kg (5.607 kg in the recording, frame 82790).
    Ends 0.3 m into lap 4."""
    with allure.step(f"Timed lap 3 ends at {end_fuel} kg"):
        await player_car.drive(FLYING, 3, 2900.0)
        await player_car.session_tick()
        await player_car.drive(FLYING, 3, 5800.0)
        await player_car.car_status(fuel=end_fuel)
        await player_car.drive(FLYING, 4, 0.3)


def lap_start_fuel(player_car: PlayerCar, lap: int) -> float:
    """The fuel lap's snapshot says it started with, in kg to 0.001."""
    return round(player_car.driver.m_per_lap_snapshots[lap].m_lap_start.m_fuel_in_tank, 3)


def last_lap_fuel_used(player_car: PlayerCar) -> float:
    """The live last-lap fuel used, in kg to 0.001."""
    return round(player_car.driver.m_car_info.m_fuel_rate_recommender.fuel_used_last_lap, 3)


def fuel_rate(player_car: PlayerCar) -> float:
    """The live fuel rate, in kg a lap to 0.001."""
    return round(player_car.driver.m_car_info.m_fuel_rate_recommender.curr_fuel_rate, 3)


@allure.story("Later run fuel")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A timed lap after a garage visit is charged only its own fuel")
async def test_timed_lap_after_garage_visit_uses_its_own_fuel(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The out lap reaches the line at 8.288 kg, lap 1 ends at 7.001 kg and lap 2 at 5.700 kg. The
    car goes back to the garage 62.4 m into lap 3 and the game sets the fuel to 8.220 kg. The out lap reaches the line
    on lap 3 at 6.855 kg, and the timed lap 3 ends at 5.607 kg. Fuel values from
    test_data/f1_26_sp_fp_suzuka_career.f1pcap, overall frames 65863 to 82790.

    Expected: lap 3 started at 6.855 kg and used its timed lap's 1.248 kg, not 5.700 - 5.607 = 0.093 kg. Lap 2's
    snapshot keeps its real end, 5.700 kg. The fuel rate averages laps 1 to 3 from their own starts, 1.287, 1.301 and
    1.248 kg, so 1.279 kg a lap: lap 1 counts from the line, not from the garage's 9.6 kg."""
    await garage_visit_between_runs(player_car, session)
    await finish_timed_lap_3(player_car, 5.607)

    assert player_car.fuel(2) == 5.700
    assert lap_start_fuel(player_car, 3) == 6.855
    assert last_lap_fuel_used(player_car) == 1.248
    assert fuel_rate(player_car) == 1.279


@allure.story("Later run fuel")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("The save carries each lap's start fuel")
async def test_save_carries_lap_start_fuel(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The garage visit and timed lap 3 above, starting at 6.855 kg. The driver's JSON is what the
    save and the Fuel Usage tab read.

    Expected: per-lap-info has lap-start null for lap 0, which has no start, and {"fuel-in-tank": 6.855} for lap 3."""
    await garage_visit_between_runs(player_car, session)
    await finish_timed_lap_3(player_car, 5.607)

    per_lap = {entry["lap-number"]: entry for entry in player_car.driver.toJSON()["per-lap-info"]}
    assert per_lap[0]["lap-start"] is None
    assert {key: round(value, 3) for key, value in per_lap[3]["lap-start"].items()} == {"fuel-in-tank": 6.855}


@allure.story("Later run fuel")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback back over the line keeps the timed lap's start")
async def test_flashback_over_line_keeps_timed_lap_start(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The garage visit and timed lap 3 above, starting at 6.855 kg. 0.3 m into lap 4 a flashback
    lands back on lap 3 at 5700 m, and the car crosses the line again at 5.620 kg. A constructed sequence: no
    recording has a flashback over the line after a garage visit.

    Expected: lap 3 still started at 6.855 kg, and used 1.235 kg."""
    await garage_visit_between_runs(player_car, session)
    await finish_timed_lap_3(player_car, 5.607)
    await player_car.flashback(FLYING, 3, 5700.0)
    await player_car.car_status(fuel=5.620)
    await player_car.drive(FLYING, 4, 0.4)

    assert lap_start_fuel(player_car, 3) == 6.855
    assert last_lap_fuel_used(player_car) == 1.235


@allure.story("Later run fuel")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback back onto the out lap retakes the timed lap's start")
async def test_flashback_onto_out_lap_retakes_timed_lap_start(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. The garage visit above: the out lap reaches the line on lap 3 at 6.855 kg. 1.2 m into the
    timed lap a flashback lands back on the out lap at 5790 m, still lap 3, and the car reaches the line again at
    6.840 kg. The timed lap ends at 5.607 kg. A constructed sequence: no recording has a flashback onto an out lap
    after a garage visit.

    Expected: lap 3 started at the second crossing's 6.840 kg, and used 1.233 kg."""
    await garage_visit_between_runs(player_car, session)
    await player_car.flashback(OUT_LAP, 3, 5790.0)
    await player_car.car_status(fuel=6.840)
    await player_car.drive(OUT_LAP, 3, 5809.7)
    await player_car.drive(FLYING, 3, 1.2)
    await finish_timed_lap_3(player_car, 5.607)

    assert lap_start_fuel(player_car, 3) == 6.840
    assert last_lap_fuel_used(player_car) == 1.233


@allure.story("Later run fuel")
@pytest.mark.parametrize("session", [RACE])
@title("A race lap starts with the previous lap's end, across a flashback over the line")
async def test_race_lap_starts_with_previous_lap_end(player_car: PlayerCar, session: SessionType24) -> None:
    """Race, as in test_data/f1_26_sp_race_suzuka_flashback_over_line.f1pcap. The grid snapshot holds 10.0 kg, lap 1
    ends at 9.110 kg (overall frame 6481) and lap 2 at 7.813 kg (12115). A flashback lands back on lap 2 at 5749.6 m
    (12202), the car crosses the line again at 7.814 kg (12246), and lap 3 ends at 6.574 kg (18054).

    Expected: every lap starts with the previous lap's end, so lap 2's start is unchanged and lap 3 starts at the
    second crossing's 7.814 kg. Lap 3 used 1.240 kg."""
    with allure.step("Grid at 10.0 kg, lap 1 ends at 9.110 kg and lap 2 at 7.813 kg"):
        await player_car.session(session)
        await player_car.baseline(ON_TRACK, 184.1, fuel=10.0, wear=0.0, fitted_idx=RUN_1_SET)
        await player_car.drive(ON_TRACK, 1, 500.0, 2900.0)
        await player_car.session_tick()
        await player_car.drive(ON_TRACK, 1, 5800.0)
        await player_car.car_status(fuel=9.110)
        await player_car.drive(ON_TRACK, 2, 1.5, 2900.0)
        await player_car.session_tick()
        await player_car.drive(ON_TRACK, 2, 5749.6, 5800.0)
        await player_car.car_status(fuel=7.813)
        await player_car.drive(ON_TRACK, 3, 1.2)
    with allure.step("Flashback back onto lap 2 at 5749.6 m, and the line crossed again at 7.814 kg"):
        await player_car.flashback(ON_TRACK, 2, 5749.6)
        await player_car.car_status(fuel=7.814)
        await player_car.drive(ON_TRACK, 3, 1.0)
    with allure.step("Lap 3 ends at 6.574 kg"):
        await player_car.drive(ON_TRACK, 3, 2900.0)
        await player_car.session_tick()
        await player_car.drive(ON_TRACK, 3, 5800.0)
        await player_car.car_status(fuel=6.574)
        await player_car.drive(ON_TRACK, 4, 1.1)

    assert [lap_start_fuel(player_car, lap) for lap in (1, 2, 3)] == \
        [player_car.fuel(lap) for lap in (0, 1, 2)] == [10.0, 9.11, 7.814]
    assert last_lap_fuel_used(player_car) == 1.240
