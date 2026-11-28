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

import copy
from enum import StrEnum
from typing import Dict, Optional

from pydantic import BaseModel, Field

from ..diff import ConfigDiffMixin

# ------------------------------------- CONSTANTS ----------------------------------------------------------------------

class OverlayId(StrEnum):
    LAP_TIMER        = "lap_timer"
    TIMING_TOWER     = "timing_tower"
    MFD              = "mfd"
    INPUT_TELEMETRY  = "input_telemetry"
    TRACK_RADAR      = "track_radar"
    HUD              = "hud_overlay"
    CIRCUIT_INFO     = "circuit_info"
    PU               = "pu"
    FUEL_INFO        = "fuel_info"
    TYRE_INFO        = "tyre_info"
    LAP_TIMES        = "lap_times_standalone"
    WEATHER          = "weather_standalone"
    PIT_REJOIN       = "pit_rejoin_standalone"
    TYRE_SETS        = "tyre_sets_standalone"
    PACE_COMP        = "pace_comp_standalone"
    TRAFFIC_MONITOR  = "traffic_monitor_standalone"
    LAST_CORNER_STATS = "last_corner_stats_standalone"
    RIVALS_STATUS    = "rivals_status_standalone"
    TYRES_STATUS     = "tyres_status_standalone"

    @property
    def display_name(self) -> str:
        """Human-readable label for this overlay, used in UI menus."""
        return {
            OverlayId.LAP_TIMER:       "Lap Timer",
            OverlayId.TIMING_TOWER:    "Timing Tower",
            OverlayId.MFD:             "MFD",
            OverlayId.INPUT_TELEMETRY: "Input Telemetry",
            OverlayId.TRACK_RADAR:     "Track Radar",
            OverlayId.HUD:             "HUD",
            OverlayId.CIRCUIT_INFO:    "Circuit Info",
            OverlayId.PU:              "Power Unit",
            OverlayId.FUEL_INFO:       "Fuel Info",
            OverlayId.TYRE_INFO:       "Tyre Info",
            OverlayId.LAP_TIMES:       "Lap Times",
            OverlayId.WEATHER:         "Weather",
            OverlayId.PIT_REJOIN:      "Pit Rejoin",
            OverlayId.TYRE_SETS:       "Tyre Sets",
            OverlayId.PACE_COMP:       "Pace Comparison",
            OverlayId.TRAFFIC_MONITOR: "Traffic Monitor",
            OverlayId.LAST_CORNER_STATS: "Last Corner Stats",
            OverlayId.RIVALS_STATUS:   "Rivals Status",
            OverlayId.TYRES_STATUS:    "Tyres Status",
        }[self]

# -------------------------------------- MODELS ------------------------------------------------------------------------

class OpacityOverride(ConfigDiffMixin, BaseModel):
    """
    One overlay's own opacity, used in place of the global overlays opacity while enabled.

    value is 0-100. Disabling keeps the value, so enabling again restores it.
    """
    enabled: bool = Field(default=False, description="Use this overlay's own opacity")
    value: int = Field(default=100, ge=0, le=100, description="Opacity percentage")


class OverlayPosition(ConfigDiffMixin, BaseModel):
    """
    Screen position, scale and opacity override for a single overlay.

    x and y are not bounded. scale_factor must be positive and finite; it has no upper bound.
    opacity_override.value is 0-100.
    """
    x: int = Field(description="X position in pixels")
    y: int = Field(description="Y position in pixels")
    # Set by resizing the overlay; the max depends on the user's screen, so only the lower side is bounded
    scale_factor: float = Field(default=1.0, gt=0, allow_inf_nan=False, description="UI scale factor (multiplier)")
    opacity_override: OpacityOverride = Field(default_factory=OpacityOverride,
                                              description="Opacity override for this overlay")


    def toJSON(self) -> Dict:
        """Used for Qt signal/slot transport."""
        return self.model_dump()

    @classmethod
    def fromJSON(cls, json_dict: Dict) -> "OverlayPosition":
        """Used for Qt signal/slot transport."""
        return cls.model_validate(json_dict)

# -------------------------------------- DEFAULTS ----------------------------------------------------------------------

DEFAULT_OVERLAY_LAYOUT: Dict[OverlayId, OverlayPosition] = {
    OverlayId.LAP_TIMER: OverlayPosition(
        x=600,
        y=60,
    ),
    OverlayId.TIMING_TOWER: OverlayPosition(
        x=10,
        y=55,
    ),
    OverlayId.MFD: OverlayPosition(
        x=10,
        y=355,
    ),
    OverlayId.INPUT_TELEMETRY: OverlayPosition(
        x=10,
        y=600,
    ),
    OverlayId.TRACK_RADAR: OverlayPosition(
        x=40,
        y=600,
    ),
    OverlayId.HUD: OverlayPosition(
        x=300,
        y=600,
    ),
    OverlayId.CIRCUIT_INFO: OverlayPosition(
        x=600,
        y=600,
    ),
    OverlayId.PU: OverlayPosition(
        x=600,
        y=120,
    ),
    # Standalone MFD pages — spread in two rows of 4 (each 400×220 at scale=1,
    # assuming 1920×1080; top row y=10, bottom row y=840).
    OverlayId.FUEL_INFO:       OverlayPosition(x=10,   y=10),
    OverlayId.TYRE_INFO:       OverlayPosition(x=420,  y=10),
    OverlayId.LAP_TIMES:       OverlayPosition(x=830,  y=10),
    OverlayId.WEATHER:         OverlayPosition(x=1240, y=10),
    OverlayId.PIT_REJOIN:      OverlayPosition(x=10,   y=840),
    OverlayId.TYRE_SETS:       OverlayPosition(x=420,  y=840),
    OverlayId.PACE_COMP:       OverlayPosition(x=830,  y=840),
    OverlayId.TRAFFIC_MONITOR: OverlayPosition(x=1240, y=840),
    OverlayId.LAST_CORNER_STATS: OverlayPosition(x=10,   y=1070),
    OverlayId.RIVALS_STATUS:   OverlayPosition(x=420,  y=1070),
    OverlayId.TYRES_STATUS:    OverlayPosition(x=10,   y=330),
}

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def merge_overlay_layout(
    user_layout: Optional[Dict[OverlayId, OverlayPosition]],
) -> Dict[OverlayId, OverlayPosition]:
    layout = copy.deepcopy(DEFAULT_OVERLAY_LAYOUT)

    if user_layout:
        for key, value in user_layout.items():
            layout[key] = value

    return layout
