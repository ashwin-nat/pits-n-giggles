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

from .base import HighFreqBase

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(slots=True, frozen=True)
class DriverMotionInfo:
    """One car's world position (metres) and heading (radians)."""
    index: int
    is_ref: bool
    x: float
    z: float
    yaw: float

    @classmethod
    def from_json(cls, json_data: dict, ref_index: int):
        return cls(
            index=json_data["index"],
            is_ref=(json_data["index"] == ref_index),
            x=json_data["x"],
            z=json_data["z"],
            yaw=json_data["yaw"],
        )

@dataclass(slots=True, frozen=True)
class LiveSessionMotionInfo(HighFreqBase):
    motion_data: list[DriverMotionInfo]
    formula_type: str = "F1 Modern"

    @classmethod
    def from_json(cls, json_data: dict) -> "LiveSessionMotionInfo":
        ref_index = json_data["ref-index"]
        formula_type = json_data["formula-type"]

        motion_data = [
            DriverMotionInfo.from_json(driver_json, ref_index)
            for driver_json in json_data["motion"]
        ]

        return cls(motion_data=motion_data, formula_type=formula_type)
