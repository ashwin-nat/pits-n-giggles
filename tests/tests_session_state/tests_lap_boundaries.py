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

"""Lap boundary scenarios: which samples the lap recorder keeps, and under which lap, as the driver status and
lap number change. Recorder state is read from driver.m_tel_rec.export().

Lap distances are raw ones from F1 26 captures: negative on a first run's out lap, counting up past the line on a
later run's out lap.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import math
from typing import (Awaitable, Callable, Dict, List, NamedTuple, Optional,
                    Tuple)

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import (PacketSessionData, ResultStatus, SessionType24, TrackID,
                          VisualTyreCompound)
from lib.f1_types.packet_2_lap_data import LapData

from .harness import (ALL_SESSIONS, FLYING, FP, GARAGE, IN_LAP, LAP_TRACK_LENGTHS,
                      ON_TRACK, OUT_LAP, QUALI, RACE, TT, PlayerCar,
                      leaving_garage_status, racing_status, title)
from .packet_helpers import (ALL_FORMATS, FIRST_MEDIUM_IDX, FIRST_SOFT_IDX, car,
                             classified, lap_time)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------


pytestmark = [allure.feature("Lap boundaries"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- OUT LAP TO FLYING LAP ----------------------------------------------------------------------

@allure.story("Out lap to flying lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A first run's lap starts at the line, not the garage")
async def test_out_lap_to_flying_lap_starts_the_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. Garage, an out lap counting up from -5581 m to the line, then a flying lap. The sim keeps lap
    number 1 throughout and only flips the status from OUT_LAP to FLYING_LAP at the line.

    Expected: when lap 2 starts, lap 1 is stored holding only the flying lap's samples, from 0.6 m. No garage or out
    lap samples."""
    await player_car.session(session)
    await player_car.drive(GARAGE, 1, 228.7)                       # the frame-0 garage spot
    await player_car.drive(OUT_LAP, 1, -5581.1, -2900.0, -1.2)
    await player_car.drive(FLYING, 1, 0.6, 2900.0, 5800.0)         # same lap number: the sim only flips the status
    assert player_car.completed_laps() == {}

    await player_car.drive(FLYING, 2, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0]}, "lap 1 is stored when lap 2 starts"
    assert player_car.in_progress_lap() == (2, [0.6])


@allure.story("Out lap to flying lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A later run's out lap past the line doesn't eat the flying lap")
async def test_later_run_out_lap_wraps_at_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali, a later run. The out lap on lap 2 counts up past the line (222 m to 5809.7 m), then the flying
    lap starts on the same lap number at 1.0 m.

    Expected: lap 2 holds every flying lap sample. Before the fix, each one was below the out lap's 5809.7 m high-
    water mark and got dropped."""
    await player_car.session(session)
    await player_car.drive(OUT_LAP, 2, 222.0, 3000.0, 5809.7)      # a later run's out lap counts up past the line
    await player_car.drive(FLYING, 2, 1.0, 2900.0, 5800.0)
    await player_car.drive(FLYING, 3, 0.6)

    assert player_car.completed_laps() == {2: [1.0, 2900.0, 5800.0]}


@allure.story("Out lap to flying lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A 'flying lap' spawn into S3 starts the lap at the line, not at the spawn")
async def test_flying_lap_spawn_waits_for_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. From the garage, the car is teleported on its out lap from -5581 m to -1590 m (S3), then
    crosses the line onto a flying lap.

    Expected: the jump isn't a lap start, so the out lap keeps all its samples. The lap starts at the line, and lap 1
    holds only the flying lap."""
    await player_car.session(session)
    await player_car.drive(GARAGE, 1, -5581.2)
    await player_car.drive(OUT_LAP, 1, -5581.1, -1590.7, -800.0, -1.2)    # spawned straight into S3
    assert player_car.in_progress_lap() == (1, [-5581.1, -1590.7, -800.0, -1.2]), "the spawn is not a lap start"

    await player_car.drive(FLYING, 1, 0.6, 2900.0, 5800.0)
    assert player_car.in_progress_lap() == (1, [0.6, 2900.0, 5800.0])

    await player_car.drive(FLYING, 2, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0]}


@allure.story("Out lap to flying lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@pytest.mark.parametrize("status", [FLYING, IN_LAP])
@title("A lap whose timer resets a few frames after the line is recorded, {status}")
async def test_flying_lap_timer_resets_after_the_line(player_car: PlayerCar, session: SessionType24,
                                                      status: LapData.DriverStatus) -> None:
    """Practice or quali online, as in f1_26_mp_fp_baku_short (car 8, lap 1, overall frames 14622 to 14626). Another
    car's lap timer runs through its out lap. The status flips to FLYING_LAP at 1.1 m with the timer at 249010 ms, and
    the timer only resets four frames later, at 7.2 m. The car then finishes the lap. The status can also go straight
    to IN_LAP (f1_25_mp_coop_quali_australia, car 5, lap 2, overall frame 40207).

    Expected: the stored lap holds the samples from the reset on, and nothing before it."""
    await player_car.session(session)
    await player_car.drive_timed(OUT_LAP, 1, (-2900.0, 180_000), (-1.2, 248_990))
    await player_car.drive_timed(status, 1, (1.1, 249_010), (5.7, 249_060))
    await player_car.drive_timed(status, 1, (7.2, 16), (1500.0, 30_000), (3300.0, 60_000))
    await player_car.drive_timed(status, 2, (7.5, 16))

    assert player_car.completed_laps() == {1: [7.2, 1500.0, 3300.0]}

# ------------------------- IN LAPS ------------------------------------------------------------------------------------

@allure.story("In laps")
@pytest.mark.parametrize("session", [FP, QUALI])
@pytest.mark.parametrize(("where", "timer_before", "timer_after", "kept"), [
    ("offline", 98_565, 0, []), ("online", 18_876, 18_926, [0.1, 12.5])], ids=["offline", "online"])
@title("An in lap crossing the line in the pit lane is not a lap start, {where}")
async def test_in_lap_pit_lane_crossing_is_not_a_lap_start(
        player_car: PlayerCar, session: SessionType24, where: str, timer_before: int, timer_after: int,
        kept: List[float]) -> None:
    """Practice or quali. On an in lap, the pit lane takes the car over the line: lap distance wraps from 5809.8 m to
    0.1 m with no lap number change. Offline the lap timer goes to 0 there (f1_26_sp_quali_suzuka_multi_run, car 6),
    online it runs on (f1_25_mp_fp_austria_full_spec, car 6).

    Expected: the in-progress lap keeps its samples up to 5809.8 m, and online the pit lane ones after the line too.
    Nothing is stored as a completed lap."""
    await player_car.session(session)
    await player_car.drive(IN_LAP, 2, 3000.0, 5809.8, lap_time_ms=timer_before)
    await player_car.drive(IN_LAP, 2, 0.1, 12.5, lap_time_ms=timer_after)     # the pit lane, same lap number

    assert player_car.in_progress_lap() == (2, [3000.0, 5809.8, *kept])
    assert player_car.completed_laps() == {}


@allure.story("In laps")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("An in lap right after the line is not a second lap start")
async def test_in_lap_after_a_lap_change_is_not_a_lap_start(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. A flying lap 1 ends, lap 2 starts at 0.6 m, and the status flips to IN_LAP 3 m later.

    Expected: one lap change. Lap 1 is stored, and lap 2 keeps both its samples."""
    await player_car.session(session)
    await player_car.drive(FLYING, 1, 2900.0, 5800.0)
    await player_car.drive(FLYING, 2, 0.6)
    await player_car.drive(IN_LAP, 2, 3.0)

    assert player_car.completed_laps() == {1: [2900.0, 5800.0]}
    assert player_car.in_progress_lap() == (2, [0.6, 3.0])

# ------------------------- GARAGE -------------------------------------------------------------------------------------

@allure.story("Garage")
@pytest.mark.parametrize("session", [FP, QUALI, TT])
@title("Samples in the garage are not recorded")
async def test_garage_samples_are_not_recorded(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice, quali or time trial. IN_GARAGE packets at the garage spot's lap distances: +228.7 m on frame 0 and
    -5581.2 m after. Then the car leaves: on an out lap, or in time trial straight onto a flying lap.

    Expected: nothing is recorded in the garage. Recording starts with the first out lap sample, or in time trial at
    the line, when the lap timer starts."""
    await player_car.session(session)
    await player_car.drive(GARAGE, 1, 228.7, -5581.2)              # positive on frame 0, negative after
    assert player_car.in_progress_lap() is None
    assert player_car.completed_laps() == {}

    await player_car.drive(leaving_garage_status(session), 1, -5542.9, lap_time_ms=0)
    assert player_car.in_progress_lap() == (None if session == TT else (1, [-5542.9]))

    await player_car.drive(FLYING, 1, 0.6)
    assert player_car.in_progress_lap() == (1, [0.6])


@allure.story("Garage")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("Returning to the garage just after the line drops that lap")
async def test_garage_return_just_after_the_line_drops_the_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali (f1_26_sp_career_fp_singapore does this on lap 4). Lap 1 is done, lap 2 is 260 m in, then the
    car goes back to the garage. A second run follows: an out lap and a flying lap, both still on lap 2.

    Expected: the garage discards the first run's partial lap 2. The stored lap 2 holds only the second run's flying
    lap."""
    await player_car.session(session)
    await player_car.drive(FLYING, 1, 2900.0, 5800.0)
    await player_car.drive(FLYING, 2, 1.0, 130.0, 260.0)
    await player_car.drive(GARAGE, 2, -5581.2)
    assert player_car.in_progress_lap() is None, "the lap 2 started before the garage is discarded"

    await player_car.drive(OUT_LAP, 2, 222.0, 3000.0, 5809.7)
    await player_car.drive(FLYING, 2, 1.0, 2900.0, 5800.0)
    await player_car.drive(FLYING, 3, 0.6)
    assert player_car.completed_laps() == {1: [2900.0, 5800.0], 2: [1.0, 2900.0, 5800.0]}

# ------------------------- SESSION FAST-FORWARD -----------------------------------------------------------------------

# Found in FP recordings. Quali skips too (f1_25_mp_coop_quali_australia), with one-lap jumps only.

@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("Laps skipped by a session fast-forward are not saved")
async def test_session_fast_forward_finalises_no_skipped_laps(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. Seen in f1_26_mp_fp_baku_short (car 3, overall frame 64842) and
    f1_26_sp_career_fp_singapore (car 0, overall frame 51396).

    The car drives lap 1 (5.401 % tyre wear at the end), comes in on lap 2 and parks in the garage (8.039 %). Then the
    session is ended early and the game skips to its end: the car jumps to lap 7 while still in the garage, its tyre
    wear drops to 0 %, and the final classification says it did 6 laps.

    Expected: the car never drove laps 3 to 6, so nothing is saved for them: no lap snapshot, no tyre stint entry, no
    recorded lap. Tyre wear never goes down within a stint."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.car_damage(1.971)
    await player_car.drive(FLYING, 1, 0.4, 2900.0, 5800.0)
    await player_car.car_damage(5.401)
    await player_car.drive(IN_LAP, 2, 8.5, 2900.0)
    await player_car.car_damage(8.039)
    await player_car.drive(GARAGE, 2, 61.6, 58.5)
    with allure.step("Fast-forward: lap 7 in the garage, then 0.0 % wear, then 6 laps classified"):
        await player_car.drive(GARAGE, 7, 58.5)
        await player_car.car_damage(0.0)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=6), session_uid=player_car.session_uid))

    driven = {0, 1, 2}
    assert set(player_car.driver.m_per_lap_snapshots) <= driven
    assert set(player_car.completed_laps()) <= driven
    for _, samples in player_car.stints():
        assert {lap for lap, _ in samples} <= driven
        assert [wear for _, wear in samples] == sorted(wear for _, wear in samples), "wear went down in a stint"


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A car on track at a session fast-forward gets no saved lap it never drove")
async def test_session_fast_forward_on_track_finalises_no_skipped_laps(player_car: PlayerCar,
                                                                       session: SessionType24) -> None:
    """Practice or quali. Seen in f1_26_mp_fp_baku_short (car 18, overall frame 64842).

    The car drives laps 1 to 3 and is 3253 m into lap 4 when the session is skipped to its end. The car jumps to lap 10
    without going anywhere (3254 m, then 3255 m), and the final classification says it did 9 laps.

    Expected: the car never drove laps 5 to 9, so nothing is saved for them: no lap snapshot, no recorded lap."""
    await player_car.session(session)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    for lap in (1, 2, 3):
        await player_car.drive(FLYING, lap, 0.4, 2900.0, 5800.0)
    await player_car.drive(FLYING, 4, 0.4, 1500.0, 3253.0)
    with allure.step("Fast-forward: lap 10 at 3254 m, then 9 laps classified"):
        await player_car.drive(FLYING, 10, 3254.0, 3255.0)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=9), session_uid=player_car.session_uid))

    driven = {0, 1, 2, 3, 4}
    assert set(player_car.driver.m_per_lap_snapshots) <= driven
    assert set(player_car.completed_laps()) <= driven


@allure.story("Session fast-forward")
# No RACE: this starts from the garage and classifies one lap behind the landing. A race car starts on the grid and can
# be classified on the lap it lands on: see test_race_simulated_to_its_end_finalises_only_driven_laps
@pytest.mark.parametrize("session", [FP, QUALI])
@pytest.mark.parametrize("status, landing_lap", [(FLYING, 10), (IN_LAP, 5)], ids=["flying lap, 6 laps", "in lap, 1 lap"])
@title("A lap cut off by a session fast-forward is not saved as completed")
async def test_session_fast_forward_cut_off_lap_is_not_completed(player_car: PlayerCar, session: SessionType24,
                                                                 status: LapData.DriverStatus,
                                                                 landing_lap: int) -> None:
    """Practice or quali. The car drives laps 1 to 3 and is 3253 m into lap 4 when the session is skipped to its end.
    The lap number goes up, but the car never reaches the line (3253 m, then 3254 m). Then the final classification.
    Two cases: on a flying lap, jumping 6 laps (f1_26_mp_fp_baku_short car 18, overall frame 64842), and on an in lap,
    jumping 1 lap (car 7 in the same recording, and f1_25_mp_coop_quali_australia car 13, overall frame 48791).

    Expected: lap 4 was never finished, so it isn't saved as a completed lap and gets no lap snapshot, the same as
    when a car goes back to the garage mid-lap. A lap still in progress has the game's lap number."""
    await player_car.session(session)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    for lap in (1, 2, 3):
        await player_car.drive(FLYING, lap, 0.4, 2900.0, 5800.0)
    await player_car.drive(FLYING, 4, 0.4, 1500.0)
    await player_car.drive(status, 4, 3253.0)
    with allure.step(f"Fast-forward: lap {landing_lap} at 3254 m, then {landing_lap - 1} laps classified"):
        await player_car.drive(status, landing_lap, 3254.0, 3255.0)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=landing_lap - 1), session_uid=player_car.session_uid))

    assert set(player_car.completed_laps()) == {1, 2, 3}
    assert set(player_car.driver.m_per_lap_snapshots) <= {0, 1, 2, 3}
    in_progress = player_car.in_progress_lap()
    assert in_progress is None or in_progress[0] == landing_lap


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [FP, QUALI])
@pytest.mark.parametrize("landing_lap", [3, 7], ids=["1 lap", "5 laps"])
@title("A session fast-forward saves nothing for a car in the garage")
async def test_session_fast_forward_finalises_nothing_in_the_garage(player_car: PlayerCar, session: SessionType24,
                                                                    landing_lap: int) -> None:
    """Practice or quali. The car drives lap 1 (5.401 % tyre wear at the end), comes in on lap 2 and parks in the
    garage (8.039 %). Then the session is skipped to its end: the car moves to a later lap without leaving the garage,
    and the final classification follows. Two cases: 5 laps on (f1_26_mp_fp_baku_short car 3, overall frame 64842),
    and 1 lap on (the cars in the garage in f1_25_mp_coop_quali_australia, overall frame 48791).

    Expected: nothing is saved for lap 2, the same as when a session ends normally with the car in the garage. Lap
    snapshots and the tyre stint stop at lap 1."""
    await player_car.session(session)
    await player_car.baseline(GARAGE, 188.4, fuel=7.0, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(OUT_LAP, 1, -5588.3, -2900.0, -1.2)
    await player_car.car_damage(1.971)
    await player_car.drive(FLYING, 1, 0.4, 2900.0, 5800.0)
    await player_car.car_damage(5.401)
    await player_car.drive(IN_LAP, 2, 8.5, 2900.0)
    await player_car.car_damage(8.039)
    await player_car.drive(GARAGE, 2, 61.6, 58.5)
    with allure.step(f"Fast-forward: lap {landing_lap} in the garage, then {landing_lap - 1} laps classified"):
        await player_car.drive(GARAGE, landing_lap, 58.5)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=landing_lap - 1), session_uid=player_car.session_uid))

    assert set(player_car.driver.m_per_lap_snapshots) == {0, 1}
    assert player_car.stints() == [(FIRST_SOFT_IDX, [(0, 1.971), (1, 5.401)])]


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("num_laps", [5, 4], ids=["on the lead lap", "a lap down"])
@title("A race simulated to its end saves only the laps driven, classified with {num_laps} laps")
async def test_race_simulated_to_its_end_finalises_only_driven_laps(player_car: PlayerCar, session: SessionType24,
                                                                    num_laps: int) -> None:
    """Race. As in f1_26_sp_barca_partial_season8_ret (overall frame 12484), shortened to 5 laps: the player retires on
    lap 3, and the game simulates the rest of the race for every other car. The car here stands for one of those.

    It drives laps 1 and 2 (2.414 % and 4.944 % tyre wear at the end) and is 975.3 m into lap 3. Then one frame carries
    the simulated finish: tyre wear 0 %, the last lap at 975.9 m, FINISHED, the lap timer at 16 ms. The final
    classification follows. Two cases: classified on the lap it landed on (car 0, 33 laps), and a lap down, one less
    (car 1, 32 laps).

    Expected: only laps 1 and 2 were driven to the line, so only they are saved: no lap snapshot, tyre stint entry or
    completed lap for the cut-off lap 3 or the simulated last lap. Lap 3 keeps its samples under its own number, as an
    unfinished lap, without the simulated one."""

    with allure.step("Laps 1 and 2 driven to the line, then 975.3 m into lap 3"):
        await player_car.session(session)
        await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
        await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(2.414)
        await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(4.944)
        await player_car.drive(ON_TRACK, 3, 0.6, 500.0, 975.3)
        await player_car.car_damage(5.146)

    with allure.step(f"Simulated to the end: 0 % wear, lap 5 at 975.9 m, then {num_laps} laps classified"):
        await player_car.car_damage(0.0)
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=5, lap_distance=975.9, status=OUT_LAP, lap_time_ms=16,
                result_status=ResultStatus.FINISHED.value), session_uid=player_car.session_uid))
        await player_car.car_status(fuel=41.255)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=num_laps), session_uid=player_car.session_uid))

    # Lap 3 was cut off and lap 5 only simulated, so the history stops at lap 2, the last one driven to the line.
    # Lap 0 is the grid baseline, which the recorder doesn't store as a lap
    assert player_car.stints() == [(FIRST_SOFT_IDX, [(0, 0.0), (1, 2.414), (2, 4.944)])]
    assert set(player_car.driver.m_per_lap_snapshots) == {0, 1, 2}
    assert set(player_car.completed_laps()) == {1, 2}
    assert player_car.in_progress_lap() == (3, [0.6, 500.0, 975.3])


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@title("The lap cut off by a race simulated to its end keeps the tyres and overtake mode it was driven with")
async def test_race_simulated_to_its_end_keeps_the_cut_off_laps_details(
        player_car: PlayerCar, session: SessionType24, packet_format: int) -> None:
    """Race. As car 0 in f1_26_sp_barca_partial_season8_ret (overall frame 12484), shortened to 5 laps. The car is
    975.3 m into lap 3 on Softs, 2 laps old, when the race is simulated to its end. That frame's LAP_DATA moves it to
    lap 5, then its CAR_STATUS puts it on Hards, 22 laps old. The final classification follows. In format 2026,
    overtake mode is on for lap 3 and off after the jump (constructed).

    Expected: the unfinished lap 3 is saved with Softs, 2 laps old, as neither an in lap nor an out lap, and in format
    2026 with overtake mode on. Older formats have no overtake mode value."""
    has_overtake = packet_format >= 2026
    formula = PacketSessionData.FormulaType.F1_26 if has_overtake else PacketSessionData.FormulaType.F1_MODERN

    with allure.step("Laps 1 and 2 driven to the line, then 975.3 m into lap 3 on Softs"):
        await player_car.session(session, formula)
        await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
        await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
        await player_car.drive(ON_TRACK, 3, 0.6)
        await player_car.car_status(fuel=46.1, compound=VisualTyreCompound.SOFT, tyre_age=2)
        if has_overtake:
            await player_car.overtake(True)
        await player_car.drive(ON_TRACK, 3, 500.0, 975.3)

    with allure.step("Simulated to the end: lap 5 at 975.9 m on Hards, then 5 laps classified"):
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=5, lap_distance=975.9, status=OUT_LAP, lap_time_ms=16,
                result_status=ResultStatus.FINISHED.value), session_uid=player_car.session_uid))
        await player_car.car_status(fuel=41.255, compound=VisualTyreCompound.HARD, tyre_age=22)
        if has_overtake:
            await player_car.overtake(False)
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=5), session_uid=player_car.session_uid))

    lap = player_car.driver.exportTelemetry().in_progress_lap.metadata
    assert (lap.lap_number, lap.tyre_compound, lap.tyre_laps, lap.overtake_active) == \
        (3, str(VisualTyreCompound.SOFT), 2, True if has_overtake else None)
    assert (lap.pit_in_lap, lap.pit_out_lap) == (False, False)


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("samples", ["one at the line", "none"])
@title("A race simulated to its end records no simulated sample, lap 3 samples so far: {samples}")
async def test_race_simulated_to_its_end_records_no_simulated_sample(
        player_car: PlayerCar, session: SessionType24, state: SessionState, samples: str) -> None:
    """Race. The car drives laps 1 and 2 and crosses the line onto lap 3, with the lap timer at 0. The next LAP_DATA is
    the simulated finish: lap 5 at 1.3 m, the lap timer at 16 ms, so the timer doesn't go back. Two cases: lap 3 has
    that one sample, or none, as the lap analyzer was switched off and on after it. (Constructed: the car closest to the
    line in f1_26_sp_barca_partial_season8_ret, car 10, was 300 ms into its lap.)

    Expected: the simulated sample isn't recorded. Lap 3 keeps its one sample, or there is no unfinished lap."""

    with allure.step("Laps 1 and 2 driven to the line, then one sample on lap 3 at 0.3 m, the lap timer at 0"):
        await player_car.session(session)
        await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
        await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
        await player_car.drive(ON_TRACK, 3, 0.3, lap_time_ms=0)

    if samples == "none":
        with allure.step("Lap analyzer switched off and on"):
            settings = state.m_lap_analyzer_settings
            state.updateLapAnalyzerSettings(settings.model_copy(update={"enable": False}))
            state.updateLapAnalyzerSettings(settings)

    with allure.step("Simulated to the end: lap 5 at 1.3 m, the lap timer at 16 ms"):
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=5, lap_distance=1.3, status=OUT_LAP, lap_time_ms=16,
                result_status=ResultStatus.FINISHED.value), session_uid=player_car.session_uid))

    assert player_car.in_progress_lap() == (None if samples == "none" else (3, [0.3]))


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@title("A race simulated to its end just after a tyre change keeps the wear of the laps driven")
async def test_race_simulated_to_its_end_after_a_tyre_change_keeps_driven_wear(player_car: PlayerCar,
                                                                               session: SessionType24) -> None:
    """Race. The car drives laps 1 and 2 (2.414 % and 4.944 % tyre wear at the end) and stops on lap 3. TYRE_SETS
    reports the new set, and before the car reaches the line the race is simulated to its end, moving it to lap 5.
    (Constructed: neither recording of a simulated race has a car between its stop and the line at that moment.)

    Expected: the first set's stint keeps its wear for laps 1 and 2, and no stint has wear for a lap after them. On
    Monaco the garage is before the line, so the tyre change is still waiting for the lap change at the jump."""
    await player_car.session(session)
    await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
    await player_car.car_damage(2.414)
    await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
    await player_car.car_damage(4.944)
    await player_car.drive(ON_TRACK, 3, 0.6, 500.0, 975.3)
    await player_car.car_damage(5.146)
    await player_car.tyre_sets(FIRST_MEDIUM_IDX)
    with allure.step("Simulated to the end: 0 % wear, lap 5 at 975.9 m, then 5 laps classified"):
        await player_car.car_damage(0.0)
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=5, lap_distance=975.9, status=OUT_LAP, lap_time_ms=16,
                result_status=ResultStatus.FINISHED.value), session_uid=player_car.session_uid))
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=5), session_uid=player_car.session_uid))

    stints = player_car.stints()
    assert stints[0] == (FIRST_SOFT_IDX, [(0, 0.0), (1, 2.414), (2, 4.944)])
    assert max(lap for _, samples in stints for lap, _ in samples) == 2


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("num_laps", [5, 4], ids=["on the lead lap", "a lap down"])
@title("A race simulated to its end with no lap jump keeps the cut-off lap unfinished, classified with {num_laps} laps")
async def test_race_simulated_to_its_end_without_a_lap_jump_keeps_the_cut_off_lap(
        player_car: PlayerCar, session: SessionType24, num_laps: int) -> None:
    """Race. As in f1_25_sp_full_gp_dnf_monaco (overall frame 858), shortened to 5 laps and moved to lap 3: the player
    retires, and the game simulates the rest of the race for every other car. The car here stands for one of those.
    Unlike f1_26_sp_barca_partial_season8_ret, no LAP_DATA moves it to a later lap first.

    It drives laps 1 and 2 (2.414 % and 4.944 % tyre wear at the end) and is 975.3 m into lap 3, still ACTIVE, when the
    final classification arrives. Two cases: classified with 5 laps (car 0, 78 laps), and with 4 (car 1, 77 laps).

    Expected: laps 1 and 2 are saved, with nothing for the classified lap: no lap snapshot, tyre stint entry or
    completed lap. Lap 3 keeps its samples under its own number, as an unfinished lap."""

    with allure.step("Laps 1 and 2 driven to the line, then 975.3 m into lap 3"):
        await player_car.session(session)
        await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
        await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(2.414)
        await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(4.944)
        await player_car.drive(ON_TRACK, 3, 0.6, 500.0, 975.3)
        await player_car.car_damage(5.146)

    with allure.step(f"{num_laps} laps classified, 975.3 m into lap 3"):
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=num_laps), session_uid=player_car.session_uid))

    assert player_car.stints() == [(FIRST_SOFT_IDX, [(0, 0.0), (1, 2.414), (2, 4.944)])]
    assert set(player_car.driver.m_per_lap_snapshots) == {0, 1, 2}
    assert set(player_car.completed_laps()) == {1, 2}
    assert player_car.in_progress_lap() == (3, [0.6, 500.0, 975.3])


@allure.story("Session fast-forward")
@pytest.mark.parametrize("session", [RACE])
@title("A race simulated to its end with no lap jump just after a tyre change keeps the wear of the laps driven")
async def test_race_simulated_to_its_end_without_a_lap_jump_after_a_tyre_change(player_car: PlayerCar,
                                                                                session: SessionType24) -> None:
    """Race. The car drives laps 1 and 2 (2.414 % and 4.944 % tyre wear at the end) and stops on lap 3. TYRE_SETS
    reports the new set and CAR_DAMAGE its 0.05 % wear. Before the car reaches the line, the final classification
    arrives with 5 laps. (Constructed: the only recording of this, f1_25_sp_full_gp_dnf_monaco, ends on lap 1.)

    Expected: the first set's stint keeps its wear for laps 1 and 2, no stint has wear for a lap after them, and lap 3
    is kept as an unfinished lap. On Silverstone the new set's stint has started. On Monaco the garage is before the
    line, so the change is still waiting for the lap change, and the new set has no stint."""

    with allure.step("Laps 1 and 2 driven to the line, then a tyre change 975.3 m into lap 3"):
        await player_car.session(session)
        await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
        await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(2.414)
        await player_car.drive(ON_TRACK, 2, 0.6, 1500.0, 3300.0)
        await player_car.car_damage(4.944)
        await player_car.drive(ON_TRACK, 3, 0.6, 500.0, 975.3)
        await player_car.car_damage(5.146)
        await player_car.tyre_sets(FIRST_MEDIUM_IDX)
        await player_car.car_damage(0.05)

    with allure.step("5 laps classified, 975.3 m into lap 3"):
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=5), session_uid=player_car.session_uid))

    new_stint = [] if player_car.track == TrackID.Monaco else [(FIRST_MEDIUM_IDX, [(2, 0.05)])]
    assert player_car.stints() == [(FIRST_SOFT_IDX, [(0, 0.0), (1, 2.414), (2, 4.944)]), *new_stint]
    assert player_car.in_progress_lap() == (3, [0.6, 500.0, 975.3])

# ------------------------- RACES --------------------------------------------------------------------------------------

@allure.story("Races")
@pytest.mark.parametrize("session", [RACE])
@title("A race pit stop keeps the lap whole")
async def test_race_pit_stop_is_not_a_lap_start(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. Mid lap 3 the car pits: ON_TRACK, IN_LAP, OUT_LAP, then ON_TRACK again.

    Expected: no lap start and no discard. Lap 3 is stored with every sample when lap 4 starts."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 3, 100.0, 1500.0)
    await player_car.drive(IN_LAP, 3, 2000.0, 2500.0)
    await player_car.drive(OUT_LAP, 3, 3000.0, 3500.0)
    await player_car.drive(ON_TRACK, 3, 4000.0, 5800.0)
    await player_car.drive(ON_TRACK, 4, 0.6)

    assert player_car.completed_laps() == {3: [100.0, 1500.0, 2000.0, 2500.0, 3000.0, 3500.0, 4000.0, 5800.0]}


@allure.story("Races")
@pytest.mark.parametrize("session", [RACE])
@title("The cool-down lap and garage after the flag keep the last racing lap")
async def test_race_cool_down_lap_wrap_is_left_alone(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. After the flag on lap 5, the cool-down lap wraps from 5809.9 m to 1.2 m with no lap change, the lap timer
    going to 0, then the car is put in the garage.

    Expected: neither the wrap nor the garage drops lap 5's samples. Races skip both lap boundary checks."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 5, 3000.0, 5809.9, lap_time_ms=82_531)
    await player_car.drive(ON_TRACK, 5, 1.2, 300.0, lap_time_ms=0)  # after the flag: wraps without a lap change
    assert player_car.in_progress_lap() == (5, [3000.0, 5809.9])

    await player_car.drive(GARAGE, 5, 228.7)
    assert player_car.in_progress_lap() == (5, [3000.0, 5809.9]), "the garage doesn't discard a race lap"


@allure.story("Races")
@pytest.mark.parametrize("session", [RACE])
@title("A car already FINISHED as it crosses the line gets its last lap saved")
async def test_race_finished_car_crossing_the_line_finalises_the_lap(player_car: PlayerCar,
                                                                     session: SessionType24) -> None:
    """Race, the last lap. As in f1_26_mp_austria_race (car 8, overall frame 162177): the car crosses the line and its
    lap number goes up to one past the race's last lap, in the same packet that makes it FINISHED. The final
    classification follows.

    Expected: the car drove lap 5 to the line, so it's saved. FINISHED alone doesn't make it a skip."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 5, 0.6, 1500.0, 3300.0)
    with allure.step("Over the line: lap 6 at 0 m, FINISHED, then 5 laps classified"):
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=6, lap_distance=0.0, result_status=ResultStatus.FINISHED.value),
            session_uid=player_car.session_uid))
        await player_car.manager.inject(player_car.packets.final_classification(
            classified(position=1, num_laps=5), session_uid=player_car.session_uid))

    assert 5 in player_car.driver.m_per_lap_snapshots
    assert player_car.completed_laps() == {5: [0.6, 1500.0, 3300.0]}

# ------------------------- SPINS --------------------------------------------------------------------------------------

@allure.story("Spins")
@pytest.mark.parametrize("session", [FP, QUALI, RACE, TT])
@title("A car standing still or going backwards is recorded")
async def test_spin_is_recorded(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice, quali, race or time trial. On lap 1 the car stops at 1500 m, rolls back to 1450.5 m and drives on to the
    line, as in f1_26_sp_race_austria_spin_backwards_flashback at Turn 3.

    Expected: lap 1 holds every sample, in the order driven."""
    await player_car.session(session)
    status = racing_status(session)
    distances = [0.6, 1500.0, 1500.0, 1480.2, 1450.5, 1450.5, 1490.0, 1510.0, 3000.0]
    await player_car.drive(status, 1, *distances)
    await player_car.drive(status, 2, 0.6)

    assert player_car.completed_laps() == {1: distances}


@allure.story("Spins")
@pytest.mark.parametrize("session", [RACE])
@title("A car reversing back over the line leaves no samples from behind it")
async def test_reversing_over_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Race, as in f1_26_sp_race_austria_spin_backwards_flashback at the start of lap 3. The car crosses onto lap 3,
    stops at 20 m and reverses over the line. Behind it the sim keeps lap 3, but the distance reads the end of the lap
    and the lap timer 0. The car then drives over the line again, where the timer carries on as if it never stopped.

    Expected: lap 2 is stored once. Lap 3 holds the samples from past the line, the reversing included, and none from
    behind it."""
    await player_car.session(session)
    length = LAP_TRACK_LENGTHS[player_car.track]
    await player_car.drive(ON_TRACK, 2, 0.6, 3000.0, lap_time_ms=70_000)
    await player_car.drive(ON_TRACK, 3, 1.0, 20.0, lap_time_ms=2_000)
    await player_car.drive(ON_TRACK, 3, 20.0, 5.0, lap_time_ms=6_000)
    await player_car.drive(ON_TRACK, 3, length - 1.0, length - 97.0, length - 2.0, lap_time_ms=0)   # behind the line
    await player_car.drive(ON_TRACK, 3, 2.0, 25.0, 3000.0, lap_time_ms=18_000)

    assert player_car.completed_laps() == {2: [0.6, 3000.0]}
    assert player_car.in_progress_lap() == (3, [1.0, 20.0, 20.0, 5.0, 2.0, 25.0, 3000.0])

# ------------------------- TIME TRIAL RESTARTS ------------------------------------------------------------------------

# A restart keeps the lap number, sends no FLASHBACK event and zeroes the lap timer. The car is put back before the
# line and drives up to it with the timer still at 0.

def _run_up(track: TrackID, lap: int) -> List[float]:
    """Lap distances from where a restart puts the car back, up to the line: negative on lap 1, and counting up to
    the track length on later laps."""
    before_line = [-1415.4, -700.0, -1.5]
    return before_line if lap == 1 else [LAP_TRACK_LENGTHS[track] + distance for distance in before_line]


async def _drive_run_up(player_car: PlayerCar, lap: int) -> None:
    await player_car.drive_timed(FLYING, lap, *((distance, 0) for distance in _run_up(player_car.track, lap)))


@allure.story("Time trial restarts")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("lap", [1, 5])
@pytest.mark.parametrize("abandoned", ["early", "late"])
@title("Lap {lap} restarted {abandoned} holds only the last attempt")
async def test_time_trial_restart_keeps_only_the_last_attempt(player_car: PlayerCar, session: SessionType24, lap: int,
                                                              abandoned: str) -> None:
    """Time trial. The lap is restarted, either 1015.3 m in (f1_25_tt_monza lap 5, overall frame 26250) or close to the
    end (f1_26_sp_tt_suzuka lap 1, overall frame 10488), then driven to the line. The timer drops to 0 one packet
    before the car moves. On lap 1 the car is put back at a negative distance, on lap 5 at a positive one near the end
    of the lap.

    Expected: past the line, the stored lap holds every sample of the second attempt, and nothing from the first one or
    from the drive up to the line."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    first_attempt = [(0.2, 16), (500.0, 9000), (1015.3, 15_499)]
    if abandoned == "late":
        first_attempt += [(2000.0, 40_000), (length - 355.0, 91_120)]
    second_attempt = [(0.1, 16), (480.0, 8700), (1036.2, 15_515), (2500.0, 50_000), (length - 1.2, 81_630)]

    await player_car.session(session)
    await player_car.drive_timed(FLYING, lap, *first_attempt)
    with allure.step("Restart"):
        await player_car.drive_timed(FLYING, lap, (first_attempt[-1][0] + 0.1, 0))
        await _drive_run_up(player_car, lap)
    await player_car.drive_timed(FLYING, lap, *second_attempt)
    await player_car.drive_timed(FLYING, lap + 1, (0.6, 16))

    completed = player_car.completed_laps()
    assert set(completed) == {lap}
    assert [distance for distance in completed[lap] if distance >= 0] == [distance for distance, _ in second_attempt]


@allure.story("Time trial restarts")
@pytest.mark.parametrize("session", [TT])
@title("A lap restarted again before the line holds only the last attempt")
async def test_time_trial_restart_before_the_line(player_car: PlayerCar, session: SessionType24) -> None:
    """Time trial, f1_25_tt_monza lap 2 (overall frames 7675, 8322 and 8996). The lap is restarted 998 m in, then twice
    more on the way back to the line, with the timer still at 0 each time.

    Expected: lap 2 holds only the attempt that was driven to the line."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    last_attempt = [(0.1, 16), (480.0, 8700), (1030.5, 15_682), (2500.0, 50_000), (length - 1.3, 82_359)]

    await player_car.session(session)
    await player_car.drive_timed(FLYING, 2, (0.6, 0), (500.0, 9000), (997.9, 15_666))
    with allure.step("Restart, then twice more before the line"):
        await player_car.drive_timed(FLYING, 2, (997.9, 0))
        for _ in range(3):
            await _drive_run_up(player_car, 2)
    await player_car.drive_timed(FLYING, 2, *last_attempt)
    await player_car.drive_timed(FLYING, 3, (0.6, 16))

    assert player_car.completed_laps() == {2: [round(distance, 1) for distance, _ in last_attempt]}


@allure.story("Time trial restarts")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("lap", [1, 5])
@title("Lap {lap} has nothing recorded past the line on the way back to it after a restart")
async def test_time_trial_restart_leaves_no_samples_on_the_run_up(player_car: PlayerCar, session: SessionType24,
                                                                  lap: int) -> None:
    """Time trial. The lap is restarted 1015.3 m in, and the car is driving up to the line again. A save made now
    includes the lap in progress.

    Expected: no sample of the lap is past the line, as the new attempt hasn't started and the old one is abandoned.
    Samples at a negative distance may be kept: they are known to be from before the line."""
    await player_car.session(session)
    await player_car.drive_timed(FLYING, lap, (0.2, 16), (500.0, 9000), (1015.3, 15_499))
    with allure.step("Restart"):
        await player_car.drive_timed(FLYING, lap, (1015.4, 0))
        await _drive_run_up(player_car, lap)

    in_progress = player_car.in_progress_lap()
    assert in_progress is None or [distance for distance in in_progress[1] if distance >= 0] == []


@allure.story("Time trial restarts")
@pytest.mark.parametrize("session", [TT])
@title("A finished lap is kept when the next one starts with the timer at 0")
async def test_time_trial_lap_starting_at_zero_is_not_a_restart(player_car: PlayerCar, session: SessionType24) -> None:
    """Time trial, f1_25_tt_monza (overall frame 6734). The car finishes lap 1. The packet that crosses the line has lap
    number 2 and the timer at 0, as on 10 of the 23 crossings in the time trial recordings. Lap 2 is then driven and
    finished the same way.

    Expected: both laps are stored whole. The sample with the timer at 0 may be left out, so lap 2 is checked from the
    one after it."""
    end = round(LAP_TRACK_LENGTHS[player_car.track] - 0.7, 1)
    await player_car.session(session)
    await player_car.drive_timed(FLYING, 1, (0.2, 16), (2500.0, 50_000), (end, 82_338))
    await player_car.drive_timed(FLYING, 2, (0.6, 0), (2.0, 16), (2500.0, 50_000), (end, 82_359))
    await player_car.drive_timed(FLYING, 3, (0.6, 0))

    completed = player_car.completed_laps()
    assert set(completed) == {1, 2}
    assert completed[1] == [0.2, 2500.0, end]
    assert [distance for distance in completed[2] if distance != 0.6] == [2.0, 2500.0, end]


@allure.story("Time trial restarts")
@pytest.mark.parametrize("session", [TT])
@title("A lap timer that dips a few ms is not a restart")
async def test_time_trial_timer_dip_is_not_a_restart(player_car: PlayerCar, session: SessionType24) -> None:
    """Time trial, f1_25_tt_monza lap 3 (overall frame 16791). Mid-lap, the timer goes from 26949 ms back to 26942 ms
    while the car drives on.

    Expected: the lap is stored with the samples from both sides of the dip."""
    end = LAP_TRACK_LENGTHS[player_car.track] - 1.2
    await player_car.session(session)
    await player_car.drive_timed(FLYING, 3, (0.1, 16), (1897.0, 26_949), (1898.5, 26_942), (1901.5, 26_982),
                                 (end, 82_614))
    await player_car.drive_timed(FLYING, 4, (1.1, 16))

    stored = player_car.completed_laps()[3]
    assert [distance for distance in (0.1, 1897.0, 1901.5, round(end, 1)) if distance not in stored] == []

@allure.story("Time trial delta")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("best_lap_num", [1, 199], ids=["game names the best lap", "game sends 199"])
@title("Time trial delta is against the best lap, best lap number {best_lap_num}")
async def test_time_trial_delta_is_against_the_best_lap(player_car: PlayerCar, session: SessionType24,
                                                        best_lap_num: int) -> None:
    """Time trial. Lap 1 is valid, lap 2 is faster but invalid. The session history names lap 1 as best, or sends 199
    as in f1_23_tt_silverstone and f1_25_tt_monza. Lap 3 is 1 s down at 1000 m, then restarted and 1 s up there.

    Expected: the delta is against lap 1 both times, +1000 ms then -1000 ms."""
    await player_car.session(session)
    with allure.step("A valid lap 1, then a faster invalid lap 2"):
        await player_car.drive_timed(FLYING, 1, (0.5, 16), (1000.0, 20_000), (2000.0, 40_000))
        await player_car.drive_timed(FLYING, 2, (0.5, 16), (1000.0, 18_000), (2000.0, 36_000))

    with allure.step(f"Session history with best lap number {best_lap_num}"):
        await player_car.manager.inject(player_car.packets.session_history(
            car_idx=0, laps=[lap_time(40_000, valid=True), lap_time(36_000, valid=False)],
            session_uid=player_car.session_uid, best_lap=best_lap_num))

    with allure.step("Lap 3 is 1 s down on lap 1"):
        await player_car.drive_timed(FLYING, 3, (0.5, 16), (1000.0, 21_000))
        assert player_car.driver.m_delta_mgr.get_delta().delta_ms == 1000

    with allure.step("Restarted lap 3 is 1 s up on lap 1"):
        await player_car.drive_timed(FLYING, 3, (-50.0, 0), (0.5, 16), (1000.0, 19_000))
        assert player_car.driver.m_delta_mgr.get_delta().delta_ms == -1000

# ------------------------- STANDING STARTS ----------------------------------------------------------------------------

@allure.story("Standing starts")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("grid_lap", [1, 10], ids=["race start", "red flag restart"])
@pytest.mark.parametrize("event", ["start lights", "lights out"])
@title("A lap the {event} event came on is a standing start, lap {grid_lap}")
async def test_start_lights_mark_a_standing_start(player_car: PlayerCar, session: SessionType24, grid_lap: int,
                                                  event: str) -> None:
    """Race. The car drives a lap before grid_lap (none before lap 1), then stands on the grid 160 m past the line on
    grid_lap. Start lights 1 to 5 or lights out arrive, as on the race start and on a restart after a red flag. The car
    then drives grid_lap and the lap after it.

    Expected: only grid_lap is a standing start, already while in progress. Either event alone marks it."""
    await player_car.session(session)
    if grid_lap > 1:
        await player_car.drive(ON_TRACK, grid_lap - 1, 0.6, 2900.0, 5800.0)
    await player_car.drive(ON_TRACK, grid_lap, 160.0)
    with allure.step(event):
        if event == "start lights":
            for num_lights in range(1, 6):
                await player_car.start_lights(num_lights)
        else:
            await player_car.lights_out()
    await player_car.drive(ON_TRACK, grid_lap, 160.5, 2900.0, 5800.0)
    before = {grid_lap - 1: False} if grid_lap > 1 else {}
    assert player_car.standing_starts() == {**before, grid_lap: True}

    await player_car.drive(ON_TRACK, grid_lap + 1, 0.6, 2900.0, 5800.0)
    await player_car.drive(ON_TRACK, grid_lap + 2, 0.6)
    assert player_car.standing_starts() == {**before, grid_lap: True, grid_lap + 1: False, grid_lap + 2: False}

# ------------------------- LAP ANALYZER SETTINGS ----------------------------------------------------------------------

@allure.story("Lap analyzer settings")
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("switch,expected", [
    ("on -> off", None),
    ("off -> on", (1, [300.0, 400.0])),
    ("on -> on", (1, [100.0, 200.0, 300.0, 400.0])),
    ("off -> off", None),
], ids=["on-off", "off-on", "on-on", "off-off"])
@title("Lap analyzer switched {switch} mid-lap")
async def test_disabling_lap_analyzer_discards_the_in_progress_lap(
        player_car: PlayerCar, session: SessionType24, state: SessionState, switch: str,
        expected: Optional[Tuple[int, List[float]]]) -> None:
    """Any session type. Samples at 100 m and 200 m under the first setting, then the lap analyzer is switched in the
    settings, then samples at 300 m and 400 m.

    Expected: turning it off discards the in-progress lap, so turning it back on later can't splice two stretches
    into one lap. Otherwise the lap holds the samples taken while it was on."""
    was_on, now_on = (setting == "on" for setting in switch.split(" -> "))
    lap_analyzer = state.m_lap_analyzer_settings
    await player_car.session(session)
    state.updateLapAnalyzerSettings(lap_analyzer.model_copy(update={"enable": was_on}))
    await player_car.drive(racing_status(session), 1, 100.0, 200.0)

    with allure.step(f"lap analyzer {switch}"):
        state.updateLapAnalyzerSettings(lap_analyzer.model_copy(update={"enable": now_on}))
    await player_car.drive(racing_status(session), 1, 300.0, 400.0)

    assert player_car.in_progress_lap() == expected

# ------------------------- SENSOR VALUES ------------------------------------------------------------------------------

class SensorSource(NamedTuple):
    """The packet that feeds a recorded sensor, and the value it records from it."""
    send_packet: Callable[[PlayerCar], Awaitable[None]]
    value: float


def _ers_lap_totals(car: PlayerCar) -> Awaitable[None]:
    return car.car_status(fuel=10.0, deployed_mj=1.5, mguk_mj=0.75, mguh_mj=0.25)


# Looked up by recorded key, one sensor per source: a lambda param would show in Allure with a changing address
SENSOR_SOURCES: Dict[str, SensorSource] = {
    "speed": SensorSource(lambda car: car.speed(283), 283),                                # CAR_TELEMETRY copy
    "tyre_wear.fl": SensorSource(lambda car: car.car_damage(12.5), 12.5),                  # CAR_DAMAGE, tyre info
    "ers.store_energy": SensorSource(lambda car: car.car_status(fuel=10.0, ers_store_mj=2.0), 50.0),  # % of 4 MJ
    # CAR_STATUS copy: three fields of one packet, distinct values as for MOTION below
    "ers.deployed_j": SensorSource(_ers_lap_totals, 1_500_000.0),
    "ers.harvested_mguk_j": SensorSource(_ers_lap_totals, 750_000.0),
    "ers.harvested_mguh_j": SensorSource(_ers_lap_totals, 250_000.0),
    # MOTION copies: four fields of one packet, each a distinct value so a swapped field fails
    "motion.position.x": SensorSource(lambda car: car.position(10.5, 2.25, -30.75, 0.5), 10.5),
    "motion.position.y": SensorSource(lambda car: car.position(10.5, 2.25, -30.75, 0.5), 2.25),
    "motion.position.z": SensorSource(lambda car: car.position(10.5, 2.25, -30.75, 0.5), -30.75),
    "motion.yaw": SensorSource(lambda car: car.position(10.5, 2.25, -30.75, 0.5), 0.5),
}


@allure.story("Sensor values")
@pytest.mark.parametrize("sensor", list(SENSOR_SOURCES))
@pytest.mark.parametrize("session", ALL_SESSIONS)
@title("The {sensor} sensor records nothing before its packet, then the packet's value")
async def test_sensor_has_no_value_before_its_packet(player_car: PlayerCar, session: SessionType24,
                                                     sensor: str) -> None:
    """Any session type, every sensor on. A sample at 100 m before the sensor's packet has arrived, then the packet
    (speed 283 km/h, front left wear 12.5 %, ERS store 2 MJ, ERS deployed 1.5 MJ, MGU-K 0.75 MJ
    and MGU-H 0.25 MJ this lap, or world x, y, z 10.5, 2.25, -30.75 m and yaw 0.5 rad), then a sample at 200 m.

    Expected: the first sample holds NaN, the recorder's value for a missing reading, not 0. The second holds the
    packet's value."""
    send_packet, value = SENSOR_SOURCES[sensor]
    await player_car.session(session)
    await player_car.drive(racing_status(session), 1, 100.0)
    await send_packet(player_car)
    await player_car.drive(racing_status(session), 1, 200.0)

    before, after = player_car.driver.m_tel_rec.export().in_progress_lap.telemetry[sensor]
    assert math.isnan(before)
    assert after == value

