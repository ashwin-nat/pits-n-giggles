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

"""Memory: what the session state keeps per sample. Every full garbage collection walks every tracked object the
state holds, so the state must grow per lap, never per sample."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import gc

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import TrackID

from .harness import LAP_TRACK_LENGTHS, InjectingTelemetryManager, gc_visits
from .packet_helpers import (ALL_FORMATS, Packets, ai, car, damage, fuel_and_ers, player, speed,
                             world_position)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
NUM_CARS = 20
LAP_TIME_MS = 90_000
SPARSE_FRAMES_PER_LAP = 100
DENSE_FRAMES_PER_LAP = 400
# Fills the 1500-sample rolling histories (tyre wear) and gets past the tyre wear regression's one-off jump
WARMUP_LAPS = 4
MEASURED_LAPS = 2

pytestmark = [allure.feature("Memory"), pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

class Race:
    """A race of NUM_CARS cars on track, every car side by side. Each frame sends every per-frame packet type."""

    def __init__(self, manager: InjectingTelemetryManager, packets: Packets, track: TrackID) -> None:
        self.manager = manager
        self.packets = packets
        self.track = track
        self.lap = 1

    async def session(self) -> None:
        """A SESSION packet on the next frame."""
        await self.manager.inject(self.packets.session(
            session_uid=UID, session_type="RACE", track=self.track, total_laps=20,
            track_length=LAP_TRACK_LENGTHS[self.track]))

    async def start(self) -> None:
        """SESSION and PARTICIPANTS."""
        await self.session()
        drivers = [player("Player")] + [ai(f"AI {index}") for index in range(1, NUM_CARS)]
        await self.manager.inject(self.packets.participants(*drivers, session_uid=UID))

    async def drive_lap(self, frames: int) -> None:
        """One lap for every car in frames frames, then on to the next lap."""
        track_length = LAP_TRACK_LENGTHS[self.track]
        for frame in range(frames):
            distance = (frame + 0.5) / frames * track_length
            lap_time_ms = frame * LAP_TIME_MS // frames
            fuel = 100.0 - self.lap - frame / frames
            wear = 2.0 * (self.lap - 1 + frame / frames)
            cars = range(NUM_CARS)
            await self.manager.inject(self.packets.lap(
                *[car(index, lap=self.lap, lap_distance=distance, lap_time_ms=lap_time_ms) for index in cars],
                session_uid=UID))
            await self.manager.inject(self.packets.car_telemetry(*[speed(index, 250) for index in cars],
                                                                 session_uid=UID))
            await self.manager.inject(self.packets.car_status(*[fuel_and_ers(index, fuel_in_tank=fuel)
                                                                for index in cars], session_uid=UID))
            await self.manager.inject(self.packets.motion(
                *[world_position(index, x=distance, y=0.0, z=float(index), yaw=0.0) for index in cars],
                session_uid=UID))
            await self.manager.inject(self.packets.car_damage(*[damage(index, wear) for index in cars],
                                                              session_uid=UID))
            if self.packets.packet_format >= 2026:
                await self.manager.inject(self.packets.car_telemetry_2(session_uid=UID))
            # The game sends one every 30 frames, too few for the bound below to catch a per-sample store
            await self.session()
        self.lap += 1


async def growth_per_lap(race: Race, state: SessionState, frames: int) -> float:
    """Drive MEASURED_LAPS laps of frames frames each. Returns the GC visits the state gained per lap."""
    gc.collect()
    before = gc_visits(state)
    for _ in range(MEASURED_LAPS):
        await race.drive_lap(frames)
    gc.collect()
    return (gc_visits(state) - before) / MEASURED_LAPS

# ------------------------- TESTS --------------------------------------------------------------------------------------

@allure.story("Per-sample storage")
@allure.title("The state grows per lap, not per sample ({track}, {packet_format})")
async def test_state_growth_does_not_scale_with_samples(manager: InjectingTelemetryManager, packets: Packets,
                                                        state: SessionState, track: TrackID) -> None:
    """Drives 20 cars through a race, sending LAP_DATA, CAR_TELEMETRY, CAR_STATUS, MOTION, CAR_DAMAGE (and
    CAR_TELEMETRY_2 in 2026) and SESSION every frame. After 4 warm-up laps at 400 frames a lap, which fill the bounded
    histories, it measures what a full collection walks through the session state (gc_visits) over 2 laps at 100
    frames a lap, then over 2 laps at 400 frames a lap.

    Expected: the dense laps add no more than one visit per 10 extra samples. A per-sample store of Python objects
    adds at least one per extra sample, whether it keeps an object per sample (the old LapPoint delta manager) or a
    list item per sample (the old pngt recorder frame IDs). When an analytic starts consuming another packet type,
    add it to the frame here."""
    race = Race(manager, packets, track)
    await race.start()
    for _ in range(WARMUP_LAPS):
        await race.drive_lap(DENSE_FRAMES_PER_LAP)

    sparse = await growth_per_lap(race, state, SPARSE_FRAMES_PER_LAP)
    dense = await growth_per_lap(race, state, DENSE_FRAMES_PER_LAP)

    allure.attach(f"sparse: {sparse:.0f} visits a lap\ndense: {dense:.0f} visits a lap",
                  name="growth per lap", attachment_type=allure.attachment_type.TEXT)
    assert dense - sparse < (DENSE_FRAMES_PER_LAP - SPARSE_FRAMES_PER_LAP) / 10
