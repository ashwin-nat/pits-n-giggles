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

from pathlib import Path
from typing import Any, Dict, List, Optional, final

from apps.hud.ui.overlays.base.overlay_ctx import OverlayCtx
from lib.config import OverlayId, PngSettings
from lib.f1_types import F1Utils
from lib.track_segments_classifier import (ComplexCornerSegmentInfo,
                                    CornerSegmentInfo, TrackSegmentsDatabase)

from ....common import get_ref_row, get_team_color, is_tt_session
from ...hf_types import CircuitPosData, HudOverlayData
from ..base.base_overlay import BaseOverlay
from ..base.overlay_settings import OverlaySetting, Slider, Toggle

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class CircuitInfoOverlay(BaseOverlay):
    """
    Extremely minimal QML overlay template.

    - Loads QML
    - Shows window
    """

    # Remember to update the spec file with the new QML path
    QML_FILE = Path(__file__).parent / "circuit_info.qml"
    OVERLAY_ID = OverlayId.CIRCUIT_INFO
    ANIMATION_DRIVEN = True

    GREEN_SECTOR_COLOUR = "#28a745"
    YELLOW_SECTOR_COLOUR = "#ffc107"
    RED_SECTOR_COLOUR = "#dc3545"
    PURPLE_SECTOR_COLOUR = "#9b30ff"
    NA_SECTOR_COLOUR = "#888888"
    DEFAULT_SECTOR_STATUS = [F1Utils.SECTOR_STATUS_NA] * 3

    def __init__(self, ctx: OverlayCtx) -> None:
        settings = ctx.settings
        self.circuit_info_length = settings.HUD.circuit_info_length
        self.circuit_info_minimal = settings.HUD.circuit_info_minimal
        self.circuit_info_show_other_cars = settings.HUD.circuit_info_show_other_cars
        super().__init__(ctx)

        self.tracks_db = TrackSegmentsDatabase(Path(__file__).parents[5] / "assets/track-segments", cache=True)

        # For high frequency/high refresh rate overlays, subscribe to HF types here and render in render_frame.
        self.subscribe_hf(HudOverlayData)
        self.subscribe_hf(CircuitPosData)
        self._register_handlers()

    @final
    def post_setup(self):
        """Set initial QML properties when the window is ready."""
        self._set_bar_width_property(self.circuit_info_length)
        self.set_qml_property("minOverlayStyle", self.circuit_info_minimal)

    @final
    def set_locked_state(self, locked: bool):
        """Set locked state."""
        self.logger.debug('%s | [OVERRIDDEN HANDLER] Setting locked state to %s', self.OVERLAY_ID, locked)
        super().set_locked_state(locked)
        self.set_qml_property("lockedMode", locked)

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        """Minimal style, other cars and bar width. The minimal style has no bar, so the last two are disabled in it."""
        return [
            Toggle.for_config_field("circuit_info_minimal", "Minimal style",
                                    value=lambda: self.circuit_info_minimal),
            Toggle.for_config_field("circuit_info_show_other_cars", "Show other cars",
                                    value=lambda: self.circuit_info_show_other_cars,
                                    enabled=lambda: not self.circuit_info_minimal),
            Slider.for_config_field("circuit_info_length", "Bar width", " px",
                                    value=lambda: self.circuit_info_length, on_change=self.set_bar_width,
                                    enabled=lambda: not self.circuit_info_minimal),
        ]

    @final
    def on_settings_changed(self, settings: PngSettings):
        self.circuit_info_minimal = settings.HUD.circuit_info_minimal
        self.set_qml_property("minOverlayStyle", self.circuit_info_minimal)
        self.circuit_info_show_other_cars = settings.HUD.circuit_info_show_other_cars
        if not self.circuit_info_show_other_cars:
            self.set_qml_property("cars", [])
        self.set_bar_width(settings.HUD.circuit_info_length)

    def set_bar_width(self, length: int):
        """Set the full-style bar width in pixels."""
        self.circuit_info_length = length
        self._set_bar_width_property(length)

    def _register_handlers(self):
        @self.on_event("race_table_update")
        def _handle_race_table_update(data: dict):
            session_type = data["event-type"]
            if session_type == "None":
                return

            if is_tt_session(session_type):
                # No table entries in time trial. tt-data is empty until the player's data comes in
                tt_data = data["tt-data"]
                sectors = tt_data["current-lap-info"]["sector-status"] if tt_data else self.DEFAULT_SECTOR_STATUS
            else:
                ref_row = get_ref_row(data)
                if not ref_row:
                    return
                sectors = ref_row["lap-info"]["curr-lap"]["sector-status"]

            # Ignore the final sector which will never be "completed" in the current lap
            for i, sector in enumerate(sectors[:-1]):
                sector_num = i + 1
                sector_colour = {
                    F1Utils.SECTOR_STATUS_NA : self.NA_SECTOR_COLOUR,
                    F1Utils.SECTOR_STATUS_YELLOW : self.YELLOW_SECTOR_COLOUR,
                    F1Utils.SECTOR_STATUS_GREEN : self.GREEN_SECTOR_COLOUR,
                    F1Utils.SECTOR_STATUS_INVALID : self.RED_SECTOR_COLOUR,
                    F1Utils.SECTOR_STATUS_PURPLE : self.PURPLE_SECTOR_COLOUR,
                }.get(sector, self.NA_SECTOR_COLOUR)

                self.set_completed_sector_color(sector_num, sector_colour)

    def _set_bar_width_property(self, length: int):
        self.set_qml_property("barWidth", length)

    def set_completed_sector_color(self, sector: int, color: str) -> None:
        """Set the completed-sector fill colour for a single sector (1 or 2)."""
        if sector == 1:
            self.set_qml_property("completedSector1Color", color)
        elif sector == 2:
            self.set_qml_property("completedSector2Color", color)

    def set_completed_sector_colors(self, s1_color: str, s2_color: str) -> None:
        """Set the completed-sector fill colours for both sectors at once."""
        self.set_qml_property("completedSector1Color", s1_color)
        self.set_qml_property("completedSector2Color", s2_color)

    ## For high frequency data, register HF types in ctor and render periodically in render_frame.
    @final
    def render_frame(self):
        """
        This will be called by the base class periodically based on the refresh rate specified in the ctor.
        Get the latest HF data and render it in the window
        """
        data = self.get_latest_hf_data(HudOverlayData)
        if not data:
            return

        self.set_qml_property("circuitPosM", data.circuit_pos_m)
        self.set_qml_property("circuitLength", data.circuit_length or self.circuit_info_length)

        sectors = self.tracks_db.get_sectors(data.circuit_num)
        self.set_qml_property(
            "sectorsInfo",
            {"s1": sectors.s1, "s2": sectors.s2} if sectors else None,
        )

        self.set_qml_property("segmentInfo", self._get_segment_dict(data))

        if self.circuit_info_show_other_cars and not self.circuit_info_minimal:
            if cars := self.get_latest_hf_data(CircuitPosData):
                self.set_qml_property("cars", self._car_slots(cars))

    def _car_slots(self, data: CircuitPosData) -> List[Any]:
        """Flat list for QML, 4 values per car: car index, distance, team colour, is ref."""
        slots: List[Any] = []
        for car in data.cars:
            slots.extend((car.index, car.lap_distance, get_team_color(car.team), car.is_ref))
        return slots

    def _get_segment_dict(self, data: HudOverlayData) -> Optional[Dict[str, Any]]:
        """Get the segment info for the current circuit position.
           Dict will contain "type", "above" and "below" keys.
        """
        qml_segment = None
        if segment_info := self.tracks_db.get_segment_info(data.circuit_num, data.circuit_pos_m):
            match segment_info.TYPE:
                case "straight":
                    qml_segment = {
                        "type": "straight",
                        "above": segment_info.name,
                        "below": "",
                    }
                case "corner":
                    corner_segment: CornerSegmentInfo = segment_info
                    if segment_info.name:
                        below = f"T{corner_segment.corner_number}"
                    else:
                        below = f"Turn {corner_segment.corner_number}"
                    qml_segment = {
                        "type": "corner",
                        "above": corner_segment.name,
                        "below": below,
                    }
                case "complex_corner":
                    complex_segment: ComplexCornerSegmentInfo = segment_info
                    first, last = complex_segment.corner_numbers[0], complex_segment.corner_numbers[-1]
                    qml_segment = {
                        "type": "corner",
                        "above": complex_segment.name,
                        "below": f"Turns {first}-{last}",
                    }
        return qml_segment
