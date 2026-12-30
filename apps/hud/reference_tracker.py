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

"""Decides when the HUD fetches the input overlay's reference lap, and which replies the overlay gets."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

from lib.config import ReferenceMode

from .common import next_reference_mode

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# What tells one lap from another, in both reference-laps-update and the reference-lap-request reply
_LAP_KEYS = ("driver-index", "lap-number", "lap-time-ms")

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ReferenceFetch:
    """One fetch of the reference lap. lap is the one the backend named, or None for a new mode or session."""
    mode: ReferenceMode
    seq: int
    lap: Optional[Dict[str, int]] = None

class ReferenceTracker:
    """The reference mode and the lap shown for it. Thread safe.

    Start a fetch for what next_mode() and reset() (unless the mode is off), follow_car() and check_laps() return, and
    give its reply to finish(). The seq changes with the mode or session, so a reply to an older fetch can be told apart.
    """

    def __init__(self) -> None:
        # Button presses, telemetry and replies each come in on their own thread
        self._lock = threading.Lock()
        self._mode = ReferenceMode.OFF
        self._seq = 0
        self._is_tt = False
        self._ref_index: Optional[int] = None  # the car PB is for, None until an update names it
        self._lap: Optional[Dict[str, int]] = None  # the last one received, or found incomplete
        self._is_lap_shown = False
        self._is_fetching = False

    def next_mode(self) -> ReferenceFetch:
        """The button was pressed: go to the next mode."""
        with self._lock:
            self._start_mode(next_reference_mode(self._mode, self._is_tt))
            return ReferenceFetch(self._mode, self._seq)

    def reset(self, is_tt: bool, mode: ReferenceMode) -> ReferenceFetch:
        """New session: start in mode. Time Trial has no PB mode, so PB starts in SB there."""
        with self._lock:
            self._is_tt = is_tt
            self._ref_index = None
            self._start_mode(ReferenceMode.SB if is_tt and mode == ReferenceMode.PB else mode)
            return ReferenceFetch(self._mode, self._seq)

    def follow_car(self, ref_index: Optional[int]) -> Optional[ReferenceFetch]:
        """The car that PB is for, from a reference-laps-update message. If it changed while PB is selected, starts the
        mode again, as the lap shown is another car's, and returns the fetch to start."""
        with self._lock:
            if ref_index is None or ref_index == self._ref_index:
                return None
            is_first = self._ref_index is None
            self._ref_index = ref_index
            if is_first or self._mode != ReferenceMode.PB:
                return None
            self._start_mode(self._mode)
            return ReferenceFetch(self._mode, self._seq)

    def check_laps(self, laps: Dict[str, Any]) -> Optional[ReferenceFetch]:
        """Compare a reference-laps-update message with the lap shown. Returns the fetch to start, if any."""
        with self._lock:
            if self._mode == ReferenceMode.OFF or self._is_fetching:
                return None
            lap = laps[self._mode.value]
            if lap is None or lap == self._lap:
                return None
            self._is_fetching = True
            return ReferenceFetch(self._mode, self._seq, lap)

    def finish(self, fetch: ReferenceFetch, rsp: Dict[str, Any]) -> bool:
        """Record the reply to a fetch. Returns whether the overlay should get it: not if it is stale, or if it is a
        failure while a lap is shown."""
        with self._lock:
            if fetch.seq != self._seq:
                return False
            self._is_fetching = False
            if rsp.get("ok") is True:
                # The reply's lap, not fetch.lap: a newer best lap may have been set since
                self._lap = {key: rsp["data"][key] for key in _LAP_KEYS}
                self._is_lap_shown = True
                return True
            if rsp.get("error_code") == "LAP_INCOMPLETE":
                # This lap can never be served, so don't ask again. Any other failure can clear up: the next update asks
                self._lap = fetch.lap
            return not self._is_lap_shown

    def _start_mode(self, mode: ReferenceMode) -> None:
        self._mode = mode
        self._seq += 1
        self._lap = None
        self._is_lap_shown = False
        self._is_fetching = mode != ReferenceMode.OFF
