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
from typing import Any, Dict, FrozenSet, List, Optional, final

from apps.hud.common import get_ref_row
from apps.hud.ui.overlays.base.overlay_settings import (Choice,
                                                        OverlaySetting,
                                                        Slider)
from apps.hud.ui.overlays.mfd.pages.base_page import MfdPageBase
from lib.config import MfdPageId, MfdTyreWearRateType, OverlayId, PngSettings
from lib.logger import PngLogger
from lib.table_differ import TableDiffer

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class TyreInfoPage(MfdPageBase):

    OVERLAY_ID = OverlayId.TYRE_INFO
    KEY = MfdPageId.TYRE_INFO
    PAGE_QML_FILE: Path = Path(__file__).parent / "tyre_wear_page.qml"
    STANDALONE_TITLE_FIELD = "tyre_info_show_title"
    CONFIG_FIELDS = frozenset({"mfd_tyre_wear_threshold", "mfd_tyre_wear_rate_type"})

    NUM_DECIMAL_PLACES = 2
    NUM_WEAR_ROWS = 3
    NO_LAP = -1              # lap_num on rows that are not a prediction
    NO_WEAR = float('-inf')  # sentinel for "no data"; QML checks isFinite()

    KEY_LABELS = {
        'front-left':  'FL',
        'front-right': 'FR',
        'rear-left':   'RL',
        'rear-right':  'RR',
    }

    @classmethod
    def from_settings(cls, settings: PngSettings, logger: PngLogger) -> "TyreInfoPage":
        return cls(
            logger,
            tyre_wear_threshold=settings.HUD.mfd_tyre_wear_threshold,
            tyre_wear_rate_type=settings.HUD.mfd_tyre_wear_rate_type,
        )

    def __init__(self, logger: PngLogger,
                 tyre_wear_threshold: int,
                 tyre_wear_rate_type: MfdTyreWearRateType = MfdTyreWearRateType.MAX):
        self.tyre_wear_threshold = tyre_wear_threshold
        self.tyre_wear_rate_type = tyre_wear_rate_type
        super().__init__(logger)

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        return [
            Slider.for_config_field("mfd_tyre_wear_threshold", "Wear threshold", "%",
                                    value=lambda: self.tyre_wear_threshold, on_change=self._preview_threshold),
            Choice("Wear rate", tuple(MfdTyreWearRateType), value=lambda: self.tyre_wear_rate_type,
                   field="mfd_tyre_wear_rate_type"),
        ]

    @final
    def on_settings_changed(self, settings: PngSettings, changed: FrozenSet[str]):
        self.tyre_wear_threshold = settings.HUD.mfd_tyre_wear_threshold
        self.tyre_wear_rate_type = settings.HUD.mfd_tyre_wear_rate_type
        self._rerender()

    def _preview_threshold(self, value: int):
        self.tyre_wear_threshold = value
        self._rerender()

    def _rerender(self):
        """Redraw from the last race table, so a setting change shows before the next one arrives."""
        if self._last_race_table:
            self.dispatch_event("race_table_update", self._last_race_table)

    @final
    def on_page_activated(self):
        # Fresh page item, so its table model is empty; the next update has to
        # rebuild it rather than patch rows that aren't there.
        self._differ.invalidate()

    @final
    def setup_page(self):
        self._differ = TableDiffer(self._stats)
        self._last_race_table: Optional[Dict[str, Any]] = None

        @self.on_event("race_table_update")
        def _handle_race_table_update(data: Dict[str, Any]) -> None:
            """Update tyre wear information display."""
            self._last_race_table = data
            ref_row = get_ref_row(data)
            if not ref_row:
                return

            tyre_info = ref_row["tyre-info"]
            curr_wear = tyre_info["current-wear"]
            tyre_age = tyre_info["tyre-age"]
            visual_tyre_comp = tyre_info["visual-tyre-compound"]
            actual_tyre_comp = tyre_info["actual-tyre-compound"]

            telemetry_settings = ref_row["driver-info"]["telemetry-setting"]

            # Update compound display
            self.set_qml_property("currentCompound", actual_tyre_comp)
            self.set_qml_property("currentCompoundVisual", visual_tyre_comp)

            # Update stats
            self.set_qml_property("tyreAge", tyre_age)

            # Calculate and display wear rate
            tyre_wear_rates: Dict[str, Any] = tyre_info.get('wear-prediction', {}).get('rate', {})
            if tyre_wear_rates:

                if self.tyre_wear_rate_type == MfdTyreWearRateType.AVERAGE:
                    rate = sum(tyre_wear_rates.values()) / len(tyre_wear_rates)
                    self.set_qml_property("wearRate", rate)
                    self.set_qml_property("wearRateTyre", "Avg")
                else:
                    max_key = max(tyre_wear_rates, key=tyre_wear_rates.__getitem__)
                    self.set_qml_property("wearRate", tyre_wear_rates[max_key])
                    self.set_qml_property("wearRateTyre", self.KEY_LABELS.get(max_key, ""))
            else:
                self.set_qml_property("wearRate", 0.0)
                self.set_qml_property("wearRateTyre", "")

            if telemetry_settings != "Public":
                self.set_qml_property("telemetryDisabled", True)
                return

            self.set_qml_property("telemetryDisabled", False)

            # Update wear table
            curr_lap_num = ref_row["lap-info"]["current-lap"]
            wear_prediction = tyre_info["wear-prediction"]
            predictions = None
            pit_lap = None

            if self._is_wear_prediction_supported(data):
                pit_lap = wear_prediction["selected-pit-stop-lap"]
                predictions = wear_prediction["predictions"]

            self._update_wear_table(curr_wear, curr_lap_num, predictions, pit_lap)

        @self.on_event("stream_overlay_update")
        def _handle_stream_overlay_update(data: Dict[str, Any]) -> None:
            """Update tyre wear information display."""
            tyre_sets_info = data["tyre-sets"]
            if not tyre_sets_info:
                return

            fresh_avlb_tyre_sets = [
                tyre_set
                for tyre_set in tyre_sets_info["tyre-set-data"]
                if tyre_set["available"] and not tyre_set["fitted"] and tyre_set['wear'] == 0
            ]
            groupings_by_comp = self._get_tyres_grouping_by_vis_comp(fresh_avlb_tyre_sets)
            self._update_available_tyres_display(groupings_by_comp)

    def _get_tyres_grouping_by_vis_comp(self, tyre_sets: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """Group tyre sets by visual tyre compound.

        Args:
            tyre_sets (List[Dict[str, Any]]): List of tyre sets.

        Returns:
            Dict[str, Dict[str, Any]]: Dictionary of tyre set count grouped by visual tyre compound.
        """
        groupings_by_comp = {}
        for ts in tyre_sets:
            vis = ts['visual-tyre-compound']
            act = ts['actual-tyre-compound']

            stats = groupings_by_comp.setdefault(
                vis, {'actual-tyre-compound': act, 'count': 0}
            )
            stats['count'] += 1
        return groupings_by_comp

    def _update_available_tyres_display(self, groupings_by_comp: Dict[str, Dict[str, Any]]) -> None:
        """Update the right side of top section with available fresh tyres.

        Args:
            groupings_by_comp (Dict[str, Dict[str, Any]]): Dictionary of tyre counts by visual compound.
        """
        # Reset all counts to 0 first
        tyre_counts = {
            "Soft": 0,
            "Medium": 0,
            "Hard": 0,
            "Super Soft": 0,
            "Inters": 0,
            "Wet": 0
        }

        # Update counts for available tyres
        for visual_compound, stats in groupings_by_comp.items():
            count = stats['count']
            if visual_compound in tyre_counts:
                tyre_counts[visual_compound] = count

        self.set_qml_property("tyreCounts", tyre_counts)

    def _update_wear_table(self, curr_wear: Dict[str, float], curr_lap: int,
                          predictions: Optional[List[Dict]], pit_lap: Optional[int]) -> None:
        """Update the wear table with current and predicted values."""
        rows_data = [{
            'label': 'curr',
            'lap_num': curr_lap,
            'fl': curr_wear.get('front-left-wear', 0.0),
            'fr': curr_wear.get('front-right-wear', 0.0),
            'rl': curr_wear.get('rear-left-wear', 0.0),
            'rr': curr_wear.get('rear-right-wear', 0.0),
        }]

        # Add predictions if available
        if predictions and len(predictions) > 0:
            end_lap = self._select_end_lap(predictions)

            if pit_lap:
                lap_sequence = [curr_lap, pit_lap, end_lap]
            else:
                mid_lap = curr_lap + (end_lap - curr_lap) // 2
                lap_sequence = [curr_lap, mid_lap, end_lap]

            # Skip curr lap (already added)
            for lap in lap_sequence[1:]:
                pred = self._find_closest_prediction(predictions, lap)
                if not pred:
                    continue

                label = f"{pred['lap-number']}"
                if pit_lap and lap == pit_lap:
                    label += " (Pit)"

                rows_data.append({
                    'label': label,
                    'lap_num': pred['lap-number'],
                    'fl': pred.get('front-left-wear', 0.0),
                    'fr': pred.get('front-right-wear', 0.0),
                    'rl': pred.get('rear-left-wear', 0.0),
                    'rr': pred.get('rear-right-wear', 0.0),
                })

        # Sort non-curr rows by ascending lap number (closest-prediction snapping
        # can produce out-of-order results when predictions are sparse).
        rows_data = rows_data[:1] + sorted(rows_data[1:], key=lambda r: r['lap_num'])

        # Ensure we always have exactly 3 rows
        while len(rows_data) < self.NUM_WEAR_ROWS:
            rows_data.append(self._blank_row())

        self.sync_table(self._differ, "tableUpdate", rows_data[:self.NUM_WEAR_ROWS])

    def _blank_row(self) -> Dict[str, Any]:
        """Padding row. Every key the real rows carry must be present: ListModel
        roles are fixed by the first append(), so an absent one is unsettable."""
        return {
            'label': '',
            'lap_num': self.NO_LAP,
            'fl': self.NO_WEAR,
            'fr': self.NO_WEAR,
            'rl': self.NO_WEAR,
            'rr': self.NO_WEAR,
        }

    def _find_closest_prediction(self, predictions: List[Dict], target_lap: int) -> Optional[Dict]:
        """Find the prediction closest to the target lap."""
        if not predictions:
            return None
        return min(predictions, key=lambda p: abs(p["lap-number"] - target_lap))

    def _select_end_lap(self, predictions: List[Dict[str, Any]]) -> int:
        """
        Select the lap-number for the end lap.
        First lap whose max tyre wear exceeds PUNCTURE_WEAR,
        otherwise fall back to the last prediction.
        """
        for pred in predictions:
            max_wear = max(
                pred.get('front-left-wear', 0.0),
                pred.get('front-right-wear', 0.0),
                pred.get('rear-left-wear', 0.0),
                pred.get('rear-right-wear', 0.0),
            )

            if max_wear >= self.tyre_wear_threshold:
                return pred["lap-number"]

        return predictions[-1]["lap-number"]


    def _is_wear_prediction_supported(self, data: Dict[str, Any]) -> bool:
        """Check if wear prediction is supported for this event."""
        event_type: str = data.get("event-type", "")
        return event_type and "Race" in event_type
