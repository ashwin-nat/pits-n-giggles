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
covered here too. The last sections cover which messages are left after a flashback.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Awaitable, Callable, Dict, List, Optional, Tuple

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import F1PacketType, PacketEventData, SessionType24, TrackID
from lib.f1_types.packet_2_lap_data import LapData
from lib.race_ctrl import MessageType, RaceCtrlMsgBase

from .harness import (ALL_SESSIONS, FP, LAP_TRACK_LENGTHS, ON_TRACK, QUALI,
                      RACE, InjectingTelemetryManager, PlayerCar, racing_status, title)
from .packet_helpers import (ALL_FORMATS, FIRST_MEDIUM_IDX, FIRST_SOFT_IDX,
                             CarSpec, DamageSpec, Packets, ai, car, damage,
                             player)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
COLLISION_FORMATS = [2024, 2025, 2026]  # the 2023 game has no COLL event
EVENT = PacketEventData.EventPacketType
IN_PITS = LapData.PitStatus.PITTING.value
PLAYER, RUSSELL, GASLY, LAWSON = range(4)  # the cars of a Grid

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
@allure.title("A flashback has a later frame than the collision it undid "
              "({track.name}, {packet_format})")
async def test_collision_undone_by_a_flashback(manager: InjectingTelemetryManager, packets: Packets,
                                               state: SessionState, track: TrackID) -> None:
    """Race. The player and Alpha collide on lap 2, then the player flashes back to before the collision.

    Expected: the flashback message has a higher overall frame than the collision had, as that count never goes back,
    and no car laps, as it's about no car. It's the only message left."""
    # The player and Alpha collide on lap 2
    await start_race(manager, packets, track)
    await manager.inject(packets.lap(car(1, lap=2, lap_distance=1500.0), car(0, lap=2, lap_distance=1497.0),
                                     session_uid=UID))
    await collide(manager, packets, 0, 1)
    collision = last_message(state, MessageType.COLLISION)
    collision_frame = last_overall_frame(manager)

    # The flashback, then the landing: both cars back before the collision
    await manager.inject(packets.event(PacketEventData.EventPacketType.FLASHBACK,
                                       PacketEventData.Flashback.from_values(frame_identifier=2), session_uid=UID))
    flashback_frame = last_overall_frame(manager)
    await manager.inject(packets.lap(car(1, lap=2, lap_distance=1200.0), car(0, lap=2, lap_distance=1190.0),
                                     session_uid=UID, frame=3))

    # The collision had its own frame, the flashback has a later one, and only the flashback is left
    assert (collision.frame_id, collision.car_laps) == (collision_frame, [2, 2])
    flashback = last_message(state, MessageType.FLASHBACK)
    assert flashback.frame_id == flashback_frame > collision_frame
    assert flashback.car_laps == []
    assert state.m_race_ctrl.messages == [flashback]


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

# ------------------------- FLASHBACK HELPERS --------------------------------------------------------------------------

class Grid:
    """The player and three AI cars on lap 2 of one session."""

    def __init__(self, manager: InjectingTelemetryManager, packets: Packets, session: SessionType24) -> None:
        self.manager = manager
        self.packets = packets
        self.session = session

    @property
    def frame(self) -> int:
        """The frame of the last packet sent."""
        return self.manager.injected[-1].m_header.m_frameIdentifier

    async def start(self) -> None:
        """SESSION, PARTICIPANTS, then the cars on lap 2 with no damage."""
        with allure.step(f"{self.session}: four cars on lap 2"):
            await self.manager.inject(self.packets.session(
                session_uid=UID, session_type=self.session.name, track=TrackID.Silverstone, total_laps=5,
                track_length=LAP_TRACK_LENGTHS[TrackID.Silverstone]))
            await self.manager.inject(self.packets.participants(
                player("Player"), ai("Russell"), ai("Gasly"), ai("Lawson"), session_uid=UID))
            await self.damage()
            await self.drive(1000.0)

    async def drive(self, distance: float, pitting: Optional[int] = None) -> None:
        """LAP_DATA with every car on lap 2 around distance. The pitting car, if any, is in the pits."""
        await self.manager.inject(self.packets.lap(*self._cars(distance, pitting), session_uid=UID))

    async def damage(self, *cars: DamageSpec) -> None:
        """CAR_DAMAGE. A car not in cars has no damage."""
        await self.manager.inject(self.packets.car_damage(*cars, session_uid=UID))

    async def event(self, event: PacketEventData.EventPacketType, details: object,
                    frame: Optional[int] = None, session_time: Optional[float] = None) -> None:
        """An EVENT packet, on frame and at session_time (seconds) if given."""
        await self.manager.inject(self.packets.event(event, details, session_uid=UID, frame=frame,
                                                     session_time=session_time))

    async def overtake(self, overtaking: int, overtaken: int, frame: Optional[int] = None) -> None:
        """An OVERTAKE event."""
        await self.event(EVENT.OVERTAKE, PacketEventData.Overtake.from_values(overtaking, overtaken), frame)

    async def collision(self, car_1: int, car_2: int, frame: Optional[int] = None) -> None:
        """A COLLISION event, of low severity."""
        await self.event(EVENT.COLLISION, PacketEventData.Collision.from_values(
            car_1, car_2, severity=PacketEventData.Collision.CollisionSeverity.LOW,
            packet_format=self.packets.packet_format), frame)

    async def flashback(self, landing_frame: int, distance: float, pitting: Optional[int] = None) -> None:
        """A FLBK event, then the landing in the game's order: CAR_DAMAGE with no damage, then LAP_DATA, both back on
        landing_frame."""
        with allure.step(f"Flashback, landing on frame {landing_frame} at {distance} m"):
            await self.event(EVENT.FLASHBACK, PacketEventData.Flashback.from_values(frame_identifier=landing_frame))
            await self.manager.inject(self.packets.car_damage(session_uid=UID, frame=landing_frame))
            await self.manager.inject(self.packets.lap(*self._cars(distance, pitting), session_uid=UID,
                                                       frame=landing_frame))

    def _cars(self, distance: float, pitting: Optional[int]) -> List[CarSpec]:
        return [car(index, lap=2, lap_distance=distance - 20.0 * index, status=racing_status(self.session),
                    pit_status=IN_PITS if index == pitting else LapData.PitStatus.NONE.value)
                for index in (PLAYER, RUSSELL, GASLY, LAWSON)]


@pytest.fixture(name="grid")
def _grid(manager: InjectingTelemetryManager, packets: Packets, session: SessionType24) -> Grid:
    """The four cars. Put them on track with await grid.start()."""
    return Grid(manager, packets, session)


def _listed(messages: List[RaceCtrlMsgBase]) -> List[Tuple[str, List[int]]]:
    """(message type, car indices) per message."""
    return [(str(message.message_type), message.involved_drivers) for message in messages]


def _session_messages(state: SessionState) -> List[Tuple[str, List[int]]]:
    return _listed(state.m_race_ctrl.messages)


def _driver_messages(state: SessionState, index: int) -> List[Tuple[str, List[int]]]:
    return _listed(state.m_driver_data[index].m_race_ctrl.messages)

# ------------------------- UNDONE BY A FLASHBACK ----------------------------------------------------------------------

@allure.story("Undone by a flashback")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("A flashback removes the race control messages it undid ({session}, {packet_format})")
async def test_flashback_drops_the_undone_messages(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. Russell overtakes Gasly. After that, Lawson overtakes the player, and the player goes
    through the speed trap. A flashback lands between the two overtakes. Lawson then overtakes the player again, a few
    frames earlier than the first time, and the player doesn't reach the speed trap.
    Seen in every flashback recording, such as test_data/f1_26_sp_baku_flashbacks.f1pcap.

    Expected: after the landing only Russell's overtake and the flashback are listed, for the session and for each
    driver. Lawson's overtake is then listed once. The messages that stay keep their IDs, and the new one gets the next
    ID after the last one, as the save viewer tells messages apart by ID."""
    # An overtake that stays, as it's before the landing
    await grid.start()
    await grid.overtake(RUSSELL, GASLY)

    # The point the flashback will land on, then driving past it
    await grid.drive(1100.0)
    landing_frame = grid.frame
    for distance in (1200.0, 1300.0, 1400.0, 1500.0):
        await grid.drive(distance)

    # An overtake and a speed trap that the flashback undoes
    await grid.overtake(LAWSON, PLAYER)
    await grid.event(EVENT.SPEED_TRAP_TRIGGERED, PacketEventData.SpeedTrap.from_values(PLAYER, 315.0))

    # After the landing, only the first overtake and the flashback are left, for the session and each driver
    await grid.flashback(landing_frame, 1100.0)
    assert _session_messages(state) == [("OVERTAKE", [RUSSELL, GASLY]), ("FLASHBACK", [])]
    assert _driver_messages(state, PLAYER) == []
    assert _driver_messages(state, LAWSON) == []
    assert _driver_messages(state, GASLY) == [("OVERTAKE", [RUSSELL, GASLY])]

    # The overtake happens again, and is listed once
    await grid.overtake(LAWSON, PLAYER, frame=landing_frame + 2)
    assert _session_messages(state) == [("OVERTAKE", [RUSSELL, GASLY]), ("FLASHBACK", []),
                                        ("OVERTAKE", [LAWSON, PLAYER])]
    assert _driver_messages(state, PLAYER) == [("OVERTAKE", [LAWSON, PLAYER])]

    # IDs 1 and 2 went with the undone messages, and aren't used again
    assert [message["id"] for message in state.m_race_ctrl.toJSON()] == [0, 3, 4]


@allure.story("Undone by a flashback")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", COLLISION_FORMATS, indirect=True)
@allure.title("A flashback removes the collisions it undid ({session}, {packet_format})")
async def test_flashback_drops_the_undone_collisions(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. Russell and Gasly collide. After that, the player hits Gasly, then Lawson. A flashback
    lands before both hits. The player hits Gasly again, and avoids Lawson.
    Seen in test_data/f1_26_sp_race_austria_backmarker_incidents.f1pcap at overall frame 8917, where Stroll hits Hadjar
    again and avoids Verstappen, Hulkenberg, Lawson and Gasly.

    Expected: the player has one collision, with Gasly, and Lawson has none. The session has that one and Russell's."""
    # A collision that stays, as it's before the landing
    await grid.start()
    await grid.collision(RUSSELL, GASLY)

    # The point the flashback will land on, then driving past it
    await grid.drive(1100.0)
    landing_frame = grid.frame
    for distance in (1200.0, 1300.0, 1400.0, 1500.0):
        await grid.drive(distance)

    # Two collisions that the flashback undoes
    await grid.collision(PLAYER, GASLY)
    await grid.collision(PLAYER, LAWSON)

    # After the landing, the player hits Gasly again and avoids Lawson
    await grid.flashback(landing_frame, 1100.0)
    await grid.collision(PLAYER, GASLY, frame=landing_frame + 2)

    # The session has the first collision and the repeated one
    assert _session_messages(state) == [("COLLISION", [RUSSELL, GASLY]), ("FLASHBACK", []),
                                        ("COLLISION", [PLAYER, GASLY])]

    # Each driver has only their own, and Lawson has none
    assert _driver_messages(state, PLAYER) == [("COLLISION", [PLAYER, GASLY])]
    assert _driver_messages(state, GASLY) == [("COLLISION", [RUSSELL, GASLY]), ("COLLISION", [PLAYER, GASLY])]
    assert _driver_messages(state, LAWSON) == []


@allure.story("Undone by a flashback")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("An event just before the landing's session time stays ({session}, {packet_format})")
async def test_event_just_before_the_landing_time_stays(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. Lawson goes through the speed trap, then a flashback lands 16 ms later than that in
    session time, but on a frame number 2 lower: the two counters don't line up exactly across a rewind.
    Seen in test_data/f1_24_sp_austria_flashback.f1pcap at overall frame 2843, for car 19. The game doesn't send that
    speed trap again, though it does send the ones after the landing's session time again.

    Expected: the speed trap stays listed. Dropping it would lose it, since it isn't reported again."""
    # The point the flashback will land on
    await grid.start()
    await grid.drive(1100.0)
    landing_frame = grid.frame

    # A speed trap 16 ms before the landing in session time, but 2 frames after it
    await grid.event(EVENT.SPEED_TRAP_TRIGGERED, PacketEventData.SpeedTrap.from_values(LAWSON, 315.0),
                     frame=landing_frame + 2, session_time=landing_frame / 60.0 - 0.016)

    # Driving on, then the flashback
    for distance in (1200.0, 1300.0, 1400.0):
        await grid.drive(distance)
    await grid.flashback(landing_frame, 1100.0)

    # The speed trap is still listed, for the session and for Lawson
    assert _session_messages(state) == [("SPEED_TRAP_RECORD", [LAWSON]), ("FLASHBACK", [])]
    assert _driver_messages(state, LAWSON) == [("SPEED_TRAP_RECORD", [LAWSON])]


@allure.story("Undone by a flashback")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("A flashback past an earlier one keeps both flashbacks listed ({session}, {packet_format})")
async def test_flashback_past_an_earlier_one_keeps_both(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. Lawson overtakes the player, and a flashback lands before that. Lawson overtakes again,
    and a second flashback lands before the first one's landing.
    Seen in test_data/f1_26_sp_baku_flashbacks.f1pcap at overall frames 113617 and 114271.

    Expected: both flashbacks are listed, since both were used. Neither overtake is. Both keep their IDs."""
    # The points the two flashbacks will land on, the second one's first, then driving past them
    await grid.start()
    second_landing = grid.frame
    await grid.drive(1100.0)
    first_landing = grid.frame
    for distance in (1200.0, 1300.0, 1400.0, 1500.0):
        await grid.drive(distance)

    # An overtake, undone by the first flashback
    await grid.overtake(LAWSON, PLAYER)
    await grid.flashback(first_landing, 1100.0)

    # The overtake again, undone by the second flashback, which lands before the first one did
    await grid.overtake(LAWSON, PLAYER, frame=first_landing + 2)
    await grid.flashback(second_landing, 1000.0)

    # Only the two flashbacks are left, with the IDs they were given
    assert _session_messages(state) == [("FLASHBACK", []), ("FLASHBACK", [])]
    assert _driver_messages(state, LAWSON) == []
    assert [message["id"] for message in state.m_race_ctrl.toJSON()] == [1, 3]

# ------------------------- CAUSED BY THE REWIND -----------------------------------------------------------------------

@allure.story("Caused by the rewind")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("Wing damage undone by a flashback isn't a wing change ({session}, {packet_format})")
async def test_undone_wing_damage_is_not_a_wing_change(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. The player damages the rear wing, then a flashback lands before that. The landing's
    CAR_DAMAGE, which the game sends before its LAP_DATA, has the wing at 0% again.
    Seen in test_data/f1_26_sp_race_austria_backmarker_incidents.f1pcap at overall frame 8917, for three cars.

    Expected: only the flashback is listed. Neither the damage nor a wing change is."""
    # The point the flashback will land on, then driving past it
    await grid.start()
    landing_frame = grid.frame
    for distance in (1100.0, 1200.0, 1300.0):
        await grid.drive(distance)

    # The wing gets damaged, and the flashback lands with it whole again
    await grid.damage(damage(PLAYER, tyre_wear=0.0, rear_wing_damage=20))
    await grid.flashback(landing_frame, 1000.0)

    # No damage and no wing change, for the session or the player
    assert _session_messages(state) == [("FLASHBACK", [])]
    assert _driver_messages(state, PLAYER) == []


@allure.story("Caused by the rewind")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("A flashback that puts a car back in the pits isn't a second pit entry ({session}, {packet_format})")
async def test_landing_in_the_pits_is_not_a_second_pit_entry(grid: Grid, state: SessionState) -> None:
    """Practice, quali or race. Russell enters the pits and leaves them. A flashback then lands while Russell was still
    in the pits.
    Seen in test_data/f1_25_sp_aus_5lap_1stop_flashback.f1pcap at overall frame 12095, for car 19.

    Expected: Russell's pit entry is listed once, from before the landing."""
    # Russell enters the pits. The flashback will land while they're still in there
    await grid.start()
    await grid.drive(1100.0, pitting=RUSSELL)
    await grid.drive(1200.0, pitting=RUSSELL)
    landing_frame = grid.frame

    # Russell leaves the pits
    for distance in (1300.0, 1400.0, 1500.0):
        await grid.drive(distance)

    # The landing puts Russell back in the pits
    await grid.flashback(landing_frame, 1200.0, pitting=RUSSELL)

    # Only the first pit entry is listed
    assert _session_messages(state) == [("PITTING", [RUSSELL]), ("FLASHBACK", [])]
    assert _driver_messages(state, RUSSELL) == [("PITTING", [RUSSELL])]
