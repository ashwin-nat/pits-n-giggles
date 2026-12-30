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

"""Current lap sector status: what a finished sector shows before and after the car's session history covers it."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import List, Optional, Tuple

import allure
import pytest

from apps.backend.state_mgmt_layer.intf import PeriodicUpdateData
from lib.f1_types import F1Utils, LapHistoryData, SessionType24
from lib.f1_types.packet_2_lap_data import LapData

from .harness import ALL_SESSIONS, TT, PlayerCar, racing_status, title
from .packet_helpers import ALL_FORMATS, car, lap_time

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

NA = F1Utils.SECTOR_STATUS_NA
PURPLE, GREEN = F1Utils.SECTOR_STATUS_PURPLE, F1Utils.SECTOR_STATUS_GREEN
YELLOW, INVALID = F1Utils.SECTOR_STATUS_YELLOW, F1Utils.SECTOR_STATUS_INVALID
S1, S2, S3 = LapData.Sector.SECTOR1, LapData.Sector.SECTOR2, LapData.Sector.SECTOR3

# Lap 1's sectors: the player's, which are its personal bests, and a faster rival's, which are the session bests
PLAYER_S1, PLAYER_S2 = 30000, 70000
RIVAL_S1, RIVAL_S2 = 29000, 69000

# How far lap 2's sectors are off the player's, whether the lap is valid, and the status they end up with
OUTCOMES = {
    "session best": (-2000, True, F1Utils.SECTOR_STATUS_PURPLE),
    "personal best": (-500, True, F1Utils.SECTOR_STATUS_GREEN),
    "slower": (500, True, F1Utils.SECTOR_STATUS_YELLOW),
    "invalid": (-2000, False, F1Utils.SECTOR_STATUS_INVALID),
}

pytestmark = [allure.feature("Sector status"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def sector_statuses(player_car: PlayerCar) -> List[int]:
    """The player's current lap sector statuses, judged against the session bests."""
    state = player_car.state
    return player_car.driver.getCurrLapSectorStatus(state.m_fastest_s1_ms, state.m_fastest_s2_ms)


async def send_history(player_car: PlayerCar, car_idx: int, *laps: LapHistoryData, best_s1_lap: int = 1,
                       best_s2_lap: int = 1) -> None:
    """SESSION_HISTORY for car_idx."""
    await player_car.manager.inject(player_car.packets.session_history(
        car_idx=car_idx, laps=list(laps), session_uid=player_car.session_uid,
        best_s1_lap=best_s1_lap, best_s2_lap=best_s2_lap))

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Finished sector")
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("outcome", list(OUTCOMES))
@title("A finished sector is N/A until the session history covers it: {outcome}")
async def test_finished_sector_is_na_until_session_history(player_car: PlayerCar, session: SessionType24,
                                                           outcome: str) -> None:
    """Lap 2, after a lap 1 in which a rival set both session best sectors. The player finishes sector 1, then
    sector 2. Each time a SESSION_HISTORY without the finished sector comes first, then one with it. In
    f1_26_sp_fp_suzuka_career the history with the sector comes up to 1.5 s after the line (S1 at 367.891 s, history
    at 369.348 s).

    Expected: the finished sector is N/A until the history with its time arrives, then purple, green, yellow or
    invalid. Sector 1 keeps its status while sector 2 waits. Sector 3 is always N/A."""
    offset, valid, status = OUTCOMES[outcome]
    s1_ms, s2_ms = PLAYER_S1 + offset, PLAYER_S2 + offset
    best_lap = 2 if valid and offset < 0 else 1
    lap_1 = lap_time(130000, valid=True, s1_time_ms=PLAYER_S1, s2_time_ms=PLAYER_S2, s3_time_ms=30000)

    async def drive(sector: LapData.Sector, lap_time_ms: int) -> None:
        await player_car.manager.inject(player_car.packets.lap(
            car(0, lap=2, lap_distance=lap_time_ms / 50, status=racing_status(session), lap_time_ms=lap_time_ms,
                sector=sector, s1_time_ms=s1_ms if sector != S1 else 0, s2_time_ms=s2_ms if sector == S3 else 0,
                lap_invalid=not valid),
            session_uid=player_car.session_uid))

    # Lap 1 is done for both cars, and the player is in sector 1 of lap 2
    await player_car.session(session)
    await send_history(player_car, 1, lap_time(128000, True, RIVAL_S1, RIVAL_S2, 30000))
    await send_history(player_car, 0, lap_1, lap_time(0, valid))
    await drive(S1, 20000)
    assert sector_statuses(player_car) == [NA, NA, NA]

    # Sector 1 finishes: N/A until a history has its time
    await drive(S2, s1_ms + 16)
    assert sector_statuses(player_car) == [NA, NA, NA], "sector 1 just finished"
    # A history without sector 1 changes nothing
    await send_history(player_car, 0, lap_1, lap_time(0, valid))
    assert sector_statuses(player_car) == [NA, NA, NA], "history sent before sector 1 finished"
    # The history with sector 1 gives it its status
    await send_history(player_car, 0, lap_1, lap_time(0, valid, s1_ms), best_s1_lap=best_lap)
    assert sector_statuses(player_car) == [status, NA, NA], "history with sector 1"

    # Sector 2 finishes: N/A in turn, while sector 1 keeps its status
    await drive(S3, s1_ms + s2_ms + 16)
    assert sector_statuses(player_car) == [status, NA, NA], "sector 2 just finished"
    # The history with sector 2 gives it its status too
    await send_history(player_car, 0, lap_1, lap_time(0, valid, s1_ms, s2_ms), best_s1_lap=best_lap,
                       best_s2_lap=best_lap)
    assert sector_statuses(player_car) == [status, status, NA], "history with both sectors"

@allure.story("Time trial")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("best_lap_num", [2, 199], ids=["game names the best lap", "game sends 199"])
@pytest.mark.parametrize("case, personal_best, last_lap, last_lap_valid, expected", [
    ("no all-time PB, last lap is the best", None, (28_000, 34_000, 25_000), True, [PURPLE, PURPLE, PURPLE]),
    ("no all-time PB, last lap is slower", None, (30_000, 36_000, 27_000), True, [YELLOW, YELLOW, YELLOW]),
    ("beats the session but not the PB", (27_000, 33_000, 24_000), (28_000, 34_000, 25_000), True,
     [GREEN, GREEN, GREEN]),
    ("beats the PB in sector 2 only", (27_000, 35_000, 24_000), (28_000, 34_000, 27_000), True,
     [GREEN, PURPLE, YELLOW]),
    ("invalid last lap is faster", None, (28_000, 34_000, 25_000), False, [INVALID, INVALID, INVALID]),
    ("best sector over a minute", None, (28_000, 61_000, 25_000), True, [PURPLE, PURPLE, PURPLE]),
])
@title("Time trial last lap: {case}, best lap number {best_lap_num}")
async def test_time_trial_last_lap_sectors(player_car: PlayerCar, session: SessionType24, best_lap_num: int, case: str,
                                           personal_best: Optional[Tuple[int, int, int]],
                                           last_lap: Tuple[int, int, int], last_lap_valid: bool,
                                           expected: List[int]) -> None:
    """Time trial, on lap 3 with nothing timed yet. Its sectors are flagged valid with times of 0, as in
    f1_24_tt_silverstone. Lap 1 is 29.0, 62.0 or 35.0, 26.0. Session History sends best_lap_num for the lap and sectors.

    Expected: the last lap's sectors, as the lap timer gets them, are purple if they beat the session and the all-time
    PB, green if they only beat the session, yellow if slower and invalid if not valid. The times are in full."""
    packet_format = player_car.packets.packet_format
    if personal_best and packet_format < 2024:
        pytest.skip("F1 23 has no TIME_TRIAL packet, so no all-time PB")

    lap_1 = (29_000, 62_000 if last_lap[1] > 60_000 else 35_000, 26_000)
    await player_car.session(session)
    await player_car.manager.inject(player_car.packets.lap(
        car(0, lap=3, lap_distance=50.0, status=racing_status(session)), session_uid=player_car.session_uid))
    await player_car.manager.inject(player_car.packets.session_history(
        car_idx=0, session_uid=player_car.session_uid, best_lap=best_lap_num, best_s1_lap=best_lap_num,
        best_s2_lap=best_lap_num,
        laps=[lap_time(sum(lap_1), True, *lap_1), lap_time(sum(last_lap), last_lap_valid, *last_lap),
              lap_time(0, True)]))
    if packet_format >= 2024:
        await player_car.manager.inject(player_car.packets.time_trial(
            session_uid=player_car.session_uid, personal_best=personal_best))

    info = PeriodicUpdateData(player_car.state).toJSON()["tt-data"]["last-lap-info"]

    assert info["sector-status"] == expected
    assert (info["s1-time-ms"], info["s2-time-ms"], info["s3-time-ms"]) == last_lap


@allure.story("Time trial")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("best_lap_num", [2, 199], ids=["game names the best lap", "game sends 199"])
@title("Time trial current lap: a new session best is a personal best, best lap number {best_lap_num}")
async def test_time_trial_current_lap_personal_best(player_car: PlayerCar, session: SessionType24,
                                                    best_lap_num: int) -> None:
    """Time trial. The player finishes sector 1 of lap 2 faster than on lap 1, but slower than the all-time PB of
    27.0 s. Session History names lap 2 as the best sector 1, or sends 199.

    Expected: sector 1 is green against the PB both times."""
    await player_car.session(session)
    await player_car.manager.inject(player_car.packets.lap(
        car(0, lap=2, lap_distance=600.0, status=racing_status(session), lap_time_ms=28_016, sector=S2,
            s1_time_ms=28_000), session_uid=player_car.session_uid))
    await send_history(player_car, 0, lap_time(90_000, True, 29_000, 35_000, 26_000), lap_time(0, True, 28_000),
                       best_s1_lap=best_lap_num, best_s2_lap=best_lap_num)

    assert player_car.driver.getCurrLapSectorStatus(27_000, 33_000) == [GREEN, NA, NA]


@allure.story("Time trial")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("case, personal_best, personal_best_valid, best_lap_ms, best_lap_sectors, last_lap_sectors", [
    ("PB", (27_000, 33_000, 24_000), True, 84_000, [PURPLE, PURPLE, PURPLE], [GREEN, GREEN, GREEN]),
    ("PB marked invalid", (27_000, 33_000, 24_000), False, None, [NA, NA, NA], [PURPLE, PURPLE, PURPLE]),
    ("no PB, times of 0 marked valid", None, True, None, [NA, NA, NA], [PURPLE, PURPLE, PURPLE]),
    ("no PB, times of 0 marked invalid", None, False, None, [NA, NA, NA], [PURPLE, PURPLE, PURPLE]),
])
@title("Time trial all-time PB: {case}")
async def test_time_trial_all_time_pb(player_car: PlayerCar, session: SessionType24, case: str,
                                      personal_best: Optional[Tuple[int, int, int]], personal_best_valid: bool,
                                      best_lap_ms: Optional[int], best_lap_sectors: List[int],
                                      last_lap_sectors: List[int]) -> None:
    """Time trial, on lap 2 after a valid 28.0, 34.0, 25.0 on lap 1. The game sends a faster all-time PB, the same one
    marked invalid as in f1_26_sp_tt_suzuka, or times of 0 marked valid (f1_25_tt_monza) or not (f1_24_tt_silverstone).

    Expected: a valid PB is the lap timer's best lap, and lap 1 is green against it. Otherwise there is no best lap, its
    sectors are N/A, and lap 1 is purple."""
    if player_car.packets.packet_format < 2024:
        pytest.skip("F1 23 has no TIME_TRIAL packet, so no all-time PB")

    await player_car.session(session)
    await player_car.manager.inject(player_car.packets.lap(
        car(0, lap=2, lap_distance=50.0, status=racing_status(session)), session_uid=player_car.session_uid))
    await send_history(player_car, 0, lap_time(87_000, True, 28_000, 34_000, 25_000), lap_time(0, True))
    await player_car.manager.inject(player_car.packets.time_trial(
        session_uid=player_car.session_uid, personal_best=personal_best, personal_best_valid=personal_best_valid))

    tt_data = PeriodicUpdateData(player_car.state).toJSON()["tt-data"]

    assert tt_data["best-lap-info"]["lap-time-ms"] == best_lap_ms
    assert tt_data["best-lap-info"]["sector-status"] == best_lap_sectors
    assert tt_data["last-lap-info"]["sector-status"] == last_lap_sectors


@allure.story("Time trial")
@pytest.mark.parametrize("session", [TT])
@title("Time trial all-time PB does not carry over into the next session")
async def test_time_trial_pb_is_cleared_on_a_new_session(player_car: PlayerCar, session: SessionType24) -> None:
    """Time trial with an all-time PB, then a second time trial session starts. Its own TIME_TRIAL packet has not
    arrived yet.

    Expected: the first session's PB is gone, so there is no best lap."""
    if player_car.packets.packet_format < 2024:
        pytest.skip("F1 23 has no TIME_TRIAL packet, so no all-time PB")

    def best_lap_ms() -> Optional[int]:
        return PeriodicUpdateData(player_car.state).toJSON()["tt-data"]["best-lap-info"]["lap-time-ms"]

    async def start() -> None:
        await player_car.session(session)
        await player_car.drive(racing_status(session), 1, 50.0)

    await start()
    await player_car.manager.inject(player_car.packets.time_trial(
        session_uid=player_car.session_uid, personal_best=(27_000, 33_000, 24_000)))
    assert best_lap_ms() == 84_000

    player_car.session_uid += 1
    await start()
    assert best_lap_ms() is None
