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

"""Overlay payload: what the stream overlay message carries, read back through the HUD's own types."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Optional, Tuple

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.intf import (DriverInfoRsp,
                                                PeriodicUpdateData,
                                                StreamOverlayData)
from apps.hud.ui.hf_types import DriverMotionInfo, LiveSessionMotionInfo
from lib.f1_types import LapData, ResultStatus, SessionType24, TrackID

from .harness import (FP, LAP_TRACK_LENGTHS, QUALI, RACE, TT,
                      InjectingTelemetryManager)
from .packet_helpers import (ALL_FORMATS, Packets, ai, car, lap_time, player,
                             world_position)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SESSION_UID = 100
MOTION_KEYS = {"index", "x", "z", "yaw", "lap-distance", "is-pitting", "dnf-status", "team"}

pytestmark = [allure.feature("Overlay payload"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def radar_data(state: SessionState) -> LiveSessionMotionInfo:
    """The overlay message built from state, as the track radar gets it."""
    return LiveSessionMotionInfo.from_json(StreamOverlayData(state).toJSON())

def lap_time_bests(state: SessionState) -> Tuple[Tuple[Optional[int], Optional[int]], ...]:
    """(personal best lap number, session's fastest time in ms) for the lap and sectors 1 to 3, from the overlay
    message."""
    history = StreamOverlayData(state).toJSON()["lap-time-history"]
    return tuple((history[f"fastest-{part}-number"], history[f"global-fastest-{key}-ms"])
                 for part, key in (("lap", "lap"), ("s1-lap", "s1"), ("s2-lap", "s2"), ("s3-lap", "s3")))

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Track radar")
@allure.title("The radar gets each car's position and heading ({packet_format})")
async def test_radar_positions(manager: InjectingTelemetryManager, packets: Packets, state: SessionState) -> None:
    """Three cars on track. The overlay message is built before any MOTION, then after one that puts each car at its
    own position and heading. The rest of the grid is empty slots, which MOTION carries as zeroes.

    Expected: no cars before the MOTION. After it, the three cars with their x, z and yaw, the player marked as the
    reference car, and none of the empty slots. Each car's row in the message has only the keys the radar reads.
    """
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=RACE.name, track=TrackID.Silverstone, total_laps=5,
        track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone]))
    await manager.inject(packets.participants(player("Player"), ai("Ahead"), ai("Behind"), session_uid=SESSION_UID))
    await manager.inject(packets.lap(car(0, 1, 500.0, position=2), car(1, 1, 520.0, position=1),
                                     car(2, 1, 480.0, position=3), session_uid=SESSION_UID))
    assert radar_data(state).motion_data == []

    await manager.inject(packets.motion(
        world_position(0, x=10.5, y=2.25, z=-30.75, yaw=0.5),
        world_position(1, x=12.0, y=2.5, z=-10.25, yaw=0.25),
        world_position(2, x=8.0, y=2.0, z=-50.5, yaw=-0.75), session_uid=SESSION_UID))

    assert radar_data(state).motion_data == [
        DriverMotionInfo(index=0, is_ref=True, x=10.5, z=-30.75, yaw=0.5),
        DriverMotionInfo(index=1, is_ref=False, x=12.0, z=-10.25, yaw=0.25),
        DriverMotionInfo(index=2, is_ref=False, x=8.0, z=-50.5, yaw=-0.75),
    ]
    # This goes out at 60 Hz for every car, so a new key should be a deliberate choice
    for row in StreamOverlayData(state).toJSON()["motion"]:
        assert row.keys() == MOTION_KEYS


async def _race_with_cars(manager: InjectingTelemetryManager, packets: Packets, track_length: int) -> None:
    """Five cars (one an empty slot) on a race, each with a MOTION entry."""
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=RACE.name, track=TrackID.Silverstone, total_laps=5,
        track_length=track_length))
    await manager.inject(packets.participants(
        player("Player"), ai("Wrapped"), ai("Pitting"), ai("Retired"), session_uid=SESSION_UID))
    await manager.inject(packets.lap(
        car(0, 2, 1000.0),
        car(1, 1, -120.0),
        car(2, 1, 300.0, pit_status=LapData.PitStatus.PITTING.value),
        car(3, 1, 400.0, result_status=ResultStatus.RETIRED.value),
        session_uid=SESSION_UID))
    await manager.inject(packets.motion(
        *(world_position(index, x=float(index), y=0.0, z=0.0, yaw=0.0) for index in range(4)),
        session_uid=SESSION_UID))


@allure.story("Circuit info bar")
@allure.title("Each car's lap distance, pit and DNF status and team reach the bar ({packet_format})")
async def test_car_track_positions(manager: InjectingTelemetryManager, packets: Packets, state: SessionState) -> None:
    """Four cars on a known track length: one at 1000 m, one 120 m behind the line, one in the pit lane and one
    retired. The rest of the grid is empty slots.

    Expected: a row per car with a MOTION, none for the empty slots. The 1000 m car reports 1000, the -120 m car
    reports the track length less 120, only the pit lane car is pitting, only the retired car has a DNF status,
    and each car carries its team name.
    """
    track_length = LAP_TRACK_LENGTHS[TrackID.Silverstone]
    await _race_with_cars(manager, packets, track_length)

    rows = StreamOverlayData(state).toJSON()["motion"]

    assert [row["index"] for row in rows] == [0, 1, 2, 3]
    assert [row["lap-distance"] for row in rows] == [1000.0, track_length - 120.0, 300.0, 400.0]
    assert [row["is-pitting"] for row in rows] == [False, False, True, False]
    assert [row["dnf-status"] for row in rows] == ["", "", "", "DNF"]
    assert all(row["team"] for row in rows)


@allure.story("Circuit info bar")
@allure.title("Without a track length no car has a lap distance ({packet_format})")
async def test_car_track_positions_unknown_track_length(
        manager: InjectingTelemetryManager, packets: Packets, state: SessionState) -> None:
    """The same four cars, then a SESSION packet that reports a track length of 0. LAP_DATA can't be processed with
    that length, so it is sent after the cars are already in place.

    Expected: every row's lap distance is None, not the raw distance the game sent.
    """
    await _race_with_cars(manager, packets, LAP_TRACK_LENGTHS[TrackID.Silverstone])
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=RACE.name, track=TrackID.Silverstone, total_laps=5, track_length=0))

    rows = StreamOverlayData(state).toJSON()["motion"]

    assert len(rows) == 4
    assert [row["lap-distance"] for row in rows] == [None] * 4


@allure.story("Lap times")
@pytest.mark.parametrize("best_lap_num", [1, 199], ids=["game names the best lap", "game sends 199"])
@allure.title("Time trial bests come from this session's valid times, best lap number {best_lap_num} ({packet_format})")
async def test_time_trial_lap_time_bests(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                                         best_lap_num: int) -> None:
    """Time trial. Lap 1 is valid, lap 2 is faster everywhere but invalid, lap 3 is valid and slower than lap 1 except
    in sector 2, and lap 4 has only a fast sector 1 so far. Session History names lap 1 as the best lap and sectors, or
    sends 199 as in f1_23_tt_silverstone and f1_25_tt_monza.

    Expected: no bests before Session History. After it, the best lap is lap 1, and the best sectors are on laps 4, 3
    and 1, with their times as the session's fastest."""
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=TT.name, track=TrackID.Silverstone, total_laps=1,
        track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone]))
    await manager.inject(packets.participants(player("Player"), session_uid=SESSION_UID))
    await manager.inject(packets.lap(car(0, 4, 2500.0), session_uid=SESSION_UID))
    assert lap_time_bests(state) == ((None, None), (None, None), (None, None), (None, None))

    await manager.inject(packets.session_history(
        car_idx=0, session_uid=SESSION_UID, best_lap=best_lap_num, best_s1_lap=best_lap_num, best_s2_lap=best_lap_num,
        laps=[lap_time(89_000, True, 28_000, 35_000, 26_000), lap_time(86_000, False, 27_000, 34_000, 25_000),
              lap_time(90_000, True, 29_000, 34_500, 26_500), lap_time(0, True, 27_500)]))

    assert lap_time_bests(state) == ((1, 89_000), (4, 27_500), (3, 34_500), (1, 26_000))


@allure.story("Lap times")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@allure.title("Outside time trial, bests are the game's lap numbers and the grid's fastest times "
              "({session}, {packet_format})")
async def test_lap_time_bests_outside_time_trial(manager: InjectingTelemetryManager, packets: Packets,
                                                 state: SessionState, session: SessionType24) -> None:
    """The player and a faster rival have each driven two valid laps. Session History names lap 1 as the player's best
    lap and best sectors 1 and 2, though lap 2 is faster, so the game's numbers can be told from computed ones. It names
    no best sector 3 for either car.

    Expected: the player's best lap numbers are the ones the game named, and the fastest times are the rival's."""
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=session.name, track=TrackID.Silverstone, total_laps=5,
        track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone]))
    await manager.inject(packets.participants(player("Player"), ai("Rival"), session_uid=SESSION_UID))
    await manager.inject(packets.lap(car(0, 3, 500.0, position=2), car(1, 3, 520.0, position=1),
                                     session_uid=SESSION_UID))
    await manager.inject(packets.session_history(
        car_idx=0, session_uid=SESSION_UID, best_lap=1, best_s1_lap=1, best_s2_lap=1,
        laps=[lap_time(90_000, True, 29_000, 35_000, 26_000), lap_time(89_000, True, 28_500, 34_800, 25_700)]))
    await manager.inject(packets.session_history(
        car_idx=1, session_uid=SESSION_UID, best_lap=2, best_s1_lap=2, best_s2_lap=2,
        laps=[lap_time(89_500, True, 29_000, 34_500, 26_000), lap_time(87_000, True, 28_000, 34_000, 25_000)]))

    assert lap_time_bests(state) == ((1, 87_000), (1, 28_000), (1, 34_000), (0, None))


@allure.story("Time trial")
@pytest.mark.parametrize("best_lap_num", [2, 199], ids=["game names the best lap", "game sends 199"])
@allure.title("Time trial fastest lap and driver info use valid laps, best lap number {best_lap_num} ({packet_format})")
async def test_time_trial_fastest_lap_and_driver_info(manager: InjectingTelemetryManager, packets: Packets,
                                                      state: SessionState, best_lap_num: int) -> None:
    """Time trial. First only an invalid lap is done, and the game's own session best is that lap, marked invalid, as in
    f1_25_tt_monza. Then a valid lap 2 is done. F1 23 has no TIME_TRIAL packet.

    Expected: the fastest lap is 0 while there is no valid lap, then lap 2's time. The driver info, which the MCP lap
    times tool reads, has 0 and then 2 as the best lap and sector numbers."""
    def driver_info_bests() -> Tuple[int, ...]:
        history = DriverInfoRsp(state, 0).toJSON()["lap-time-history"]
        return tuple(history[f"best-{part}-lap-num"] for part in ("lap-time", "sector-1", "sector-2", "sector-3"))

    invalid_lap = lap_time(86_000, False, 27_000, 34_000, 25_000)
    await manager.inject(packets.session(
        session_uid=SESSION_UID, session_type=TT.name, track=TrackID.Silverstone, total_laps=1,
        track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone]))
    await manager.inject(packets.participants(player("Player"), session_uid=SESSION_UID))
    await manager.inject(packets.lap(car(0, 2, 100.0), session_uid=SESSION_UID))
    await manager.inject(packets.session_history(
        car_idx=0, session_uid=SESSION_UID, best_lap=199, best_s1_lap=199, best_s2_lap=199,
        laps=[invalid_lap, lap_time(0, True)]))
    if packets.packet_format >= 2024:
        await manager.inject(packets.time_trial(
            session_uid=SESSION_UID, session_best_ms=86_000, session_best_valid=False))
    assert PeriodicUpdateData(state).toJSON()["fastest-lap-overall"] == 0
    assert driver_info_bests() == (0, 0, 0, 0)

    await manager.inject(packets.session_history(
        car_idx=0, session_uid=SESSION_UID, best_lap=best_lap_num, best_s1_lap=best_lap_num, best_s2_lap=best_lap_num,
        laps=[invalid_lap, lap_time(89_000, True, 28_000, 35_000, 26_000), lap_time(0, True)]))

    assert PeriodicUpdateData(state).toJSON()["fastest-lap-overall"] == 89_000
    assert driver_info_bests() == (2, 2, 2, 2)
