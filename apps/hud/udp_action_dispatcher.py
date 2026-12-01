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
from typing import Any, Callable, Dict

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
        """Bind each configured code to its action. A keybind change needs a new object.

        Args:
            logger (PngLogger): Logger object
            settings (HudSettings): HUD settings holding the UDP action codes
            overlays_mgr (OverlaysMgr): Overlays manager that the actions run on
        """
        self._logger = logger
        self._stats = EventCounter()

        toggle = overlays_mgr.toggle_overlays_visibility
        # Keyed by config field name
        actions_by_field: Dict[str, Callable[[], None]] = {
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

        # ASSUMPTION: The UDP action codes are unique across all fields.
        # Config currently enforces this
        self._actions: Dict[int, Callable[[], None]] = {
            code: action
            for field, action in actions_by_field.items()
            if (code := getattr(settings, field)) is not None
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
        action()

    def get_stats(self) -> Dict[str, Any]:
        """Press counts by UDP action code, unbound codes included."""
        return self._stats.get_stats()
