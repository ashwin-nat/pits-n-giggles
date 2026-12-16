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

"""Input overlay reference lap: the lap built from a reference-lap-request reply, its tags, the ghost lookup, the
look-ahead index and the live delta. Qt-free."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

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
    """A reference lap on a uniform distance grid (sample i is at i * step_m metres), plus its inputs on a uniform
    time grid for the look-ahead strip (sample k is at k * period_ms into the lap)."""
    step_m: float
    track_len_m: float
    lap_time_ms: float
    time_ms: List[float]
    throttle: List[float]
    brake: List[float]
    steering: List[float]
    tag: str
    period_ms: float
    ahead_throttle: List[float]
    ahead_brake: List[float]
    ahead_steering: List[float]

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def mode_tag(mode: ReferenceMode) -> str:
    """Tag shown as soon as a mode is selected: `Reference off`, `PB: loading…` or `SB: loading…`."""
    if mode == ReferenceMode.OFF:
        return "Reference off"
    return f"{mode.name}: loading…"

def failure_tag(mode: ReferenceMode, rsp: Dict[str, Any]) -> str:
    """Tag for a failed reference-lap-request reply, e.g. `PB: no lap yet`."""
    return f"{mode.name}: {_ERROR_TAGS.get(rsp.get('error_code'), 'no reply')}"

def build_reference(data: Dict[str, Any], period_ms: float) -> ReferenceLap:
    """Build the reference from a successful reply's `data`, with look-ahead samples `period_ms` apart.
    The tag reads `PB | 01:29.123 L5`, `SB | VER | 01:28.901 L5` or `SB | (you) | 01:28.901 L5`."""
    lap = f'{F1Utils.millisecondsToMinutesSecondsMilliseconds(int(data["lap-time-ms"]))} L{data["lap-number"]}'
    mode = ReferenceMode(data["mode"])
    if mode == ReferenceMode.PB:
        tag = f"PB | {lap}"
    elif data["is-ref-driver"]:
        tag = f"SB | (you) | {lap}"
    else:
        tag = f"SB | {str(data['driver-name'])[:3].upper()} | {lap}"
    ahead_t, ahead_b, ahead_s = _resample_by_time(
        data["time-ms"], (data["throttle"], data["brake"], data["steering"]), float(data["lap-time-ms"]), period_ms)
    return ReferenceLap(
        step_m=float(data["step-m"]),
        track_len_m=float(data["track-length-m"]),
        lap_time_ms=float(data["lap-time-ms"]),
        time_ms=data["time-ms"],
        throttle=data["throttle"],
        brake=data["brake"],
        steering=data["steering"],
        tag=tag,
        period_ms=period_ms,
        ahead_throttle=ahead_t,
        ahead_brake=ahead_b,
        ahead_steering=ahead_s,
    )

def ghost_at(ref: Optional[ReferenceLap], d: Optional[float], in_pit_lane: bool) -> Tuple[float, float, float]:
    """The reference's (throttle, brake, steering) at lap distance `d`, linearly interpolated on its grid.

    NaN for all three when there is no reference, no distance, or the car is in the pit lane.
    """
    if not _has_lookup(ref, d, in_pit_lane):
        return _NO_GHOST
    i, frac = _grid_pos(ref, d)
    return _lerp(ref.throttle, i, frac), _lerp(ref.brake, i, frac), _lerp(ref.steering, i, frac)

def ahead_index(ref: Optional[ReferenceLap], d: Optional[float], in_pit_lane: bool) -> float:
    """Fractional index into the look-ahead arrays for the car at lap distance `d`: the reference's lap time there,
    in look-ahead samples, wrapped to the array length. NaN in the same cases as `ghost_at`."""
    if not _has_lookup(ref, d, in_pit_lane) or not ref.ahead_throttle:
        return math.nan
    i, frac = _grid_pos(ref, d)
    return (_lerp(ref.time_ms, i, frac) / ref.period_ms) % len(ref.ahead_throttle)

def delta_ms(ref: Optional[ReferenceLap], d: Optional[float], in_pit_lane: bool,
             lap_ms: Optional[int], lap_distance_raw: Optional[float]) -> float:
    """Live lap time `lap_ms` minus the reference's lap time at lap distance `d`; positive means slower.

    NaN in the same cases as `ghost_at`, and while the raw lap distance is negative (out-lap, grid): the lap timer
    runs there but `d` has wrapped to the end of the lap.
    """
    if (not _has_lookup(ref, d, in_pit_lane) or lap_ms is None or lap_distance_raw is None
            or lap_distance_raw < 0):
        return math.nan
    # Raw distance: `d` wraps to ~0 just past the line while the lap timer still holds the full lap
    return lap_ms - _ref_time_at(ref, lap_distance_raw)

def _ref_time_at(ref: ReferenceLap, d: float) -> float:
    """The reference's lap time at `d`. Past the last grid point it runs on to the lap time at the track length, so
    the delta does not jump at the line."""
    last_d = (len(ref.time_ms) - 1) * ref.step_m
    if last_d < d and last_d < ref.track_len_m:
        frac = min((d - last_d) / (ref.track_len_m - last_d), 1.0)
        return ref.time_ms[-1] + (ref.lap_time_ms - ref.time_ms[-1]) * frac
    i, frac = _grid_pos(ref, d)
    return _lerp(ref.time_ms, i, frac)

def _has_lookup(ref: Optional[ReferenceLap], d: Optional[float], in_pit_lane: bool) -> bool:
    return ref is not None and d is not None and not in_pit_lane and len(ref.throttle) >= 2

def _grid_pos(ref: ReferenceLap, d: float) -> Tuple[int, float]:
    """(i, frac) on the distance grid for lap distance `d`, clamped to the ends of the lap."""
    pos = d / ref.step_m
    i = min(max(int(pos), 0), len(ref.throttle) - 2)
    return i, min(max(pos - i, 0.0), 1.0)

def _lerp(ch: List[float], i: int, frac: float) -> float:
    return ch[i] + (ch[i + 1] - ch[i]) * frac

def _resample_by_time(time_ms: List[float], channels: Sequence[List[float]], lap_time_ms: float,
                      period_ms: float) -> List[List[float]]:
    """Each channel at t = k * period_ms for k in [0, ceil(lap_time_ms / period_ms)), by one forward walk over the
    increasing (not evenly spaced) `time_ms`. The lap's end blends into its start, so the strip wraps at the line."""
    times = list(time_ms)
    chans = [list(ch) for ch in channels]
    if lap_time_ms > times[-1]:
        times.append(lap_time_ms)
        for ch in chans:
            ch.append(ch[0])
    out: List[List[float]] = [[] for _ in chans]
    if len(times) < 2:
        return out
    last = len(times) - 2
    j = 0
    for k in range(max(1, math.ceil(lap_time_ms / period_ms))):
        t = k * period_ms
        while j < last and times[j + 1] <= t:
            j += 1
        span = times[j + 1] - times[j]
        frac = min(max((t - times[j]) / span, 0.0), 1.0) if span > 0 else 0.0
        for o, ch in zip(out, chans):
            o.append(_lerp(ch, j, frac))
    return out
