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

from PySide6.QtCore import QTimer

from apps.hud.common import (get_ref_row, is_practice_session,
                             is_qualifying_session, is_race_type_session,
                             is_tt_session)
from apps.hud.ui.overlays.base.base_overlay import BaseOverlay
from apps.hud.ui.overlays.base.overlay_settings import (OverlaySetting,
                                                    Toggle)
from lib.config import OverlayId, PngSettings
from lib.f1_types import F1Utils
from lib.logger import PngLogger

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class LapTimerOverlay(BaseOverlay):
    """QML-based overlay displaying lap timing information for racing sessions."""

    OVERLAY_ID = OverlayId.LAP_TIMER
    QML_FILE: Path = Path(__file__).parent / "lap_timer_overlay.qml"
    CONFIG_FIELDS = frozenset({"lap_timer_minimal"})

    # Display constants
    DEFAULT_TIME = "--:--.---"
    DEFAULT_DELTA = "---"
    DEFAULT_SECTOR_STATUS = [F1Utils.SECTOR_STATUS_NA] * 3

    def __init__(self, settings: PngSettings, logger: PngLogger):
        """Initialize lap timer overlay.

        Args:
            settings (PngSettings): App settings
            logger (PngLogger): Logger object
        """
        # Session state
        self.curr_session_uid = None
        self.last_lap_num: Optional[int] = None
        self.show_last_lap_sector_bar = False
        self.min_overlay_style = settings.HUD.lap_timer_minimal

        # Timer for last lap sector display
        self.last_sector_display_timer = QTimer()
        self.last_sector_display_timer.setSingleShot(True)
        self.last_sector_display_timer.timeout.connect(self._timer_clear_cb)

        super().__init__(settings, logger)

        self.set_qml_property("minOverlayStyle", self.min_overlay_style)
        self._init_event_handlers()

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        return [Toggle.for_config_field("lap_timer_minimal", "Minimal style", value=lambda: self.min_overlay_style)]

    @final
    def on_settings_changed(self, settings: PngSettings, changed: FrozenSet[str]):
        self.min_overlay_style = settings.HUD.lap_timer_minimal
        self.set_qml_property("minOverlayStyle", self.min_overlay_style)
        # The two styles fill different fields and SC texts
        self._replay_cached_state()

    def _init_event_handlers(self):
        """Initialize event handlers."""
        @self.on_event("race_table_update")
        def handle_race_update(data: Dict[str, Any]) -> None:
            """Handle race table update events."""
            session_type = data["event-type"]
            if session_type == "None":
                return

            if is_tt_session(session_type):
                self._handle_tt_update(data)
                return

            ref_row = get_ref_row(data)
            if not ref_row:
                return

            # Handle session changes
            incoming_session_uid = data["session-uid"]
            assert incoming_session_uid is not None
            if self.curr_session_uid != incoming_session_uid:
                self._handle_new_session(incoming_session_uid)

            lap_info = ref_row["lap-info"]
            last_lap = lap_info["last-lap"]
            curr_lap = lap_info["curr-lap"]
            sc_status = data["safety-car-status"]

            # Handle lap number changes
            lap_changed = bool(self.last_lap_num and self.last_lap_num != lap_info["current-lap"])
            if lap_changed:
                self.logger.debug("%s | Lap number changed from "
                                  "%s to %s", self.OVERLAY_ID, self.last_lap_num, lap_info['current-lap'])
                self.show_last_lap_sector_bar = True
                self.last_sector_display_timer.start(5000)

            self.last_lap_num = lap_info["current-lap"]

            if self.min_overlay_style:
                self._handle_minimal_update(curr_lap, last_lap, session_type, sc_status, lap_changed)
            else:
                best_lap = lap_info["best-lap"]
                ref_index = ref_row["driver-info"]["index"]
                table_entries = data["table-entries"]
                self._handle_full_update(curr_lap, last_lap, best_lap, session_type, sc_status, table_entries, ref_index)

    def _handle_minimal_update(
        self,
        curr_lap: Dict[str, Any],
        last_lap: Dict[str, Any],
        session_type: str,
        sc_status: str,
        lap_changed: bool,
    ) -> None:
        """Update only the fields shown in minimal overlay: current time, delta, current sectors."""
        sectors = last_lap["sector-status"] if self.show_last_lap_sector_bar else curr_lap["sector-status"]
        self._update_sector_status("currentSectorStatus", sectors)

        if lap_changed:
            time_str = (
                F1Utils.millisecondsToMinutesSecondsMilliseconds(last_lap["lap-time-ms"])
                if last_lap["lap-time-ms"] else self.DEFAULT_TIME
            )
            self.set_qml_property("currentTime", time_str)
            self.set_qml_property("currentColor", "#FFFFFF")
        elif not self.show_last_lap_sector_bar:
            self._handle_current_lap_display(curr_lap, session_type, sc_status)

        self._calculate_and_update_delta(curr_lap, self._is_safety_car(sc_status))
        self._update_safety_car_status(sc_status)

    def _handle_full_update(
        self,
        curr_lap: Dict[str, Any],
        last_lap: Dict[str, Any],
        best_lap: Dict[str, Any],
        session_type: str,
        sc_status: str,
        table_entries: List[Dict[str, Any]],
        ref_driver_index: int,
    ) -> None:
        """Update all fields for the full overlay."""
        self._update_last_lap(last_lap["lap-time-ms"])
        self._update_best_lap(best_lap["lap-time-ms"])
        self._update_sector_status("lastSectorStatus", last_lap["sector-status"])
        self._update_sector_status("bestSectorStatus", best_lap["sector-status"])

        sectors = last_lap["sector-status"] if self.show_last_lap_sector_bar else curr_lap["sector-status"]
        self._update_sector_status("currentSectorStatus", sectors)

        self._handle_current_lap_display(curr_lap, session_type, sc_status)
        self._handle_delta_and_estimated(curr_lap, best_lap, session_type, sc_status, table_entries, ref_driver_index)
        self._update_safety_car_status(sc_status)

    def _handle_current_lap_display(self, curr_lap: Dict[str, Any], session_type: str, sc_status: str) -> None:
        """Handle current lap display.
        On FP/Quali, If on flying lap, display curr lap time, else display status
        In races, always display everything live
        """
        driver_status = curr_lap["driver-status"]
        if is_race_type_session(session_type):
            # In races, ignore driver_status completely, only consider sc status
            if self._is_safety_car(sc_status):
                self._update_curr_lap_str("VSC" if sc_status == "VIRTUAL_SAFETY_CAR" else "SC")
            else:
                self._update_curr_lap(curr_lap["lap-time-ms"])

        elif driver_status in {"FLYING_LAP", "ON_TRACK"}:
            # Non-race sessions: only update when active
            self._update_curr_lap(curr_lap["lap-time-ms"])

        else:
            self._update_curr_lap_str(driver_status)

    def _handle_delta_and_estimated(
        self,
        curr_lap: Dict[str, Any],
        best_lap: Dict[str, Any],
        session_type: str,
        sc_status: str,
        table_entries: List[Dict[str, Any]],
        ref_driver_index: int
    ) -> None:
        """Handle delta and estimated time calculations."""
        is_sc = self._is_safety_car(sc_status)
        best_ms = best_lap["lap-time-ms"] or 0

        # Calculate delta based on safety car or racing conditions
        delta_ms = self._calculate_and_update_delta(curr_lap, is_sc)

        # Update estimated time with position prediction
        est_str = self._calculate_estimated_time(
            best_ms, delta_ms, session_type, table_entries, ref_driver_index
        )
        self._update_estimated(est_str)

    def _calculate_and_update_delta(self, curr_lap: Dict[str, Any], is_sc: bool) -> Optional[int]:
        """Calculate and update delta, returning delta in milliseconds."""
        if is_sc:
            delta_sc = curr_lap["delta-sc-sec"]
            if delta_sc is not None:
                self._update_delta_sec(delta_sc, is_sc=True)
                return int(delta_sc * 1000)
        else:
            delta_ms = curr_lap["delta-ms"]
            if delta_ms is not None:
                self._update_delta_ms(delta_ms, is_sc=False)
                return delta_ms

        self._clear_delta()
        return None

    def _calculate_estimated_time(
        self,
        best_ms: int,
        delta_ms: Optional[int],
        session_type: str,
        table_entries: List[Dict[str, Any]],
        ref_driver_index: int
    ) -> str:
        """Calculate estimated lap time with optional position prediction."""
        if not best_ms or delta_ms is None:
            return self.DEFAULT_TIME

        estimated_ms = best_ms + delta_ms
        if estimated_ms <= 0:
            self.logger.debug("%s | Negative estimated lap time. %d + %d", self.OVERLAY_ID, best_ms, delta_ms)
            return self.DEFAULT_TIME

        est_str = F1Utils.millisecondsToMinutesSecondsMilliseconds(estimated_ms)

        # Add position prediction for practice/qualifying sessions
        if self._should_predict_position(session_type, table_entries):
            predicted_pos = self._get_predicted_position(
                delta_ms, table_entries, estimated_ms, ref_driver_index
            )
            if predicted_pos:
                est_str += f" | (P{predicted_pos})"

        return est_str

    def _should_predict_position(self, session_type: str, table_entries: List[Dict[str, Any]]) -> bool:
        """Check if position prediction should be performed."""
        return (is_practice_session(session_type) or is_qualifying_session(session_type)) and table_entries

    def _get_predicted_position(
        self,
        delta_ms: int,
        table_entries: List[Dict[str, Any]],
        estimated_ms: int,
        ref_driver_index: int
    ) -> Optional[int]:
        """Get predicted position based on delta and estimated time."""
        if delta_ms <= 0:
            # Current lap is an improvement - predict new position
            return self._predict_quali_position(table_entries, estimated_ms, ref_driver_index)

        # No improvement - position stays the same
        if ref_driver := self._find_driver_by_index(table_entries, ref_driver_index):
            return ref_driver["driver-info"]["position"]
        return None

    def _find_driver_by_index(
        self, table_entries: List[Dict[str, Any]], driver_index: int
    ) -> Optional[Dict[str, Any]]:
        """Find driver entry by index."""
        return next((x for x in table_entries if x["driver-info"]["index"] == driver_index), None)

    def _predict_quali_position(
        self,
        table_entries: List[Dict[str, Any]],
        estimated_ms: int,
        ref_driver_index: int,
    ) -> Optional[int]:
        """
        Predict where the current estimated lap would place the driver.
        Returns 1-based position or None if prediction cannot be made.
        """

        if not table_entries or estimated_ms is None:
            return None

        ranked: list[tuple[int, bool, int]] = []
        has_other_laps = False

        for entry in table_entries:
            driver_index = entry["driver-info"]["index"]
            best_ms = entry["lap-info"]["best-lap"]["lap-time-ms"]

            if driver_index == ref_driver_index:
                # ref driver uses estimated lap
                ranked.append((estimated_ms, True, driver_index))
            elif best_ms:
                # Get effective lap time for other drivers
                driver_lap_ms = best_ms

                # Try to get current lap estimate for any session
                curr_lap = entry["lap-info"]["curr-lap"]
                if curr_lap:
                    on_flying_lap = curr_lap.get("driver-status") in {"FLYING_LAP", "ON_TRACK"}
                    lap_is_valid = curr_lap.get("is-valid")
                    delta_ms = curr_lap.get("delta-ms")
                    if on_flying_lap and lap_is_valid and delta_ms is not None:
                        # estimated_lap = best_lap + delta
                        estimated = best_ms + delta_ms
                        # Use the minimum: stick with best if current is worse
                        driver_lap_ms = min(estimated, best_ms)

                # only include others if they have a valid lap
                if driver_lap_ms:
                    has_other_laps = True
                    ranked.append((driver_lap_ms, False, driver_index))

        # If no one else has set a lap, ref driver is P1 by definition
        if not has_other_laps:
            return 1

        # Sort rules:
        # 1. Faster lap first (lower ms)
        # 2. On tie: ref driver loses (ref=True sorts AFTER False)
        ranked.sort(key=lambda x: (x[0], x[1]))

        for i, (_, _, driver_index) in enumerate(ranked, start=1):
            if driver_index == ref_driver_index:
                return i

        return None

    def _handle_new_session(self, session_uid: str):
        """Handle new session detection.

        Args:
            session_uid: New session unique identifier
        """
        self.clear()
        self.curr_session_uid = session_uid
        self.logger.info('%s New session detected: %s', self.OVERLAY_ID, session_uid)

    def clear(self):
        """Reset all display fields to default values."""
        self.set_qml_property("currentTime", self.DEFAULT_TIME)
        self.set_qml_property("currentColor", "#00FFFF")
        self.set_qml_property("lastTime", self.DEFAULT_TIME)
        self.set_qml_property("bestTime", self.DEFAULT_TIME)
        self.set_qml_property("deltaTime", self.DEFAULT_DELTA)
        self.set_qml_property("deltaColor", "#FFFFFF")
        self.set_qml_property("estimatedTime", self.DEFAULT_TIME)
        self.set_qml_property("currentSectorStatus", self.DEFAULT_SECTOR_STATUS)
        self.set_qml_property("lastSectorStatus", self.DEFAULT_SECTOR_STATUS)
        self.set_qml_property("bestSectorStatus", self.DEFAULT_SECTOR_STATUS)
        self.set_qml_property("isSafetyCar", False)
        self.set_qml_property("safetyCarText", "")

        self.curr_session_uid = None
        self.show_last_lap_sector_bar = False

    def _update_last_lap(self, last_lap_ms: Optional[int]):
        """Update last lap time display.

        Args:
            last_lap_ms: Last lap time in milliseconds
        """
        time_str = (
            F1Utils.millisecondsToMinutesSecondsMilliseconds(last_lap_ms)
            if last_lap_ms else self.DEFAULT_TIME
        )
        self.set_qml_property("lastTime", time_str)

    def _update_best_lap(self, best_lap_ms: Optional[int]):
        """Update best lap time display.

        Args:
            best_lap_ms: Best lap time in milliseconds
        """
        time_str = (
            F1Utils.millisecondsToMinutesSecondsMilliseconds(best_lap_ms)
            if best_lap_ms else self.DEFAULT_TIME
        )
        self.set_qml_property("bestTime", time_str)

    def _update_curr_lap(self, curr_lap_ms: Optional[int]):
        """Update current lap time display.

        Args:
            curr_lap_ms: Current lap time in milliseconds
        """
        time_str = (
            F1Utils.millisecondsToMinutesSecondsMilliseconds(curr_lap_ms)
            if curr_lap_ms else self.DEFAULT_TIME
        )
        self._update_curr_lap_str(time_str)

    def _update_curr_lap_str(self, time_str: str):
        """Update current lap display with string."""

        self.set_qml_property("currentTime", time_str)
        self.set_qml_property("currentColor", "#00FFFF")

    def _update_delta_ms(self, delta_ms: int, is_sc: bool):
        """Update delta display with appropriate color.

        Args:
            delta_ms: Delta time in milliseconds
            is_sc: Is safety car
        """
        delta_s = delta_ms / 1000
        self._update_delta_sec(delta_s, is_sc)

    def _update_delta_sec(self, delta_sec: float, is_sc: bool):
        """Update delta display with appropriate color.

        Args:
            delta_sec: Delta time in seconds
            is_sc: Is safety car
        """
        text = F1Utils.formatFloat(delta_sec, precision=3, signed=True)

        # Under SC: positive (or zero) is good
        # Racing: negative is good
        is_good = (delta_sec < 0) != is_sc
        color = "#00FF00" if is_good else "#FF5555"

        self.set_qml_property("deltaTime", text)
        self.set_qml_property("deltaColor", color)

    def _update_estimated(self, est: str):
        """Update estimated lap time display.

        Args:
            est: Formatted estimated time string
        """
        self.set_qml_property("estimatedTime", est)

    def _clear_delta(self):
        """Clear delta field."""
        self.set_qml_property("deltaTime", self.DEFAULT_DELTA)
        self.set_qml_property("deltaColor", "#FFFFFF")

    def _update_sector_status(self, property_name: str, status_list: List[int]):
        """Update sector status bar.

        Args:
            property_name: QML property name (currentSectorStatus, lastSectorStatus, bestSectorStatus)
            status_list: List of 3 sector status values
        """
        if len(status_list) == 3:
            self.set_qml_property(property_name, status_list)

    def _timer_clear_cb(self):
        """Clear the last lap sector bar flag"""
        self.show_last_lap_sector_bar = False
        # Clear the sector bar back to current lap
        self.set_qml_property("currentSectorStatus", self.DEFAULT_SECTOR_STATUS)
        # In minimal mode: bust the currentTime cache so the next event
        # always pushes the live lap time through, even if it happens to
        # match the last-lap string that's currently cached.
        if self.min_overlay_style:
            self.invalidate_qml_cache("currentTime", "currentColor")

    def _is_safety_car(self, status: str) -> bool:
        """Check if the session is in racing or safety car state."""
        return status in {"FULL_SAFETY_CAR", "VIRTUAL_SAFETY_CAR"}

    def _update_safety_car_status(self, sc_status: str) -> None:
        """Drive the SC border and footer visibility from the current safety-car status string."""
        is_sc = self._is_safety_car(sc_status)
        self.set_qml_property("isSafetyCar", is_sc)
        if is_sc:
            if self.min_overlay_style:
                text = "VSC" if sc_status == "VIRTUAL_SAFETY_CAR" else "SC"
            else:
                text = "VIRTUAL SAFETY CAR" if sc_status == "VIRTUAL_SAFETY_CAR" else "SAFETY CAR"
            self.set_qml_property("safetyCarText", text)
        else:
            self.set_qml_property("safetyCarText", "")

    def _handle_tt_update(self, data: Dict[str, Any]) -> None:
        """Handle updates for time trial sessions."""
        # For time trial sessions, only update the current lap time and sector status
        tt_data_outer: dict = data.get("tt-data", {})
        tt_data_inner = tt_data_outer.get("tt-data")
        if not tt_data_outer or not tt_data_inner:
            self.clear()
            return

        last_lap = tt_data_outer.get("last-lap-info", {})

        # Current lap
        curr_lap_info = tt_data_outer.get("current-lap-info") or {}
        curr_lap_ms = curr_lap_info.get("lap-time-ms")
        curr_sector_status = curr_lap_info.get("sector-status", self.DEFAULT_SECTOR_STATUS)

        # Best lap from personal-best-data-set in the TT packet
        best_lap_info = tt_data_outer.get("best-lap-info") or {}
        best_lap_ms = best_lap_info.get("lap-time-ms")
        best_sector_status = best_lap_info.get("sector-status", self.DEFAULT_SECTOR_STATUS)

        # Last lap
        last_lap_ms = last_lap.get("lap-time-ms") if last_lap else None
        last_sector_status = last_lap.get("sector-status", self.DEFAULT_SECTOR_STATUS) if last_lap else self.DEFAULT_SECTOR_STATUS

        # Update current lap display
        self._update_curr_lap(curr_lap_ms)
        self._update_sector_status("currentSectorStatus", curr_sector_status)

        # Update best and last lap displays
        self._update_best_lap(best_lap_ms)
        self._update_last_lap(last_lap_ms)
        self._update_sector_status("bestSectorStatus", best_sector_status)
        self._update_sector_status("lastSectorStatus", last_sector_status)

        # Delta and estimated lap time are not supported in time trial
        self._clear_delta()
        self._update_estimated(self.DEFAULT_TIME)
        self.set_qml_property("isSafetyCar", False)
        self.set_qml_property("safetyCarText", "")
