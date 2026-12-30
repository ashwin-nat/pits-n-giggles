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

import math
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, List, Optional, Tuple, final

from PySide6.QtCore import QPoint

from apps.hud.common import (DELTA_DEFAULT_COLOR, DELTA_DEFAULT_TEXT,
                             format_delta, get_ref_row, is_safety_car)
from apps.hud.ui.overlays.base.overlay_ctx import OverlayCtx
from lib.config import OverlayId, PngSettings, ReferenceMode

from ...hf_types import InputTelemetryData
from ..base.base_overlay import BaseOverlay
from ..base.overlay_settings import Choice, OverlaySetting, Slider
from .reference import (ReferenceLap, ahead_index, build_reference,
                        delta_ms, failure_tag, ghost_at, mode_tag)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_MODE_LABELS = {
    ReferenceMode.OFF: "Off",
    ReferenceMode.PB: "Personal best",
    ReferenceMode.SB: "Session best",
}

# Longer than the gap between packets at the game's lowest send rate (10 Hz)
_PAUSE_AFTER_SEC = 0.25

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _is_new_frame(prev: Optional[int], curr: Optional[int]) -> bool:
    """True when `curr` is not the telemetry frame last seen. A missing id always counts as new.

    Uses `!=`, not `>`, because a flashback sends frame ids backwards.
    """
    return curr is None or curr != prev

def _delta_display(ref_delta_ms: float, is_sc: bool, sc_delta_sec: Optional[float]) -> Tuple[str, str]:
    """(text, colour) for the delta strip: the delta to the reference (NaN = none), or under SC/VSC the game's SC
    delta, as the lap timer shows."""
    if is_sc:
        return format_delta(sc_delta_sec, True) if sc_delta_sec is not None else (DELTA_DEFAULT_TEXT, DELTA_DEFAULT_COLOR)
    if math.isnan(ref_delta_ms):
        return DELTA_DEFAULT_TEXT, DELTA_DEFAULT_COLOR
    return format_delta(ref_delta_ms / 1000, False)

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class InputTelemetryOverlay(BaseOverlay):
    """
    Track map overlay that displays an SVG representation of the current circuit.

    - Loads appropriate SVG based on circuit name
    - Displays the track map in the QML window
    - Updates when circuit changes
    """

    QML_FILE = Path(__file__).parent / "input_telemetry.qml"
    OVERLAY_ID = OverlayId.INPUT_TELEMETRY
    ANIMATION_DRIVEN = True

    def __init__(self, ctx: OverlayCtx) -> None:
        settings = ctx.settings
        self._fps = 1000 // settings.Display.realtime_overlay_update_interval_ms
        self._last_frame_id: Optional[int] = None
        self._last_new_frame_sec = 0.0
        self._ref_mode = ReferenceMode.OFF
        self._ref_seq = 0
        self._expanded = False  # window has room for the tag header, look-ahead strip and delta
        self._reference: Optional[ReferenceLap] = None
        self._is_sc = False
        self._sc_delta_sec: Optional[float] = None
        self._read_window_settings(settings)
        super().__init__(ctx)
        self.subscribe_hf(InputTelemetryData)
        self._register_reference_handlers()

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        # No preview: every length change clears the trace
        return [
            Slider.for_config_field("input_overlay_buffer_duration_sec", "Trace length", "s",
                                        value=lambda: round(self.window_duration_sec)),
            # OverlaysMgr reads it at the start of each session, so a pick leaves the current mode alone
            Choice("Default reference", tuple(ReferenceMode), value=lambda: self.default_reference,
                   field="input_overlay_default_reference", text=_MODE_LABELS.__getitem__),
        ]

    @final
    def on_settings_changed(self, settings: PngSettings):
        self._read_window_settings(settings)
        self.set_qml_property("maxHistoryLength", self.num_window_samples)

    def _read_window_settings(self, settings: PngSettings):
        self.window_duration_sec = settings.HUD.input_overlay_buffer_duration_sec
        self.default_reference = settings.HUD.input_overlay_default_reference
        self.num_window_samples: int = max(1, round(self.window_duration_sec * self._fps))

    @final
    def post_setup(self):
        self.set_qml_property("maxHistoryLength", self.num_window_samples)

    @final
    def render_frame(self):
        """Render a new frame."""
        data = self.get_latest_hf_data(InputTelemetryData)
        if not data:
            return

        # The trace is one sample per tick, so a slow feed's packets are repeated. Only a paused game stops it
        now = perf_counter()
        if _is_new_frame(self._last_frame_id, data.frame_id):
            self._last_frame_id = data.frame_id
            self._last_new_frame_sec = now
        elif now - self._last_new_frame_sec >= _PAUSE_AFTER_SEC:
            return

        ghost_t, ghost_b, ghost_s = ghost_at(self._reference, data.lap_distance, data.in_pit_lane)
        ahead_idx = ahead_index(self._reference, data.lap_distance, data.in_pit_lane)
        ref_delta = math.nan if self._is_sc else delta_ms(
            self._reference, data.lap_distance, data.in_pit_lane, data.curr_lap_ms, data.lap_distance_raw)
        self._show_delta(*_delta_display(ref_delta, self._is_sc, self._sc_delta_sec))
        self.invoke_qml_method("updateTelemetry", data.throttle, data.brake, data.steering, data.rev_pct,
                               ghost_t, ghost_b, ghost_s, ahead_idx)

    @final
    def set_locked_state(self, locked: bool):
        """Set locked state. Unlocked, the overlay shows its full size so it can be placed with a reference in mind."""
        super().set_locked_state(locked)
        self._update_expanded()

    @final
    def expand_shift(self, scale: float) -> QPoint:
        """While expanded, half the look-ahead strip and the whole tag header: the overlay's horizontal centre and
        the chart's vertical position stay in place."""
        if not self._expanded:
            return QPoint(0, 0)
        return QPoint(round(self.root.property("stripWidth") * scale / 2),
                      round(self.root.property("tagHeaderHeight") * scale))

    def _update_expanded(self):
        """Expand or shrink the window in place, to match the reference mode and locked state."""
        expanded = self._ref_mode != ReferenceMode.OFF or not self.locked
        if expanded == self._expanded:
            return
        saved_pos = self.root.position() + self.expand_shift(self.scale_factor)
        self._expanded = expanded
        self.root.setPosition(saved_pos - self.expand_shift(self.scale_factor))
        self.set_qml_property("expanded", expanded)

    def _register_reference_handlers(self):
        """Reference lap and session events from OverlaysMgr. Each carries the seq it belongs to."""

        @self.on_event("race_table_update")
        def _race_table_update(data: Dict[str, Any]):
            self._is_sc = is_safety_car(data["safety-car-status"])
            self._sc_delta_sec = None
            if self._is_sc and (ref_row := get_ref_row(data)):
                self._sc_delta_sec = ref_row["lap-info"]["curr-lap"]["delta-sc-sec"]

        @self.on_event("session_reset")
        def _session_reset(data: Dict[str, Any]):
            self._ref_mode = ReferenceMode.OFF
            self._ref_seq = data["seq"]
            self._reference = None
            self._last_frame_id = None
            self._is_sc = False
            self._sc_delta_sec = None
            self._show_delta(DELTA_DEFAULT_TEXT, DELTA_DEFAULT_COLOR)
            self.set_qml_property("referenceEnabled", False)
            self._update_expanded()
            self.set_qml_property("refTag", "")
            self.invoke_qml_method("resetAll")

        @self.on_event("set_reference_mode")
        def _set_reference_mode(data: Dict[str, Any]):
            self._ref_mode = ReferenceMode(data["mode"])
            self._ref_seq = data["seq"]
            self._reference = None
            self._show_delta(DELTA_DEFAULT_TEXT, DELTA_DEFAULT_COLOR)
            self.invoke_qml_method("clearGhost")
            self.set_qml_property("referenceEnabled", self._ref_mode != ReferenceMode.OFF)
            self._update_expanded()
            self._show_tag(mode_tag(self._ref_mode))

        @self.on_event("reference_lap")
        def _reference_lap(data: Dict[str, Any]):
            # OverlaysMgr drops stale results too, but its check and its unicast are not atomic
            if data["seq"] != self._ref_seq:
                self.logger.debug("%s | Dropping stale reference lap (seq %d, now %d)",
                                  self.OVERLAY_ID, data["seq"], self._ref_seq)
                return
            rsp = data["rsp"]
            if rsp.get("ok") is True:
                # Look-ahead samples at the overlay's sample period, so both sides of "now" share one spacing
                ref = build_reference(rsp["data"], 1000.0 / self._fps)
                self._reference = ref
                self.invoke_qml_method("setLookAhead", ref.ahead_throttle, ref.ahead_brake, ref.ahead_steering)
                self._show_tag(ref.tag)
            else:
                self.logger.info("%s | Reference lap unavailable: %s", self.OVERLAY_ID, rsp)
                self._show_tag(failure_tag(self._ref_mode, rsp))

    def _show_delta(self, text: str, color: str):
        self.set_qml_property("deltaText", text)
        self.set_qml_property("deltaColor", color)

    def _show_tag(self, tag: str):
        self.set_qml_property("refTag", tag)
        self.invoke_qml_method("flashTag")
