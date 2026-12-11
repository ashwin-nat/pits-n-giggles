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

"""Input overlay reference lap: the lap built from a reference-lap-request reply, its tags and the ghost lookup.
Qt-free."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from apps.common.constants import ReferenceMode
from lib.f1_types import F1Utils

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_NO_GHOST = (math.nan, math.nan, math.nan)

# Backend error_code -> tag suffix. Anything else (including a dealer timeout) reads "no reply"
_ERROR_TAGS = {
    "RECORDING_OFF": "recording off",
    "NO_BEST_LAP": "no lap yet",
    "LAP_NOT_RECORDED": "lap not recorded",
    "LAP_INCOMPLETE": "incomplete lap",
}

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ReferenceLap:
    """A reference lap on a uniform distance grid: sample i is at i * step_m metres."""
    step_m: float
    time_ms: List[float]
    throttle: List[float]
    brake: List[float]
    steering: List[float]
    tag: str

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def mode_tag(mode: ReferenceMode) -> str:
    """Tag shown as soon as a mode is selected: `Reference off`, `PB: loading…` or `SB: loading…`."""
    if mode == ReferenceMode.OFF:
        return "Reference off"
    return f"{mode.name}: loading…"

def failure_tag(mode: ReferenceMode, rsp: Dict[str, Any]) -> str:
    """Tag for a failed reference-lap-request reply, e.g. `PB: no lap yet`."""
    return f"{mode.name}: {_ERROR_TAGS.get(rsp.get('error_code'), 'no reply')}"

def build_reference(data: Dict[str, Any]) -> ReferenceLap:
    """Build the reference from a successful reply's `data`. The tag reads `PB | 01:29.123 L5`,
    `SB | VER | 01:28.901 L5` or `SB | (you) | 01:28.901 L5`."""
    lap = f'{F1Utils.millisecondsToMinutesSecondsMilliseconds(int(data["lap-time-ms"]))} L{data["lap-number"]}'
    mode = ReferenceMode(data["mode"])
    if mode == ReferenceMode.PB:
        tag = f"PB | {lap}"
    elif data["is-ref-driver"]:
        tag = f"SB | (you) | {lap}"
    else:
        tag = f"SB | {str(data['driver-name'])[:3].upper()} | {lap}"
    return ReferenceLap(
        step_m=float(data["step-m"]),
        time_ms=data["time-ms"],
        throttle=data["throttle"],
        brake=data["brake"],
        steering=data["steering"],
        tag=tag,
    )

def ghost_at(ref: Optional[ReferenceLap], d: Optional[float], in_pit_lane: bool) -> Tuple[float, float, float]:
    """The reference's (throttle, brake, steering) at lap distance `d`, linearly interpolated on its grid.

    NaN for all three when there is no reference, no distance, or the car is in the pit lane.
    """
    if ref is None or d is None or in_pit_lane or len(ref.throttle) < 2:
        return _NO_GHOST
    pos = d / ref.step_m
    i = min(max(int(pos), 0), len(ref.throttle) - 2)
    frac = min(max(pos - i, 0.0), 1.0)
    return (
        ref.throttle[i] + (ref.throttle[i + 1] - ref.throttle[i]) * frac,
        ref.brake[i] + (ref.brake[i + 1] - ref.brake[i]) * frac,
        ref.steering[i] + (ref.steering[i + 1] - ref.steering[i]) * frac,
    )
