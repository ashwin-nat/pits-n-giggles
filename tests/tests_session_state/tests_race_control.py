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

"""Race control message scenarios: the overall frame each message was issued on, and each involved car's own lap. The
save viewer finds an incident's samples in the lap recording from these two, so the frame each recorded sample holds is
covered here too.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Awaitable, Callable, Dict, List

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import F1PacketType, PacketEventData, SessionType24, TrackID
from lib.race_ctrl import MessageType, RaceCtrlMsgBase

from .harness import (ALL_SESSIONS, LAP_TRACK_LENGTHS, ON_TRACK, RACE,
                      InjectingTelemetryManager, PlayerCar, racing_status, title)
from .packet_helpers import (ALL_FORMATS, FIRST_MEDIUM_IDX, FIRST_SOFT_IDX,
                             Packets, ai, car, player)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
COLLISION_FORMATS = [2024, 2025, 2026]  # the 2023 game has no COLL event

pytestmark = allure.feature("Race control messages")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def start_race(manager: InjectingTelemetryManager, packets: Packets, track: TrackID) -> None:
    """A race on track with the player and three AI cars. No LAP_DATA yet."""
    await manager.inject(packets.session(session_uid=UID, session_type=RACE.name, track=track, total_laps=20,
                                         track_length=LAP_TRACK_LENGTHS[track]))
    await manager.inject(packets.participants(player("Player"), ai("Alpha"), ai("Bravo"), ai("Charlie"),
                                              session_uid=UID))


async def collide(manager: InjectingTelemetryManager, packets: Packets, car_1: int, car_2: int) -> None:
    """A COLL event between two cars."""
    await manager.inject(packets.event(
        PacketEventData.EventPacketType.COLLISION,
        PacketEventData.Collision.from_values(car_1, car_2, PacketEventData.Collision.CollisionSeverity.HIGH,
                                              packet_format=packets.packet_format),
        session_uid=UID))


def last_overall_frame(manager: InjectingTelemetryManager) -> int:
    """The last injected packet's overall frame."""
    return manager.injected[-1].m_header.m_overallFrameIdentifier


def last_message(state: SessionState, message_type: MessageType) -> RaceCtrlMsgBase:
    """The session's latest message, which must be of message_type."""
    message = state.m_race_ctrl.messages[-1]
    assert message.message_type == message_type
    return message

def recorded_frames(player_car: PlayerCar) -> Dict[int, List[float]]:
    """The frame_id of every sample in the player's lap recording, per lap number, the in-progress lap included."""
    export = player_car.driver.exportTelemetry()
    laps = [*export.completed_laps, *([export.in_progress_lap] if export.in_progress_lap else [])]
    return {lap.metadata.lap_number: lap.telemetry["frame_id"].tolist() for lap in laps}


def lap_data_frames(manager: InjectingTelemetryManager) -> List[int]:
    """The overall frame of every LAP_DATA injected so far, oldest first."""
    return [packet.m_header.m_overallFrameIdentifier for packet in manager.injected
            if packet.m_header.m_packetId == F1PacketType.LAP_DATA]

# ------------------------- EVENT PACKETS ------------------------------------------------------------------------------

@allure.story("Messages from event packets")
@pytest.mark.parametrize("packet_format", COLLISION_FORMATS, indirect=True)
@allure.title("A collision with a lapped car stores each car's own lap ({track.name}, {packet_format})")
async def test_collision_with_a_lapped_car(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                                           track: TrackID) -> None:
    """Race. Alpha leads on lap 13, Bravo is a lap down on lap 12, and the player two down on lap 11. Bravo hits the
    player while lapping them. Built by hand: no recording has a collision with a lapped car.

    Expected: the message has the event's overall frame, lap 12 for Bravo and lap 11 for the player. Its lap_number
    stays the leader's."""
    await start_race(manager, packets, track)
    await manager.inject(packets.lap(car(1, lap=13, lap_distance=2500.0, position=1),
                                     car(2, lap=12, lap_distance=1000.0, position=2),
                                     car(0, lap=11, lap_distance=1004.0, position=3), session_uid=UID))
    await collide(manager, packets, 2, 0)

    message = last_message(state, MessageType.COLLISION)
    assert message.frame_id == last_overall_frame(manager)
    assert (message.involved_drivers, message.car_laps) == ([2, 0], [12, 11])
    assert message.lap_number == 13


@allure.story("Messages from event packets")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("An overtake on the line stores each car's own lap ({track.name}, {packet_format})")
async def test_overtake_across_the_line(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                                        track: TrackID) -> None:
    """Race. Alpha passes the player at the line: Alpha is 1 m into lap 20, the player 13 m short of it on lap 19.
    f1_26_sp_baku_flashbacks has a penalty with its two cars placed like this.

    Expected: the message has the event's overall frame, lap 20 for Alpha and lap 19 for the player."""
    await start_race(manager, packets, track)
    await manager.inject(packets.lap(car(1, lap=20, lap_distance=1.0, position=1),
                                     car(0, lap=19, lap_distance=LAP_TRACK_LENGTHS[track] - 13.0, position=2),
                                     session_uid=UID))
    await manager.inject(packets.event(PacketEventData.EventPacketType.OVERTAKE,
                                       PacketEventData.Overtake.from_values(1, 0), session_uid=UID))

    message = last_message(state, MessageType.OVERTAKE)
    assert message.frame_id == last_overall_frame(manager)
    assert (message.involved_drivers, message.car_laps) == ([1, 0], [20, 19])


@allure.story("Messages from event packets")
@pytest.mark.parametrize("packet_format", COLLISION_FORMATS, indirect=True)
@allure.title("A collision undone by a flashback keeps its frame, and the flashback's is later "
              "({track.name}, {packet_format})")
async def test_collision_undone_by_a_flashback(manager: InjectingTelemetryManager, packets: Packets,
                                               state: SessionState, track: TrackID) -> None:
    """Race. The player and Alpha collide on lap 2, then the player flashes back to before the collision.

    Expected: the collision message stays as it was issued. The flashback message has a higher overall frame, as that
    count never goes back, and no car laps, as it's about no car."""
    await start_race(manager, packets, track)
    await manager.inject(packets.lap(car(1, lap=2, lap_distance=1500.0), car(0, lap=2, lap_distance=1497.0),
                                     session_uid=UID))
    await collide(manager, packets, 0, 1)
    collision = last_message(state, MessageType.COLLISION)
    collision_frame = last_overall_frame(manager)

    await manager.inject(packets.event(PacketEventData.EventPacketType.FLASHBACK,
                                       PacketEventData.Flashback.from_values(frame_identifier=2), session_uid=UID))
    flashback_frame = last_overall_frame(manager)
    await manager.inject(packets.lap(car(1, lap=2, lap_distance=1200.0), car(0, lap=2, lap_distance=1190.0),
                                     session_uid=UID, frame=3))

    assert (collision.frame_id, collision.car_laps) == (collision_frame, [2, 2])
    flashback = last_message(state, MessageType.FLASHBACK)
    assert flashback.frame_id == flashback_frame > collision_frame
    assert flashback.car_laps == []


@allure.story("Messages from event packets")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("An overtake before the first LAP_DATA has no laps ({track.name}, {packet_format})")
async def test_overtake_before_any_lap_data(manager: InjectingTelemetryManager, packets: Packets,
                                            state: SessionState, track: TrackID) -> None:
    """Race, joined partway: an overtake arrives before any LAP_DATA.

    Expected: the message names both cars, with no lap for either."""
    await start_race(manager, packets, track)
    await manager.inject(packets.event(PacketEventData.EventPacketType.OVERTAKE,
                                       PacketEventData.Overtake.from_values(1, 0), session_uid=UID))

    assert last_message(state, MessageType.OVERTAKE).car_laps == [None, None]

# ------------------------- THE BACKEND'S OWN MESSAGES -----------------------------------------------------------------

async def _enter_pits(player_car: PlayerCar) -> None:
    await player_car.drive(ON_TRACK, 2, 1200.0, in_pits=True)


async def _damage_wing(player_car: PlayerCar) -> None:
    await player_car.car_damage(5.0, rear_wing=20)


async def _change_wing(player_car: PlayerCar) -> None:
    await _damage_wing(player_car)
    await player_car.car_damage(5.0)


async def _change_tyres(player_car: PlayerCar) -> None:
    await player_car.tyre_sets(FIRST_MEDIUM_IDX)
    await player_car.car_damage(0.0)
    if player_car.track == TrackID.Monaco:  # the change waits for the line too, as the garage is before it
        await player_car.drive(ON_TRACK, 3, 1.0)


async def _hand_to_ai(player_car: PlayerCar) -> None:
    await player_car.manager.inject(player_car.packets.participants(ai("Player"), session_uid=player_car.session_uid))


# What makes the backend issue each message. The last packet sent is the one that does
TRIGGERS: Dict[str, Callable[[PlayerCar], Awaitable[None]]] = {
    "PITTING": _enter_pits,
    "CAR_DAMAGE": _damage_wing,
    "WING_CHANGE": _change_wing,
    "TYRE_CHANGE": _change_tyres,
    "DRIVER_AI_STATUS_CHANGE": _hand_to_ai,
}


@allure.story("Messages the backend issues itself")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("message_type", list(TRIGGERS))
@allure.title("A {message_type} message has its packet's frame and the car's lap ({track.name}, {packet_format})")
async def test_backend_issued_message(player_car: PlayerCar, manager: InjectingTelemetryManager, state: SessionState,
                                      message_type: str) -> None:
    """Race. On lap 2 the player enters the pits, damages the rear wing, gets it replaced, changes tyres, or hands the
    car to the AI. At Monaco the tyre change is only issued once the car starts lap 3.

    Expected: the message has the overall frame of the packet that caused it, and the player's lap."""
    await player_car.session(RACE)
    await player_car.baseline(ON_TRACK, 5.0, fuel=20.0, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(ON_TRACK, 2, 1.0, 1000.0)
    await TRIGGERS[message_type](player_car)

    message = last_message(state, MessageType[message_type])
    assert message.frame_id == last_overall_frame(manager)
    assert message.car_laps == [player_car.driver.m_lap_info.m_current_lap]

# ------------------------- FRAMES IN THE LAP RECORDING ----------------------------------------------------------------

@allure.story("Frames in the lap recording")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
@title("Every recorded sample has its packet's overall frame")
async def test_samples_have_their_packets_frame(player_car: PlayerCar, manager: InjectingTelemetryManager,
                                                session: SessionType24) -> None:
    """Any session type. Three samples on lap 1, up to the line, and two on lap 2, with other packets in between,
    which take frames of their own.

    Expected: both laps hold the overall frames of their LAP_DATA packets, not of the packets between them."""
    status = racing_status(session)
    await player_car.session(session)
    await player_car.drive(status, 1, 100.0, 200.0)
    await player_car.speed(250)
    await player_car.car_damage(1.0)
    await player_car.drive(status, 1, LAP_TRACK_LENGTHS[player_car.track] - 2.0)
    await player_car.speed(260)
    await player_car.drive(status, 2, 5.0, 100.0)

    frames = lap_data_frames(manager)
    assert recorded_frames(player_car) == {1: frames[:3], 2: frames[3:]}


@allure.story("Frames in the lap recording")
@pytest.mark.parametrize("packet_format", COLLISION_FORMATS, indirect=True)
@pytest.mark.parametrize(("landing_lap", "landing_distance"), [(2, 1000.5), (1, 2500.5)],
                         ids=["same lap", "lap before"])
@allure.title("A collision undone by a flashback to lap {landing_lap} has no samples around its frame "
              "({track.name}, {packet_format})")
async def test_undone_collision_has_no_samples(player_car: PlayerCar, manager: InjectingTelemetryManager,
                                               packets: Packets, state: SessionState, landing_lap: int,
                                               landing_distance: float) -> None:
    """Race. The player collides with another car on lap 2, between samples at 1500 and 1501 m, then flashes back to
    1000.5 m on lap 2 or to 2500.5 m on lap 1, and drives on.

    Expected: before the flashback, the lap has a sample on the frame before the collision and on the one after.
    After it, every sample is from before the undone stretch or from after the flashback, so the collision's frame
    falls in a gap between them."""
    await player_car.session(RACE)
    await player_car.drive(ON_TRACK, 1, 1.0, 2500.0, 3000.0)
    await player_car.drive(ON_TRACK, 2, 1.0, 1000.0, 1500.0)
    await collide(manager, packets, 0, 1)
    collision_frame = last_message(state, MessageType.COLLISION).frame_id
    await player_car.drive(ON_TRACK, 2, 1501.0)
    assert recorded_frames(player_car)[2][-2:] == [collision_frame - 1, collision_frame + 1]
    before = lap_data_frames(manager)

    await player_car.flashback(ON_TRACK, landing_lap, landing_distance)
    flashback_frame = last_message(state, MessageType.FLASHBACK).frame_id
    await player_car.drive(ON_TRACK, landing_lap, landing_distance + 1.0)

    after = [flashback_frame + 1, flashback_frame + 2]
    assert recorded_frames(player_car) == ({1: before[:3], 2: [*before[3:5], *after]} if landing_lap == 2
                                           else {1: [*before[:2], *after]})


@allure.story("Frames in the lap recording")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("Frames start again after a session restart ({track.name}, {packet_format})")
async def test_frames_start_again_after_a_restart(player_car: PlayerCar, manager: InjectingTelemetryManager,
                                                  packets: Packets) -> None:
    """Race, as in f1_25_mp_coop_race_australia. The player drives into lap 2, then the race is restarted on the same
    session UID: SEND and SSTA on overall frame 0, and a LAP_DATA that starts the overall frame count over.

    Expected: that LAP_DATA clears the state and isn't recorded. The recording then holds the restarted race only,
    with the low frames of its own LAP_DATA packets."""
    await player_car.session(RACE)
    await player_car.drive(ON_TRACK, 1, 100.0, 200.0, 300.0)
    await player_car.drive(ON_TRACK, 2, 5.0)
    for event in (PacketEventData.EventPacketType.SESSION_ENDED, PacketEventData.EventPacketType.SESSION_STARTED):
        await manager.inject(packets.event(event, None, session_uid=player_car.session_uid, overall_frame=0))
    driven_before = len(lap_data_frames(manager))
    last_frame_before = lap_data_frames(manager)[-1]

    packets.restart_frames()
    await player_car.drive(ON_TRACK, 1, 1.0)
    await player_car.session(RACE)
    await player_car.drive(ON_TRACK, 1, 100.0, 200.0)

    cleared_on, *frames = lap_data_frames(manager)[driven_before:]
    assert cleared_on == 0
    assert max(frames) < last_frame_before
    assert recorded_frames(player_car) == {1: frames}
