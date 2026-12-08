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

import json
import sys
import threading
from dataclasses import dataclass, replace
from typing import (TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple,
                    override)

from pydantic import ValidationError
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton

from lib.button_debouncer import ButtonDebouncer
from lib.config import HudSettings, OverlayId, OverlayPosition, PngSettings

from ..base_mgr import AppState, PngAppMgrBase, PngAppMgrConfig
from .popup import OverlaysAdjustPopup, SliderItem

if TYPE_CHECKING:
    from apps.launcher.gui import PngLauncherWindow


# -------------------------------------- BUTTON CONFIGURATION ----------------------------------------------------------

@dataclass
class ButtonConfig:
    """Configuration for a button"""
    name: str
    icon: str
    callback: Callable
    tooltip: str
    enabled_when_stopped: bool = False

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class HudAppMgr(PngAppMgrBase):
    """Implementation of PngApp for save viewer"""

    MODULE_PATH = "apps.hud"
    DISPLAY_NAME = "HUD"
    SHORT_NAME = "HUD"

    def __init__(self,
                 common_cfg: PngAppMgrConfig):
        """Initialize the HUD subsystem manager
        :param common_cfg: Common configuration for the HUD app manager
        """
        self.supported = (sys.platform == "win32") # Only supported on Windows
        self.enabled = common_cfg.settings.HUD.enabled
        self.integration_test_interval = 2.0
        final_args = common_cfg.args + ["--debug"] if common_cfg.debug_mode else (common_cfg.args or [])
        self.locked = True # HUD starts locked by default
        self.debouncer = ButtonDebouncer(debounce_time=0.2)
        self.integration_test_thread = None
        self.integration_test_stop_event = threading.Event()

        # Button registry
        self.buttons: Dict[str, QPushButton] = {}

        config = replace(common_cfg,
                         args=final_args,
                         post_start_cb=self.post_start,
                         post_stop_cb=self.post_stop)

        super().__init__(
            config=config,
        )
        if not self.enabled:
            self._set_state(AppState.DISABLED)
        elif not self.supported:
            self._set_state(AppState.UNSUPPORTED)

        self.overlays_adj_popup = OverlaysAdjustPopup(self.window)
        self.overlays_adj_popup.set_hint("Right-click an overlay for its own settings")
        self.overlays_adj_popup.hide()

    def _get_button_configs(self) -> List[ButtonConfig]:
        """Define button configurations

        Returns:
            List of button configurations in display order
        """
        return [
            ButtonConfig(
                name="start_stop",
                icon="start",
                callback=self.start_stop_callback,
                tooltip="Start",
                enabled_when_stopped=True
            ),
            ButtonConfig(
                name="hide_show",
                icon="show-hide",
                callback=self.hide_show_callback,
                tooltip="Hide/Show"
            ),
            ButtonConfig(
                name="prev_page",
                icon="prev-page",
                callback=self.prev_page_callback,
                tooltip="Previous MFD Page"
            ),
            ButtonConfig(
                name="next_page",
                icon="next-page",
                callback=self.next_page_callback,
                tooltip="Next MFD Page"
            ),
            ButtonConfig(
                name="reset",
                icon="reset",
                callback=self.reset_callback,
                tooltip="Reset Overlays Positions (right-click to reset a single overlay)"
            ),
            ButtonConfig(
                name="mfd_interact",
                icon="mfd-interact",
                callback=self.mfd_interact_callback,
                tooltip="MFD Interact"
            ),
            ButtonConfig(
                name="lock",
                icon="unlock",
                callback=self.lock_callback,
                tooltip="Edit Overlays"
            ),
        ]

    def get_buttons(self) -> List[QPushButton]:
        """Return a list of button objects directly
        :return: List of button objects
        """
        button_list = []
        for config in self._get_button_configs():
            btn = self.build_button(
                self.get_icon(config.icon),
                config.callback,
                config.tooltip
            )
            assert btn, f"Failed to build button for {config.name}"
            assert config.name not in self.buttons, f"Duplicate button name: {config.name}"
            self.buttons[config.name] = btn

            # Set initial state based on enabled flag
            if not self.enabled:
                self.set_button_state(btn, False)

            button_list.append(btn)

        # Right-clicking the reset button offers a per-overlay reset menu
        reset_btn = self.buttons["reset"]
        reset_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        reset_btn.customContextMenuRequested.connect(self._show_reset_overlay_menu)

        return button_list

    def _show_reset_overlay_menu(self, pos: QPoint):
        """Show a context menu of enabled overlays; selecting one resets only that overlay."""
        reset_btn = self.buttons["reset"]
        menu = QMenu(reset_btn)
        menu.setStyleSheet("""
            QMenu {
                background-color: rgba(32, 32, 32, 255);
                border: 1px solid rgba(255, 255, 255, 40);
                border-radius: 6px;
                padding: 4px;
            }
            QMenu::item {
                color: white;
                font-family: "Formula1";
                font-size: 13px;
                padding: 6px 20px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #0e639c;
            }
            QMenu::item:disabled {
                color: rgba(255, 255, 255, 90);
            }
        """)
        for oid in self.curr_settings.HUD.enabled_overlays_by_id():
            action = menu.addAction(oid.display_name)
            action.triggered.connect(lambda _checked=False, oid=oid: self._reset_overlays([oid]))
        if menu.isEmpty():
            menu.addAction("No overlays enabled").setEnabled(False)
        menu.exec(reset_btn.mapToGlobal(pos))

    def _update_all_button_states(self, running: bool):
        """Update all button states based on running state

        Args:
            running: Whether the HUD is currently running
        """
        configs = {cfg.name: cfg for cfg in self._get_button_configs()}

        for name, btn in self.buttons.items():
            config = configs.get(name)
            if not config:
                continue

            # Enable button if running OR if it's enabled when stopped
            should_enable = running or config.enabled_when_stopped
            self.set_button_state(btn, should_enable)

    def hide_show_callback(self):
        """Open the dashboard viewer in a web browser."""
        self.debug_log("Sending hide/show command to HUD...")
        rsp = self.mgmt_request("toggle-overlays-visibility")
        self.debug_log(str(rsp))

    def lock_callback(self):
        """Lock or unlock the HUD from receiving data."""
        if not self.debouncer.onButtonPress("lock_button"):
            self.debug_log("Lock button press debounced.")
            return
        self._toggle_lock()

    def lock_before_settings(self) -> bool:
        """Offer to lock unlocked overlays before the Settings window opens.

        Returns:
            True if the overlays are locked, already or now, so Settings may open
        """
        # Settings is modal, so this keeps it and unlocked overlays apart: a Settings save
        # that restarts an unlocked HUD would lose its unsaved drags and popover edits.
        if self.locked:
            return True
        reply = QMessageBox.question(
            self.window,
            "Lock Overlays",
            "The overlays are unlocked. Lock them and save their changes before opening Settings?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return False
        self._toggle_lock()
        return self.locked

    def _toggle_lock(self):
        """Lock or unlock the overlays, saving their layout and popover edits on lock."""
        self.debug_log("Toggling HUD lock state...")
        self.set_button_state(self.buttons["lock"], False)

        requested_state = not self.locked
        success, rsp = self._request_lock_state_change(
            old_value=self.locked,
            new_value=requested_state,
        )

        self.set_button_state(self.buttons["lock"], True)

        if success:
            self.locked = requested_state
            if self.locked:
                try:
                    self._save_layout_if_changed(rsp)
                except Exception as e:  # pylint: disable=broad-except
                    self.error_log(f"Failed to persist HUD layout: {e}")
        else:
            # The HUD did not change state, so neither does the launcher's view of it
            self.error_log("Failed to toggle lock state.")

        self._show_lock_state()

    def _show_lock_state(self) -> None:
        """Set the lock button and the overlays adjust popup to match self.locked."""
        if self.locked:
            self.set_button_icon(self.buttons["lock"], self.get_icon("unlock"))
            self.set_button_tooltip(self.buttons["lock"], "Edit Overlays")
            self.overlays_adj_popup.hide()
        else:
            self.set_button_icon(self.buttons["lock"], self.get_icon("lock"))
            self.set_button_tooltip(self.buttons["lock"], "Lock Overlays")
            self.show_overlays_adj_popup()

    def _reset_to_locked(self) -> None:
        """A HUD process starts locked, and a stopped one cannot be edited: match the launcher to that."""
        # No lock round trip here, so a stop or restart while unlocked loses unsaved drags and popover edits.
        # Accepted: start/stop is a developer action, and Settings can't open while unlocked (lock_before_settings).
        self.locked = True
        self._show_lock_state()

    def reset_callback(self):
        """Reset all HUD overlays to their default layout (left-click), after confirmation."""
        reply = QMessageBox.question(
            self.window,
            "Reset Overlays",
            "Reset all overlays to their default positions, scale factors and opacity overrides?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._reset_overlays()

    def _reset_overlays(self, overlay_ids: Optional[List[OverlayId]] = None):
        """Reset HUD overlay positions, scales and opacity overrides to defaults.

        Args:
            overlay_ids: Overlay IDs to reset. If None, all overlays are reset.
        """
        default_layout_dict = HudSettings.get_default_layout_dict()

        if overlay_ids is None:
            reset_ids = list(default_layout_dict.keys())
        else:
            reset_ids = overlay_ids

        self.debug_log(f"Sending reset overlays command to HUD for: {', '.join(reset_ids)}")

        # Send only the defaults for the overlays being reset
        default_layout_json = HudSettings.get_default_layout_json()
        layout_payload = {oid: default_layout_json[oid] for oid in reset_ids}
        rsp = self.mgmt_request("set-overlays-layout", {"layout": layout_payload})
        if rsp.get("status") != "success":
            self.error_log(f"Failed to reset HUD overlays: {rsp}")
            return

        # IPC success - persist the reset overlays' defaults, keeping the rest untouched
        try:
            if self._save_overlay_changes({oid: default_layout_dict[oid] for oid in reset_ids}, {}):
                self.info_log(f"HUD overlays reset to defaults and saved successfully: {', '.join(reset_ids)}")
        except Exception as e:  # pylint: disable=broad-except
            self.error_log(f"Failed to persist default HUD layout: {e}")

    def next_page_callback(self):
        """Cycle to the next page of the HUD."""
        self.debug_log("Sending next page command to HUD...")
        rsp = self.mgmt_request("next-page")
        self.debug_log(str(rsp))

    def prev_page_callback(self):
        """Cycle to the previous page of the HUD."""
        self.debug_log("Sending previous page command to HUD...")
        rsp = self.mgmt_request("prev-page")
        self.debug_log(str(rsp))

    def mfd_interact_callback(self):
        """Interact with the MFD."""
        self.debug_log("Sending MFD interact command to HUD...")
        rsp = self.mgmt_request("mfd-interact")
        self.debug_log(str(rsp))

    def start(self, reason: str):
        """Check for enabled flag before starting"""
        self.debug_log(f"Starting {self.DISPLAY_NAME}... Reason: {reason}")
        if not self.enabled:
            self.debug_log(f"{self.DISPLAY_NAME} is not enabled.")
            self._set_state(AppState.DISABLED)
            return

        if not self.supported:
            self.debug_log(f"{self.DISPLAY_NAME} is not supported.")
            self._set_state(AppState.UNSUPPORTED)
            return

        # Run the standard start
        super().start(reason)

    def post_start(self):
        """Update buttons after app start"""
        self._update_all_button_states(running=True)
        self._reset_to_locked()

        # Update start/stop button to show stop state
        self.set_button_icon(self.buttons["start_stop"], self.get_icon("stop"))
        self.set_button_tooltip(self.buttons["start_stop"], "Stop")

        # Start integration test thread if in integration test mode
        if self.integration_test_mode:
            self._start_integration_test_thread()

    def post_stop(self):
        """Update buttons after app stop"""
        # Stop integration test thread if running
        if self.integration_test_mode:
            self._stop_integration_test_thread()

        self._update_all_button_states(running=False)
        self._reset_to_locked()

        # Update start/stop button to show start state
        self.set_button_icon(self.buttons["start_stop"], self.get_icon("start"))
        self.set_button_tooltip(self.buttons["start_stop"], "Start")

    def start_stop_callback(self):
        """Start or stop the HUD subsystem."""
        # REALLY disable all buttons - including start/stop
        for btn in self.buttons.values():
            self.set_button_state(btn, False)

        try:
            self.start_stop("Button pressed")
        except Exception as e: # pylint: disable=broad-exception-caught
            self.debug_log(f"{self.DISPLAY_NAME}:Error during start/stop: {e}")
            # Re-enable buttons on error
            self._update_all_button_states(running=True)

    def process_enabled_change(self):
        """
        Process the enabled state change and update the GUI accordingly.

        If the application is enabled, start the HUD subsystem,
        enable the start/stop button, update the lock button text and
        enable the ping button. If the application is disabled, stop
        the HUD subsystem, disable the start/stop button and
        disable the ping and lock buttons.
        """
        if self.enabled:
            self.start("Enabling HUD")
        else:
            self.stop("Disabling HUD")
            self._update_all_button_states(running=False)

    def _send_global_opacity_change(self, opacity: int) -> None:
        """Send global opacity change to HUD app

        Args:
            opacity (int): New global opacity
        """
        self.debug_log("Sending set-global-opacity command to HUD...")
        rsp = self.mgmt_request("set-global-opacity", {"opacity": opacity})
        if rsp.get("status") != "success":
            self.error_log(f"Failed to set global opacity: {rsp}")
        else:
            self.debug_log("Set global opacity command was successful")

    def _start_integration_test_thread(self):
        """Start the integration test thread"""
        self.integration_test_stop_event.clear()
        self.integration_test_thread = threading.Thread(
            target=self._integration_test_worker,
            daemon=True
        )
        self.integration_test_thread.start()
        self.info_log(
            f"Integration test thread started with interval {self.integration_test_interval}s"
        )

    def _stop_integration_test_thread(self):
        """Stop the integration test thread"""
        if self.integration_test_thread and self.integration_test_thread.is_alive():
            self.info_log("Stopping integration test thread...")
            self.integration_test_stop_event.set()
            self.integration_test_thread.join(timeout=5.0)
            self.info_log("Integration test thread stopped")

    def _integration_test_worker(self):
        """Worker thread that periodically calls next_page_callback"""
        i = 1
        while (not self.integration_test_stop_event.is_set()) and \
            (not self.integration_test_stop_event.wait(timeout=self.integration_test_interval)):

            # Just cover all code paths in integration test mode
            if i:
                self.next_page_callback()
            else:
                self.prev_page_callback()
            self.mfd_interact_callback()

            i = (i + 1) % 5

    def on_settings_change(self, new_settings: PngSettings) -> bool:
        """Handle changes in settings for the HUD subsystem

        :param new_settings: New settings

        :return: True if the app needs to be restarted
        """

        # Enabling/disabling overlays requires subsystem restart
        if settings_requiring_restart := self.curr_settings.diff(new_settings, {
            "HUD": [
                "enabled",
                "overlays_speed_unit",
                "auto_hide_in_menu",
                "show_lap_timer",
                "show_timing_tower",
                "timing_tower_col_options",
                "show_mfd",
                "show_track_radar_overlay",
                "mfd_settings",
                "use_windowed_overlays",
                "show_input_overlay",
                "show_hud_overlay",
                "overlays_fuel_estimation_mode",
                "show_circuit_info",
                "show_pu_info",
                "show_fuel_info",
                "show_tyre_info",
                "show_lap_times",
                "show_weather",
                "show_pit_rejoin",
                "show_tyre_sets",
                "show_pace_comp",
                "show_traffic_monitor",
                "show_last_corner_stats",
                "show_rivals_status",
                "show_tyres_status",
                # Edited in the overlay popovers. Lock saves skip this check, so only Reset to Defaults
                # gets here, and the HUD must restart or its next lock writes the old values back.
                "track_radar_idle_opacity",
                "track_radar_range_m",
                "circuit_info_length",
                "circuit_info_minimal",
                "pu_display_harvest_info",
                "lap_timer_minimal",
                "timing_tower_max_rows",
                "timing_tower_tyre_info_mode",
                "timing_tower_relative_best_last_lap",
                "timing_tower_combined_tl_pens",
                "input_overlay_buffer_duration_sec",
                "mfd_tyre_wear_threshold",
                "mfd_tyre_wear_rate_type",
                "mfd_weather_page_ui_type",
                "fuel_info_show_title",
                "tyre_info_show_title",
                "lap_times_show_title",
                "weather_show_title",
                "pit_rejoin_show_title",
                "tyre_sets_show_title",
                "pace_comp_show_title",
                "traffic_monitor_show_title",
                "last_corner_stats_show_title",
                "rivals_status_show_title",
                "tyres_status_show_title",
            ],
            "Network": [
                "broker_xpub_port",
                "broker_router_port",
            ],
            "Display" : [
                "refresh_interval",
                "realtime_overlay_fps",
                "use_cpu_acceleration",
                "wdt_timeout",
            ],
        }):
            self.debug_log(f"HUD settings changed. Restarting app. Diff: {json.dumps(
                settings_requiring_restart, indent=2)}")
            self.enabled = new_settings.HUD.enabled
            return True

        # Keybinds are applied live, or by a restart if the push fails. A restart needs no push: the config
        # is saved before the managers are notified, so the new process loads the new codes.
        return not self.push_udp_action_codes_change(new_settings, "HUD", [
            "toggle_overlays_udp_action_code",
            "lap_timer_toggle_udp_action_code",
            "timing_tower_toggle_udp_action_code",
            "mfd_toggle_udp_action_code",
            "cycle_mfd_udp_action_code",
            "prev_mfd_page_udp_action_code",
            "input_overlay_toggle_udp_action_code",
            "track_radar_overlay_toggle_udp_action_code",
            "mfd_interaction_udp_action_code",
            "hud_overlay_toggle_udp_action_code",
            "circuit_info_toggle_udp_action_code",
            "pu_toggle_udp_action_code",
        ])

    def show_overlays_adj_popup(self):
        """Show the overlays adjustment popup: settings shared by every overlay. Per-overlay ones live in the HUD."""
        hud_settings = self.curr_settings.HUD

        # pylint: disable=unsubscriptable-object
        self.overlays_adj_popup.set_items([
            SliderItem(
                key="overlays_opacity",
                label="Overlays Opacity",
                min=HudSettings.model_fields["overlays_opacity"].json_schema_extra["ui"]["min"],
                max=HudSettings.model_fields["overlays_opacity"].json_schema_extra["ui"]["max"],
                value=hud_settings.overlays_opacity,
                visible=True,
            ),
        ])
        self.overlays_adj_popup.set_confirm_callback(self._overlays_adj_popup_on_confirm)

        # Position below button
        btn = self.buttons["lock"]
        gpos = btn.mapToGlobal(btn.rect().bottomLeft())
        self.overlays_adj_popup.move(gpos)
        self.overlays_adj_popup.show()

    def _overlays_adj_popup_on_confirm(self, values: dict[str, int]):
        """
        Confirm callback for the overlays adjust popup.

        Applies slider values, forces Pydantic re-validation (including cross-field
        constraints), sends IPC updates, and persists settings on success.
        """

        # ---- Build candidate settings (ALLOW invalid intermediate state here) ----
        new_settings = self.curr_settings.model_copy(deep=True)
        new_settings.HUD.overlays_opacity = values["overlays_opacity"]

        # ---- FORCE VALIDATION (this is the important bit) ----
        try:
            validated_settings = type(new_settings).model_validate(
                new_settings.model_dump()
            )
        except ValidationError as e:
            for err in e.errors():
                field = ".".join(str(p) for p in err.get("loc", []))
                message = err.get("msg", "Invalid value")

                self.warning_log(f"HUD validation failed at '{field}': {message}")
                raw_msg = e.errors()[0]["msg"]
                prefix = "Value error, "
                if raw_msg.startswith(prefix):
                    error_text = raw_msg[len(prefix):]
                else:
                    error_text = raw_msg
            self.warning_log(error_text)
            self.show_error("Invalid HUD Settings", error_text)

            return

        # ---- Apply and persist only VALIDATED settings ----
        if self.curr_settings.HUD.overlays_opacity != validated_settings.HUD.overlays_opacity:
            self._send_global_opacity_change(validated_settings.HUD.overlays_opacity)
            self.window.update_settings(validated_settings)
            self.window.save_settings_to_disk(validated_settings)


    def _request_lock_state_change(self, old_value: bool, new_value: bool) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """
        Send lock-widgets IPC request and validate response.

        Returns:
            (success, response)
        """
        rsp = self.mgmt_request("lock-widgets", {"old-value": old_value, "new-value": new_value})
        if rsp.get("status") != "success":
            self.error_log(f"Lock-widgets IPC failed: {rsp}")
            return False, rsp

        return True, rsp

    def _save_layout_if_changed(self, rsp: dict[str, Any]) -> None:
        """Save the layout and the overlays' own settings (edited in their popovers) if either changed."""
        layout: Optional[Dict[str, Dict[str, Any]]] = rsp.get("layout")
        if not layout:
            self.error_log(f"HUD layout not found in lock-widgets response: {json.dumps(rsp, indent=2)}")
            return
        overlay_settings: Dict[str, Any] = rsp.get("overlay_settings", {})

        should_write = False
        parsed_layout_dict = HudSettings.get_layout_dict_from_json(layout)
        for oid, overlay_layout in parsed_layout_dict.items():
            curr_cfg = self.curr_settings.HUD.layout.get(oid)
            if not curr_cfg:
                self.error_log(f"HUD layout for overlay {oid} not found in current settings. Aborting save.")
                return

            if curr_cfg.has_changed(overlay_layout):
                self.debug_log(f"Overlay {oid} layout has changed from {curr_cfg} to {overlay_layout}. "
                               "Saving to disk...")
                should_write = True

        for name, value in overlay_settings.items():
            curr_value = getattr(self.curr_settings.HUD, name)
            if curr_value != value:
                self.debug_log(f"Overlay setting {name} has changed from {curr_value} to {value}. Saving to disk...")
                should_write = True

        if should_write:
            self._save_overlay_changes(parsed_layout_dict, overlay_settings)
        else:
            self.debug_log("Overlay layout and settings have not changed. Not saving to disk...")

    def _save_overlay_changes(self, layout: Dict[OverlayId, OverlayPosition], overlay_settings: Dict[str, Any]) -> bool:
        """Validate, save and propagate these layout entries and overlay-owned HUD fields; others are kept.

        Returns:
            False if the result was invalid and nothing was saved
        """
        try:
            new_settings = self.curr_settings.with_overlay_changes(layout, overlay_settings)
        except ValidationError as e:
            self.error_log(f"Overlay layout or settings are invalid, not saving: {e}")
            return False
        self.window.update_settings(new_settings)
        self.window.save_settings_to_disk(new_settings)
        return True

    @override
    def get_start_by_default(self):
        return self.supported and self.enabled
