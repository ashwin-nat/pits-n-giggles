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

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.intf import StreamOverlayData
from apps.hud.ui.hf_types import DriverMotionInfo, LiveSessionMotionInfo
from lib.f1_types import TrackID

from .harness import LAP_TRACK_LENGTHS, RACE, InjectingTelemetryManager
from .packet_helpers import ALL_FORMATS, Packets, ai, car, player, world_position

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

SESSION_UID = 100

pytestmark = [allure.feature("Overlay payload"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def radar_data(state: SessionState) -> LiveSessionMotionInfo:
    """The overlay message built from state, as the track radar gets it."""
    return LiveSessionMotionInfo.from_json(StreamOverlayData(state).toJSON())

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
        assert row.keys() == {"index", "x", "z", "yaw"}
