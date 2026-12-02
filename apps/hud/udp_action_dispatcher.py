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

from functools import partial
from typing import Any, Callable, Dict, Optional

from lib.config import HudSettings, OverlayId
from lib.event_counter import EventCounter
from lib.logger import PngLogger

from .ui.infra import OverlaysMgr

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

class UdpActionDispatcher:
    """Runs the overlay action bound to a UDP action code."""

    def __init__(self,
                 logger: PngLogger,
                 settings: HudSettings,
                 overlays_mgr: OverlaysMgr) -> None:
        """Bind each configured code to its action. update_codes() rebinds them later.

        Args:
            logger (PngLogger): Logger object
            settings (HudSettings): HUD settings holding the UDP action codes
            overlays_mgr (OverlaysMgr): Overlays manager that the actions run on
        """
        self._logger = logger
        self._stats = EventCounter()

        toggle = overlays_mgr.toggle_overlays_visibility
        # Keyed by config field name
        self._action_by_field: Dict[str, Callable[[], None]] = {
            "toggle_overlays_udp_action_code": partial(toggle, None),
            "cycle_mfd_udp_action_code": overlays_mgr.next_page,
            "prev_mfd_page_udp_action_code": overlays_mgr.prev_page,
            "mfd_interaction_udp_action_code": overlays_mgr.mfd_interact,
            "lap_timer_toggle_udp_action_code": partial(toggle, OverlayId.LAP_TIMER),
            "timing_tower_toggle_udp_action_code": partial(toggle, OverlayId.TIMING_TOWER),
            "mfd_toggle_udp_action_code": partial(toggle, OverlayId.MFD),
            "track_radar_overlay_toggle_udp_action_code": partial(toggle, OverlayId.TRACK_RADAR),
            "input_overlay_toggle_udp_action_code": partial(toggle, OverlayId.INPUT_TELEMETRY),
            "hud_overlay_toggle_udp_action_code": partial(toggle, OverlayId.HUD),
            "circuit_info_toggle_udp_action_code": partial(toggle, OverlayId.CIRCUIT_INFO),
            "pu_toggle_udp_action_code": partial(toggle, OverlayId.PU),
        }

        self._code_by_field: Dict[str, Optional[int]] = {
            field: getattr(settings, field) for field in self._action_by_field
        }
        self._actions: Dict[int, Callable[[], None]] = {}
        self._rebuild()

    def update_codes(self, changes: Dict[str, Optional[int]]) -> None:
        """Rebind UDP action codes. All changes apply together, or none if a field is unknown.

        Call from the mgmt thread only; dispatch() runs on the dealer thread.

        Args:
            changes (Dict[str, Optional[int]]): Config field name -> code, or None to unbind

        Raises:
            KeyError: If a field is not a HUD UDP action field
        """
        if unknown := changes.keys() - self._action_by_field.keys():
            raise KeyError(", ".join(sorted(unknown)))
        self._code_by_field.update(changes)
        self._rebuild()
        self._logger.debug("UDP action codes now %s", {code: field for field, code in self._code_by_field.items()
                                                       if code is not None})

    def _rebuild(self) -> None:
        """Rebuild the code -> action table from the per-field codes."""
        # ASSUMPTION: The UDP action codes are unique across all fields.
        # Config currently enforces this
        # Built aside and assigned in one statement: dispatch() reads it from another thread
        self._actions = {
            code: self._action_by_field[field]
            for field, code in self._code_by_field.items()
            if code is not None
        }

    def dispatch(self, code: int) -> None:
        """Run the action bound to code.

        Call from one thread only. An unbound code is ignored.

        Args:
            code (int): The pressed UDP action code
        """
        self._stats.track_event("__UDP_ACTION__", str(code))

        action = self._actions.get(code)
        if action is None:
            self._logger.debug("Ignoring unbound UDP action code %s", code)
            return
        self._logger.debug("Running action for UDP action code %s", code)
        action()

    def get_stats(self) -> Dict[str, Any]:
        """Press counts by UDP action code, unbound codes included."""
        return self._stats.get_stats()
