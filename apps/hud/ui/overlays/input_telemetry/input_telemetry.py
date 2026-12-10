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
from typing import List, Optional, final

from lib.config import OverlayId, PngSettings
from lib.logger import PngLogger

from ...hf_types import InputTelemetryData
from ..base.base_overlay import BaseOverlay
from ..base.overlay_settings import OverlaySetting, Slider

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _is_new_sample(prev: Optional[int], curr: Optional[int]) -> bool:
    """True when `curr` is a telemetry frame not yet drawn. A missing id always counts as new.

    Uses `!=`, not `>`, because a flashback sends frame ids backwards.
    """
    return curr is None or curr != prev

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

    def __init__(self, settings: PngSettings, logger: PngLogger) -> None:
        self._fps = 1000 // settings.Display.realtime_overlay_update_interval_ms
        self._last_frame_id: Optional[int] = None
        self._read_window_settings(settings)
        super().__init__(settings, logger)
        self.subscribe_hf(InputTelemetryData)

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        # No preview: every length change clears the trace
        return [
            Slider.for_config_field("input_overlay_buffer_duration_sec", "Trace length", "s",
                                        value=lambda: round(self.window_duration_sec))
        ]

    @final
    def on_settings_changed(self, settings: PngSettings):
        self._read_window_settings(settings)
        self.set_qml_property("maxHistoryLength", self.num_window_samples)

    def _read_window_settings(self, settings: PngSettings):
        self.window_duration_sec = settings.HUD.input_overlay_buffer_duration_sec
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

        # Paused game keeps re-sending the last packet; don't add flat samples
        if not _is_new_sample(self._last_frame_id, data.frame_id):
            return
        self._last_frame_id = data.frame_id

        self.invoke_qml_method("updateTelemetry", data.throttle, data.brake, data.steering, data.rev_pct)
