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
from typing import Any, Dict, Optional

# -------------------------------------- GLOBALS -----------------------------------------------------------------------

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

@dataclass(slots=True)
class PitInfo:
    """
    Pit-state information for a driver.

    Attributes:
        m_num_stops (Optional[int]): Number of pit stops completed so far.
        m_pit_lane_timer_active (Optional[bool]): Whether pit-lane elapsed timer is active.
        m_pit_lane_timer_ms (Optional[int]): Elapsed time in pit lane in milliseconds.
    """
    m_num_stops: Optional[int] = None
    m_pit_lane_timer_active: Optional[bool] = None
    m_pit_lane_timer_ms: Optional[int] = None

    def toJSON(self) -> Dict[str, Any]:
        """Get the JSON representation of the PitInfo object."""
        return {
            "pit-lane-timer-active": self.m_pit_lane_timer_active,
            "pit-lane-timer-ms": self.m_pit_lane_timer_ms,
        }
