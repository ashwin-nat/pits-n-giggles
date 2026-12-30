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

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Any, Dict, Optional

from apps.backend.state_mgmt_layer.session_state import SessionState
from lib.config import ReferenceMode

from ..base import BaseAPI

# ------------------------- API - CLASSES ------------------------------------------------------------------------------

class ReferenceLapsData(BaseAPI):
    """Which lap a reference-lap-request would use for each reference mode, without the lap's telemetry. Use toJSON()
    method to get the JSON rsp
    """
    def __init__(self, session_state: SessionState) -> None:
        """Look up the current laps

        Args:
            session_state (SessionState): Handle to the session state data structure
        """

        self.m_ref_index = session_state.ref_index
        self.m_laps = {
            mode.value: self._getLap(session_state, mode) for mode in (ReferenceMode.PB, ReferenceMode.SB)
        }

    def toJSON(self) -> Dict[str, Any]:
        """Get the lap per mode, and the index of the car that PB is for. A mode with no recorded best lap is None

        Returns:
            Dict[str, Any]: JSON response.
        """

        return {
            "ref-driver-index": self.m_ref_index,
            **self.m_laps
        }

    def _getLap(self, session_state: SessionState, mode: ReferenceMode) -> Optional[Dict[str, int]]:
        """The lap for one mode, or None if there is no recorded one."""
        if not session_state.m_lap_analyzer_settings.enable:
            return None
        lap = session_state.findReferenceLap(mode)
        if lap is None or not session_state.m_driver_data[lap.driver_index].m_tel_rec.has_completed_lap(lap.lap_number):
            return None
        return {
            "driver-index": lap.driver_index,
            "lap-number": lap.lap_number,
            "lap-time-ms": lap.lap_time_ms,
        }
