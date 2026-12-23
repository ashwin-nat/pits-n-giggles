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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass

from .base import HighFreqBase

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(slots=True, frozen=True)
class CarTrackPosition:
    """One car to draw along the lap."""
    index: int
    lap_distance: float
    team: str
    is_ref: bool

@dataclass(slots=True, frozen=True)
class CircuitPosData(HighFreqBase):
    """Cars to draw along the lap, in paint order: by lap distance, the ref car last."""
    cars: list[CarTrackPosition]

    @classmethod
    def from_json(cls, json_data: dict) -> "CircuitPosData":
        ref_index = json_data["ref-index"]
        cars = []
        for car in json_data["motion"]:
            is_ref = car["index"] == ref_index
            if car["lap-distance"] is None or (not is_ref and (car["is-pitting"] or car["dnf-status"])):
                continue
            cars.append(CarTrackPosition(
                index=car["index"],
                lap_distance=car["lap-distance"],
                team=car["team"],
                is_ref=is_ref
            ))
        cars.sort(key=lambda c: (c.is_ref, c.lap_distance))
        return cls(cars=cars)
