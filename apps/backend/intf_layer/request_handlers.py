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
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Union

import numpy as np

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.intf import DriverInfoRsp
from apps.common.constants import ReferenceMode
from lib.pngt import CompletedLap, judge_lap_coverage, measure_lap_coverage

# -------------------------------------- TYPES -------------------------------------------------------------------------

class RequestError(Enum):
    MISSING_PARAM   = auto()
    INVALID_PARAM   = auto()
    NOT_FOUND       = auto()
    RECORDING_OFF   = auto()
    NO_BEST_LAP     = auto()
    LAP_NOT_RECORDED = auto()
    LAP_INCOMPLETE  = auto()

# Distance between samples of the reference lap sent to the HUD
REFERENCE_STEP_M = 2.0

# Reply key -> recorded sensor it is resampled from
_REFERENCE_CHANNELS = {"time-ms": "lap_time_ms", "throttle": "throttle", "brake": "brake", "steering": "steering"}

@dataclass
class RequestResult:
    data:   Optional[Dict[str, Any]]  # set on success
    error:  Optional[RequestError]    # set on failure
    detail: Optional[str]             # human-readable detail for error cases

    @property
    def ok(self) -> bool:
        return self.error is None

    @classmethod
    def success(cls, data: Dict[str, Any]) -> "RequestResult":
        return cls(data=data, error=None, detail=None)

    @classmethod
    def failure(cls, error: RequestError, detail: str) -> "RequestResult":
        return cls(data=None, error=error, detail=detail)

@dataclass(frozen=True)
class _BestLap:
    index:      int
    name:       str
    lap_number: int
    lap:        CompletedLap

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def handleDriverInfoRequest(session_state: SessionState, index_arg: Any) -> RequestResult:
    """Process a driver info request given a raw index argument.

    Args:
        session_state (SessionState): The session state.
        index_arg (Any): Raw index value (string from HTTP query param or dict value from IPC).

    Returns:
        RequestResult: Transport-agnostic result; inspect .ok to determine success.
    """

    if index_arg is None:
        return RequestResult.failure(RequestError.MISSING_PARAM, 'Provide "index" parameter')

    if not isinstance(index_arg, int) and not str(index_arg).isdigit():
        return RequestResult.failure(RequestError.INVALID_PARAM, '"index" parameter must be numeric')

    index_int = int(index_arg)
    if not session_state.isIndexValid(index_int):
        return RequestResult.failure(RequestError.NOT_FOUND, f'No driver at index {index_int}')

    return RequestResult.success(DriverInfoRsp(session_state, index_int).toJSON())


def _findBestLap(session_state: SessionState, mode: ReferenceMode) -> Union[_BestLap, RequestResult]:
    """The recorded best lap of the car mode names, or the failure that says why there is none."""

    if not session_state.m_lap_analyzer_settings.enable:
        return RequestResult.failure(RequestError.RECORDING_OFF, "Lap analyzer is off")

    session_type = session_state.m_session_info.m_session_type
    # Time trial can send 199 as the best lap number all session, which also leaves m_fastest_index unset
    is_tt_sb = mode == ReferenceMode.SB and session_type is not None and session_type.isTimeTrialTypeSession()
    index = session_state.ref_index if mode == ReferenceMode.PB or is_tt_sb else session_state.m_fastest_index
    if index is None or not session_state.isIndexValid(index):
        return RequestResult.failure(RequestError.NO_BEST_LAP, "No best lap yet")

    driver = session_state.m_driver_data[index]
    lap_number = driver.computeFastestValidLapNumber() if is_tt_sb else driver.getBestLapNumber()
    if not lap_number:
        return RequestResult.failure(RequestError.NO_BEST_LAP, "No best lap yet")

    lap = next((lap for lap in driver.exportTelemetry().completed_laps if lap.metadata.lap_number == lap_number),
               None)
    if lap is None:
        return RequestResult.failure(RequestError.LAP_NOT_RECORDED, f"Lap {lap_number} was not recorded")
    return _BestLap(index=index, name=driver.m_driver_info.name, lap_number=lap_number, lap=lap)


def _resampleLap(lap: CompletedLap, track_len: float) -> Dict[str, List[float]]:
    """The lap's time, throttle, brake and steering on a REFERENCE_STEP_M distance grid over [0, track_len)."""

    distance = np.asarray(lap.telemetry["lap_distance"], dtype=np.float64)
    # Only samples on the lap; np.interp needs a non-decreasing x, which a flashback breaks
    keep = np.flatnonzero(np.isfinite(distance) & (distance >= 0) & (distance <= track_len))
    x = np.maximum.accumulate(distance[keep])
    grid = np.arange(0.0, track_len, REFERENCE_STEP_M)

    return {
        key: np.round(np.interp(grid, x, np.asarray(lap.telemetry[sensor], dtype=np.float64)[keep]), 1).tolist()
        for key, sensor in _REFERENCE_CHANNELS.items()
    }


def handleReferenceLapRequest(session_state: SessionState, mode_arg: Any) -> RequestResult:
    """Resolve the personal-best or session-best lap and resample it onto a fixed distance grid.

    Args:
        session_state (SessionState): The session state.
        mode_arg (Any): "pb" or "sb".

    Returns:
        RequestResult: On success, data holds the lap's metadata and the resampled channels.
    """

    if mode_arg not in (ReferenceMode.PB, ReferenceMode.SB):
        return RequestResult.failure(RequestError.INVALID_PARAM, '"mode" parameter must be "pb" or "sb"')
    mode = ReferenceMode(mode_arg)

    best = _findBestLap(session_state, mode)
    if isinstance(best, RequestResult):
        return best

    track_len = float(session_state.m_session_info.m_track_len or 0)
    coverage = measure_lap_coverage(best.lap.telemetry["lap_distance"])
    verdict = judge_lap_coverage(best.lap.metadata.lap_time_ms, coverage, track_len,
                                 standing_start=best.lap.metadata.standing_start)
    if not verdict.complete:
        return RequestResult.failure(RequestError.LAP_INCOMPLETE, verdict.reason or "Lap is incomplete")

    return RequestResult.success({
        "mode": mode.value,
        "driver-index": best.index,
        "driver-name": best.name,
        "is-ref-driver": best.index == session_state.ref_index,
        "lap-number": best.lap_number,
        "lap-time-ms": best.lap.metadata.lap_time_ms,
        "track-length-m": track_len,
        "step-m": REFERENCE_STEP_M,
        **_resampleLap(best.lap, track_len),
    })
