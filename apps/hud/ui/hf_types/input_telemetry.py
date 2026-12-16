# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass
from typing import Optional

from .base import HighFreqBase

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(slots=True, frozen=True)
class InputTelemetryData(HighFreqBase):
    throttle: float
    brake: float
    steering: float
    rev_pct: float
    frame_id: Optional[int]
    lap_distance: Optional[float]
    lap_distance_raw: Optional[float]
    curr_lap_ms: Optional[int]
    in_pit_lane: bool

    @classmethod
    def from_json(cls, json_data: dict) -> "InputTelemetryData":
        car_telemetry = json_data["car-telemetry"]
        hud_data = json_data["hud"]
        return cls (
            throttle=car_telemetry["throttle"],
            brake=car_telemetry["brake"],
            steering=car_telemetry["steering"],
            rev_pct=car_telemetry["rev-lights-percent"],
            frame_id=car_telemetry["frame-id"],
            lap_distance=hud_data["circuit-position"],
            lap_distance_raw=hud_data["lap-distance-raw"],
            curr_lap_ms=hud_data["curr-lap-ms"],
            in_pit_lane=hud_data["in-pit-lane"],
        )
