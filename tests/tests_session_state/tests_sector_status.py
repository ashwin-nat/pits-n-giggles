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

from typing import List

import allure
import pytest

from lib.f1_types import F1Utils, LapHistoryData, SessionType24
from lib.f1_types.packet_2_lap_data import LapData

from .harness import ALL_SESSIONS, PlayerCar, racing_status, title
from .packet_helpers import ALL_FORMATS, car, lap_time

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

NA = F1Utils.SECTOR_STATUS_NA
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
