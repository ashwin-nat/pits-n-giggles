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

"""Flashback scenarios: what a FLBK event and the LAP_DATA the car lands in do to the lap recorder, the delta
manager and the per-lap snapshots. Flashbacks across the tyre set history are in tests_tyre_change.py.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Dict, List, NamedTuple, Optional, Tuple

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import PacketEventData, SessionType24, TrackID
from lib.f1_types.packet_2_lap_data import LapData

from .harness import (FLYING, FP, GARAGE, IN_LAP, LAP_TRACK_LENGTHS, ON_TRACK,
                      OUT_LAP, QUALI, RACE, TT, InjectingTelemetryManager,
                      PlayerCar, racing_status, title, unannounced_rewind)
from .packet_helpers import (ALL_FORMATS, Packets, ai, car, fuel_and_ers,
                             player)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100

pytestmark = [allure.feature("Flashbacks"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- WITHIN A LAP -------------------------------------------------------------------------------

@allure.story("Within a lap")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("A flashback within a lap cuts the recording at the landing point")
async def test_flashback_within_a_lap_truncates_at_the_landing_point(
        player_car: PlayerCar, session: SessionType24) -> None:
    """Practice, quali or race. Lap 1 is recorded up to 4511 m, then a flashback lands at 4154.3 m on the same lap, on
    an earlier frame. The sim resumes about 154 m past its own target, so the landing is past samples it rewound over.

    Expected: the recorder and the delta manager keep the samples below 4154.3 m, plus the landing sample. The lap
    carries on from there with no hole before the landing point."""
    await player_car.session(session)
    timed = racing_status(session)
    await player_car.drive(timed, 1, 0.6, 1500.0, 3000.0, 4000.0, 4300.0, 4511.0)
    await player_car.flashback(timed, 1, 4154.3)
    assert player_car.in_progress_lap() == (1, [0.6, 1500.0, 3000.0, 4000.0, 4154.3])
    assert player_car.delta_laps() == {1: [0.6, 1500.0, 3000.0, 4000.0, 4154.3]}

    await player_car.drive(timed, 1, 4300.0, 5800.0)
    await player_car.drive(timed, 2, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 1500.0, 3000.0, 4000.0, 4154.3, 4300.0, 5800.0]}


@allure.story("Within a lap")
@pytest.mark.parametrize("session", [TT])
@title("A time trial flashback rolls back the recording and leaves the delta alone")
async def test_time_trial_flashback_skips_the_delta(player_car: PlayerCar, session: SessionType24) -> None:
    """Time trial. Lap 1 is recorded up to 4511 m, then a flashback lands at 4154.3 m on the same lap.

    Expected: the recorder rolls back to the landing point. The delta manager isn't used in time trial, and the
    flashback doesn't start using it."""
    await player_car.session(session)
    await player_car.drive(FLYING, 1, 0.6, 1500.0, 3000.0, 4000.0, 4300.0, 4511.0)
    await player_car.flashback(FLYING, 1, 4154.3)

    assert player_car.in_progress_lap() == (1, [0.6, 1500.0, 3000.0, 4000.0, 4154.3])
    assert player_car.delta_laps() == {}


class CarFrame(NamedTuple):
    """The MOTION and CAR_TELEMETRY values a frame carries for the player, after its LAP_DATA."""
    x: float
    y: float
    z: float
    yaw: float
    kmph: int


# From the Monza recording either side of the rewind, at float32-exact values
BEFORE_REWIND = CarFrame(x=-439.75, y=-5.5, z=1086.25, yaw=-1.0, kmph=154)
AFTER_REWIND = CarFrame(x=-331.5, y=-2.5, z=427.5, yaw=-0.125, kmph=315)


async def _send_frame_copies(player_car: PlayerCar, frame: CarFrame) -> None:
    await player_car.position(frame.x, frame.y, frame.z, frame.yaw)
    await player_car.speed(frame.kmph)


async def _drive_frames(player_car: PlayerCar, status: LapData.DriverStatus, lap: int, distances: List[float],
                        frame: CarFrame) -> None:
    for distance in distances:
        await player_car.drive(status, lap, distance)
        await _send_frame_copies(player_car, frame)


@allure.story("Within a lap")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("The landing sample carries no position or speed from before the rewind")
async def test_flashback_landing_sample_has_no_pre_rewind_values(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice, quali or race. The game sends each frame's LAP_DATA first, then MOTION, then CAR_TELEMETRY. The car
    drives lap 1 to 4511 m at z 1086.25 m and 154 km/h. A flashback then takes it back to 4154.3 m, where it is at
    z 427.5 m and 315 km/h. It drives on to 5800 m and starts lap 2.
    Seen in test_data/f1_26_sp_monza_restricted_5lap.f1pcap at overall frame 26059.

    Expected: from 4154.3 m on, lap 1 holds only the position and speed from after the flashback. Nothing from
    before it is recorded, including at the landing, where the LAP_DATA arrives before the new MOTION and
    CAR_TELEMETRY."""
    await player_car.session(session)
    timed = racing_status(session)
    await _drive_frames(player_car, timed, 1, [0.6, 1500.0, 3000.0, 4000.0, 4300.0, 4511.0], BEFORE_REWIND)
    await player_car.flashback(timed, 1, 4154.3)
    await _send_frame_copies(player_car, AFTER_REWIND)
    await _drive_frames(player_car, timed, 1, [4300.0, 5800.0], AFTER_REWIND)
    await player_car.drive(timed, 2, 0.6)

    lap_1 = player_car.driver.m_tel_rec.export().completed_laps[0].telemetry
    samples = zip(lap_1["lap_distance"], lap_1["motion.position.z"], lap_1["speed"])
    from_before_rewind = [(round(distance, 1), z, kmph) for distance, z, kmph in samples
                          if round(distance, 1) >= 4154.3 and (z, kmph) != (AFTER_REWIND.z, AFTER_REWIND.kmph)]
    assert from_before_rewind == []

# ------------------------- AROUND A SPIN ------------------------------------------------------------------------------

SPIN = [0.6, 1500.0, 2000.0, 2000.0, 1970.0, 1950.0, 1965.0, 1990.0, 2100.0, 3000.0]


@allure.story("Around a spin")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("from_next_lap", [False, True], ids=["same lap", "over the line"])
@pytest.mark.parametrize(("landed", "driven", "landing"), [
    ("before the spin", 2, 1960.0), ("into the standstill", 3, 2000.0), ("into the reversing", 5, 1960.0),
    ("into the drive forwards", 7, 1970.0), ("after the spin", 9, 2500.0)],
    ids=["before", "standstill", "reversing", "forwards", "after"])
@title("A flashback {landed} keeps what was driven up to that moment")
async def test_flashback_around_a_spin(player_car: PlayerCar, session: SessionType24, from_next_lap: bool,
                                       landed: str, driven: int, landing: float) -> None:
    """Practice, quali or race. On lap 1 the car stops at 2000 m, reverses to 1950 m and drives on, so it is at 1960 to
    2000 m several times. A flashback lands at one of those times, from lap 1 or from 80 m into lap 2, and the car
    finishes the lap. f1_26_sp_race_austria_spin_backwards_flashback has one into the reversing and one into the drive
    forwards.

    Expected: lap 1 holds what was driven before the moment landed on, including the reversing, then the landing
    sample. Nothing undone is left, and nothing before it is lost."""
    await player_car.session(session)
    status = racing_status(session)
    await player_car.drive(status, 1, *SPIN)
    landed_after = player_car.lap_data()[driven - 1]
    if from_next_lap:
        await player_car.drive(status, 2, 0.6, 80.0)

    await player_car.flashback(status, 1, landing, after=landed_after)
    assert player_car.completed_laps() == {}
    assert player_car.in_progress_lap() == (1, [*SPIN[:driven], landing])

    await player_car.drive(status, 1, 3200.0)
    await player_car.drive(status, 2, 0.6)
    assert player_car.completed_laps() == {1: [*SPIN[:driven], landing, 3200.0]}


@allure.story("Around a spin")
@pytest.mark.parametrize("session", [RACE])
@title("A second flashback, to before the first one's landing, undoes both")
async def test_second_flashback_lands_before_the_first(player_car: PlayerCar, session: SessionType24) -> None:
    """Race. Lap 1 to 3000 m, a flashback to 2500 m, on to 2900 m, a flashback to 1800 m, then on to 2000 m.

    Expected: after each flashback, the samples driven before its landing and not undone by an earlier one."""
    await player_car.session(session)
    await player_car.drive(ON_TRACK, 1, 0.6, 1500.0, 2000.0, 2400.0, 3000.0)
    await player_car.flashback(ON_TRACK, 1, 2500.0)
    await player_car.drive(ON_TRACK, 1, 2900.0)
    assert player_car.in_progress_lap() == (1, [0.6, 1500.0, 2000.0, 2400.0, 2500.0, 2900.0])

    await player_car.flashback(ON_TRACK, 1, 1800.0)
    await player_car.drive(ON_TRACK, 1, 2000.0)
    assert player_car.in_progress_lap() == (1, [0.6, 1500.0, 1800.0, 2000.0])


# ------------------------- OVER THE LINE ------------------------------------------------------------------------------

@allure.story("Over the line")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("A flashback over the line redoes the previous lap")
async def test_race_flashback_over_the_line_redoes_the_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice, quali or race. Laps 1 and 2 are done and the car is a few seconds into lap 3, then a flashback lands
    back on lap 2 at 5750 m. The car crosses the line again, and drives lap 3 to the end.

    Expected: the landing drops lap 2's per-lap snapshot and the delta manager's lap 3. The recorder reopens lap 2,
    cut at the landing point. Crossing the line again stores lap 2 properly (it used to go missing, with lap 3
    holding lap 2's trace) and takes a new lap 2 snapshot. Lap 3 is then complete."""
    await player_car.session(session)
    timed = racing_status(session)
    await player_car.drive(timed, 1, 0.6, 2900.0, 5800.0)
    await player_car.drive(timed, 2, 0.6, 2900.0, 5700.0, 5800.0)
    await player_car.drive(timed, 3, 0.6, 100.0, 300.0)
    first_lap_2_snapshot = player_car.driver.m_per_lap_snapshots[2]

    await player_car.flashback(timed, 2, 5750.0)
    assert 2 not in player_car.driver.m_per_lap_snapshots and 1 in player_car.driver.m_per_lap_snapshots
    assert player_car.delta_laps() == {1: [0.6, 2900.0, 5800.0], 2: [0.6, 2900.0, 5700.0, 5750.0]}
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0]}
    assert player_car.in_progress_lap() == (2, [0.6, 2900.0, 5700.0, 5750.0])

    await player_car.drive(timed, 2, 5800.0)
    await player_car.drive(timed, 3, 0.6, 2900.0, 5800.0)
    await player_car.drive(timed, 4, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0],
                                    2: [0.6, 2900.0, 5700.0, 5750.0, 5800.0],
                                    3: [0.6, 2900.0, 5800.0]}
    assert player_car.driver.m_per_lap_snapshots[2] is not first_lap_2_snapshot
    assert 3 in player_car.driver.m_per_lap_snapshots

# ------------------------- ONTO THE OUT LAP ---------------------------------------------------------------------------

@allure.story("Onto the out lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback onto the out lap makes the next crossing start the lap again")
async def test_quali_flashback_onto_the_out_lap_restarts_the_line(
        player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. Out lap, the line, 149 m into the flying lap, then a flashback lands back on the out lap at
    -248.8 m. The car crosses the line again.

    Expected: the landing empties the in-progress lap down to the landing sample. The second crossing starts the lap
    again, so lap 1 holds only the flying lap, not the out lap samples after the landing. Snapshot re-baselining at
    that crossing is test_second_crossing_rebaselines_again (13.5)."""
    await player_car.session(session)
    await player_car.drive(GARAGE, 1, -5581.2)
    await player_car.drive(OUT_LAP, 1, -5581.1, -1000.0, -1.2)
    await player_car.drive(FLYING, 1, 0.6, 149.0)
    assert player_car.in_progress_lap() == (1, [0.6, 149.0])

    await player_car.flashback(OUT_LAP, 1, -248.8)
    assert player_car.in_progress_lap() == (1, [-248.8])

    await player_car.drive(OUT_LAP, 1, -100.0, -1.2)
    await player_car.drive(FLYING, 1, 0.6, 2900.0, 5800.0)
    await player_car.drive(FLYING, 2, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0]}

@allure.story("Onto the out lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback within the out lap records it from the landing")
async def test_flashback_within_the_out_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. On the out lap the lap timer stays at 0 throughout. The car drives from -5581.1 m to
    -1000 m, then a flashback lands at -2500 m. It drives on over the line and a flying lap.

    Expected: the out lap holds only the landing, since its lap times don't tell the samples before it apart. Nothing
    is lost by that: the flying lap starts over at the line, and is stored whole."""
    await player_car.session(session)
    await player_car.drive(OUT_LAP, 1, -5581.1, -4000.0, -3000.0, -2000.0, -1000.0)
    await player_car.flashback(OUT_LAP, 1, -2500.0)
    assert player_car.in_progress_lap() == (1, [-2500.0])

    await player_car.drive(OUT_LAP, 1, -1.2)
    await player_car.drive(FLYING, 1, 0.6, 2900.0, 5800.0)
    await player_car.drive(FLYING, 2, 0.6)
    assert player_car.completed_laps() == {1: [0.6, 2900.0, 5800.0]}


@allure.story("Onto the out lap")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flashback from an out lap back onto a flying lap is not a lap start")
async def test_landing_on_a_flying_lap_from_an_out_lap_is_not_a_lap_start(
        player_car: PlayerCar, session: SessionType24) -> None:
    """Practice or quali. Lap 2 is a flying lap, then an in lap through the pit lane without stopping, and an out lap on
    lap 3. A flashback from the out lap lands back on lap 2's flying lap at 3500 m. Constructed, not captured.

    Expected: the landing changes the status from OUT_LAP to FLYING_LAP but isn't a lap start, so the reopened lap 2
    keeps its samples below 3500 m."""
    await player_car.session(session)
    await player_car.drive(FLYING, 1, 2900.0, 5800.0)
    await player_car.drive(FLYING, 2, 0.6, 2900.0, 4000.0)
    await player_car.drive(IN_LAP, 2, 4500.0, 5809.8)
    await player_car.drive(OUT_LAP, 3, 0.1, 500.0)

    await player_car.flashback(FLYING, 2, 3500.0)
    assert player_car.in_progress_lap() == (2, [0.6, 2900.0, 3500.0])

    await player_car.drive(FLYING, 2, 5800.0)
    await player_car.drive(FLYING, 3, 0.6)
    assert player_car.completed_laps() == {1: [2900.0, 5800.0], 2: [0.6, 2900.0, 3500.0, 5800.0]}

# ------------------------- REWIND WITHOUT A FLBK ----------------------------------------------------------------------

AI = 1


async def _ai_drive(manager: InjectingTelemetryManager, packets: Packets, lap: int, *distances: float,
                    status: LapData.DriverStatus = FLYING) -> None:
    """One LAP_DATA per distance for the AI car (car 1), in status on lap."""
    for packet in packets.drive(AI, lap=lap, distances=list(distances), session_uid=UID, status=status):
        await manager.inject(packet)


async def _ai_session(manager: InjectingTelemetryManager, packets: Packets, session: SessionType24,
                      track: TrackID) -> None:
    """The SESSION and PARTICIPANTS packets for the player and the AI car."""
    await manager.inject(packets.session(session_uid=UID, session_type=session.name, track=track, total_laps=0,
                                         track_length=LAP_TRACK_LENGTHS[track]))
    await manager.inject(packets.participants(player("Bottas"), ai("Russell"), session_uid=UID))


async def _ai_fuel(manager: InjectingTelemetryManager, packets: Packets, fuel: float) -> None:
    await manager.inject(packets.car_status(fuel_and_ers(AI, fuel_in_tank=fuel), session_uid=UID))


def _ai_recording(state: SessionState) -> Tuple[Dict[int, List[float]], Optional[Tuple[int, List[float]]]]:
    """The AI car's recorded laps (lap -> distances) and its in-progress lap."""
    export = state.m_driver_data[AI].m_tel_rec.export()
    completed = {lap.metadata.lap_number: [round(d, 1) for d in lap.telemetry["lap_distance"]]
                 for lap in export.completed_laps}
    in_progress = export.in_progress_lap
    current = (None if in_progress is None else
               (in_progress.metadata.lap_number, [round(d, 1) for d in in_progress.telemetry["lap_distance"]]))
    return completed, current


def _ai_laps(state: SessionState) -> Tuple[Dict[int, List[float]], Optional[Tuple[int, List[float]]], float]:
    """The AI car's recorded laps (lap -> distances), its in-progress lap, and lap 2's snapshot fuel in kg."""
    fuel = state.m_driver_data[AI].m_per_lap_snapshots[2].m_car_status_packet.m_fuelInTank
    return *_ai_recording(state), round(fuel, 3)


@allure.story("Rewind without a FLBK")
@pytest.mark.parametrize("session", [FP])
@title("A rewind over the line with no FLBK redoes the lap")
async def test_unannounced_rewind_redoes_the_lap(manager: InjectingTelemetryManager, packets: Packets,
                                                 state: SessionState, session: SessionType24,
                                                 track: TrackID) -> None:
    """Practice, as in f1_26_sp_career_fp_singapore at overall frame 42594 (Russell, car 2), lap 2's end shortened to
    fit Monaco. The session time goes back 90 s with no FLBK, and every car with it. The AI has completed lap 2 with
    5.394 kg of fuel and is at 2832.9 m on lap 3. It lands on lap 2 at 3051.2 m with 5.848 kg, redoes the rest of lap 2
    and crosses onto lap 3 again with 5.39 kg.

    Expected: handled as a flashback. Lap 2 keeps what was driven before the landing, the reversing included, and is
    stored again on the second crossing with the redone lap's 5.39 kg. Lap 3 starts over at the line."""
    await _ai_session(manager, packets, session, track)
    await _ai_drive(manager, packets, 2, 24.5, 3060.0, 3000.0, 3300.0)
    await _ai_fuel(manager, packets, 5.394)
    await _ai_drive(manager, packets, 3, 1.1, 1000.0, 2832.9)
    assert _ai_laps(state) == ({2: [24.5, 3060.0, 3000.0, 3300.0]}, (3, [1.1, 1000.0, 2832.9]), 5.394)

    with allure.step("The session rewinds with no FLBK: the AI lands on lap 2 at 3051.2 m"):
        await unannounced_rewind(manager, packets, car(AI, lap=2, lap_distance=3051.2, status=FLYING), UID)
        await _ai_fuel(manager, packets, 5.848)
    await _ai_drive(manager, packets, 2, 3200.0)
    await _ai_fuel(manager, packets, 5.39)
    await _ai_drive(manager, packets, 3, 0.1)

    assert _ai_laps(state) == ({2: [24.5, 3060.0, 3000.0, 3051.2, 3200.0]}, (3, [0.1]), 5.39)


@allure.story("Rewind without a FLBK")
@pytest.mark.parametrize("session", [FP])
@pytest.mark.parametrize("back_to", [1, 0], ids=["three laps back", "to lap 0"])
@title("A lap count going back to lap {back_to} with no FLBK isn't a rewind, so the history stays")
async def test_lap_count_back_more_than_a_lap_keeps_the_history(manager: InjectingTelemetryManager,
                                                                packets: Packets, state: SessionState,
                                                                session: SessionType24, track: TrackID,
                                                                back_to: int) -> None:
    """Practice. An AI car completes laps 1 to 3 and is 1000 m into lap 4. Then one LAP_DATA with no FLBK puts it on
    lap 1, or on lap 0. A flashback goes back one lap at most, so neither is a rewind. Constructed, not captured.

    Expected: laps 1 to 3 keep their per-lap snapshots and recorded laps. Only the lap number follows the game."""
    await _ai_session(manager, packets, session, track)
    for lap in (1, 2, 3):
        await _ai_drive(manager, packets, lap, 0.5, 1500.0, 3000.0)
    await _ai_drive(manager, packets, 4, 0.5, 1000.0)
    completed, _ = _ai_recording(state)
    assert sorted(completed) == [1, 2, 3]

    with allure.step(f"No FLBK: the AI's lap count goes to {back_to}"):
        await _ai_drive(manager, packets, back_to, 1100.0)

    driver = state.m_driver_data[AI]
    assert _ai_recording(state)[0] == completed
    assert {1, 2, 3} <= set(driver.m_per_lap_snapshots)
    assert driver.m_lap_info.m_current_lap == back_to


@allure.story("Rewind without a FLBK")
@pytest.mark.parametrize("session", [FP])
@title("A rewind with no FLBK from an out lap onto a flying lap isn't a lap start")
async def test_unannounced_rewind_from_an_out_lap_is_not_a_lap_start(
        manager: InjectingTelemetryManager, packets: Packets, state: SessionState, session: SessionType24,
        track: TrackID) -> None:
    """Practice. An AI car drives lap 2 as a flying lap to 2000 m, then an in lap through the pit lane without
    stopping, and is 500 m into lap 3's out lap. The session then rewinds with no FLBK and the car lands on lap 2 at
    1500 m, flying: the status goes from OUT_LAP to FLYING_LAP in the same packet. Constructed, not captured.

    Expected: the rewind reopens lap 2, cut at the landing. The status change isn't a lap start, so the reopened lap
    keeps its samples from before it."""
    await _ai_session(manager, packets, session, track)
    await _ai_drive(manager, packets, 2, 0.5, 1000.0, 2000.0)
    await _ai_drive(manager, packets, 2, 2500.0, 3300.0, status=IN_LAP)
    await _ai_drive(manager, packets, 3, 0.1, 500.0, status=OUT_LAP)

    with allure.step("The session rewinds with no FLBK: the AI lands on lap 2 at 1500 m, flying"):
        await unannounced_rewind(manager, packets, car(AI, lap=2, lap_distance=1500.0, status=FLYING), UID)

    assert _ai_recording(state)[1] == (2, [0.5, 1000.0, 1500.0])

# ------------------------- SESSION TELEMETRY --------------------------------------------------------------------------

async def inject_session_temp(manager: InjectingTelemetryManager, packets: Packets, frame: int, overall_frame: int,
                              track_temp: int) -> None:
    """A Silverstone race SESSION packet on frame and overall_frame, with track_temp."""
    await manager.inject(packets.session(
        session_uid=UID, session_type=RACE.name, track=TrackID.Silverstone, total_laps=5,
        track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone], track_temp=track_temp, frame=frame,
        overall_frame=overall_frame))


async def inject_flashback(manager: InjectingTelemetryManager, packets: Packets, frame: int, overall_frame: int,
                           target: int) -> None:
    """A FLBK event on frame and overall_frame, going back to frame target."""
    await manager.inject(packets.event(PacketEventData.EventPacketType.FLASHBACK,
                                       PacketEventData.Flashback.from_values(frame_identifier=target),
                                       session_uid=UID, frame=frame, overall_frame=overall_frame))


async def inject_landing(manager: InjectingTelemetryManager, packets: Packets, frame: int, overall_frame: int) -> None:
    """The first packet where a rewind lands: an empty LAP_DATA on frame and overall_frame."""
    await manager.inject(packets.lap(session_uid=UID, frame=frame, overall_frame=overall_frame))


@allure.story("Environment telemetry")
@pytest.mark.parametrize("event", ["a FLBK event", "no event"])
@pytest.mark.parametrize("overall_ahead_by", [0, 293], ids=["first flashback", "after an earlier flashback"])
@allure.title("A rewind with {event} drops the environment samples it undid, the overall frame {overall_ahead_by} "
              "ahead ({packet_format})")
async def test_rewind_drops_undone_environment_samples(manager: InjectingTelemetryManager, packets: Packets,
                                                   state: SessionState, event: str, overall_ahead_by: int) -> None:
    """Race with a SESSION packet every 30 frames from frame 100, the track cooling a degree at each. The game goes
    back to frame 140, with a FLBK on frame 200 or with no event at all, as f1_26_sp_career_fp_singapore does at
    overall frame 42594. It lands with a LAP_DATA on frame 140, and the next SESSION packet is on frame 170. The
    game's frame goes back and its overall frame doesn't, so after an earlier flashback the overall frame is ahead:
    by 293 frames after the first flashback in f1_26_sp_baku_flashbacks. Constructed, not captured.

    Expected: the samples on frames 160 and 190, which the rewind undid, are dropped. The rest are kept, at their
    overall frames."""
    ahead = overall_ahead_by
    for frame, track_temp in ((100, 33), (130, 32), (160, 31), (190, 30)):
        await inject_session_temp(manager, packets, frame, frame + ahead, track_temp)
    if event == "a FLBK event":
        await inject_flashback(manager, packets, 200, 200 + ahead, target=140)
    await inject_landing(manager, packets, 140, 201 + ahead)
    await inject_session_temp(manager, packets, 170, 230 + ahead, 31)

    recorded = state.m_env_tel_rec.export().telemetry
    assert recorded["frame_id"].tolist() == [100 + ahead, 130 + ahead, 230 + ahead]
    assert recorded["track_temp"].tolist() == [33, 32, 31]


@allure.story("Environment telemetry")
@allure.title("A flashback past an earlier one's landing drops both abandoned stretches ({packet_format})")
async def test_chained_flashbacks_drop_both_abandoned_stretches(manager: InjectingTelemetryManager, packets: Packets,
                                                                 state: SessionState) -> None:
    """Race with a SESSION packet every 10 frames, the track temperature equal to the frame. Frames 0 to 100 are
    driven on overall frames 0 to 100. A FLBK on frame 100 goes back to frame 50, landing with a LAP_DATA on overall
    frame 101, and frames 60 to 80 are driven on overall frames 111 to 131. A FLBK on frame 80 goes back to frame 40,
    past the first landing, landing on overall frame 132, and the next SESSION packet is on frame 45, overall frame
    136. Back-to-back flashbacks as in f1_26_sp_baku_flashbacks, constructed.

    Expected: frames 0 to 30 and the sample on frame 45 are kept. Frames 40 to 100 of the first timeline and 60 to 80
    of the second are dropped: the landing frame's own old sample goes too."""
    for frame in range(0, 101, 10):
        await inject_session_temp(manager, packets, frame, frame, frame)
    await inject_flashback(manager, packets, 100, 100, target=50)
    await inject_landing(manager, packets, 50, 101)
    for frame in (60, 70, 80):
        await inject_session_temp(manager, packets, frame, frame + 51, frame)
    await inject_flashback(manager, packets, 80, 131, target=40)
    await inject_landing(manager, packets, 40, 132)
    await inject_session_temp(manager, packets, 45, 136, 45)

    recorded = state.m_env_tel_rec.export().telemetry
    assert recorded["frame_id"].tolist() == [0, 10, 20, 30, 136]
    assert recorded["track_temp"].tolist() == [0, 10, 20, 30, 45]
