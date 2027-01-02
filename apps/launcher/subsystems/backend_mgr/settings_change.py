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

import json
from typing import List, Tuple

from lib.config import CaptureSettings, LapAnalyzerSettings, PngSettings

from ..base_mgr import PngAppMgrBase

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

class BackendSettingsChangeBase(PngAppMgrBase):
    """The settings-change half of BackendAppMgr: decides what a settings change means for the
    backend - which fields can be pushed to the running child over IPC, and which need a restart -
    and sends the live config change commands. Never instantiated on its own; BackendAppMgr
    supplies the identity fields and the lifecycle/UI half."""

    ABSTRACT = True

    def on_settings_change(self, new_settings: PngSettings) -> bool:
        """Handle changes in settings for the backend application

        :param new_settings: New settings

        :return: True if the app needs to be restarted
        """

        # Update UDP action codes if required
        # The HUD's keybinds are the HUD manager's: the backend only owns the Network ones
        udp_action_codes_applied = self.push_udp_action_codes_change(new_settings, "Network", [
            "udp_tyre_delta_action_code",
        ])

        # Update forwarding targets if changed - no restart needed
        if self.curr_settings.diff(new_settings, {"Forwarding": []}):
            self.send_forwarding_config_change(new_settings.Forwarding.forwarding_targets)
        else:
            self.debug_log(f"{self.DISPLAY_NAME} Forwarding targets NO CHANGE")

        # Update hot swappable capture settings if changed - no restart needed, unless the backend never got them
        capture_send_failed = False
        if capture_diff := self.curr_settings.diff(new_settings, {
            # Capture fields the backend can apply without a restart. Add a field here only after wiring it
            # into F1TelemetryHandler.updateCaptureSettings or SessionState.updateCaptureSettings - anything
            # else belongs in the restart required list below.
            "Capture": [
                "post_race_data_autosave",
                "post_quali_data_autosave",
                "post_fp_data_autosave",
                "post_tt_data_autosave",
                "save_race_ctrl_msg",
                "just_in_case_autosave",
                "unified_save_format",
                "session_dir",
            ],
        }):
            self.debug_log(f"{self.DISPLAY_NAME} Capture settings change: {json.dumps(capture_diff, indent=2)}")
            capture_send_failed = not self.send_capture_config_change(new_settings.Capture)
        else:
            self.debug_log(f"{self.DISPLAY_NAME} Capture settings NO CHANGE")

        # Lap analyzer settings are read at decision time by the backend - no restart needed, unless the
        # backend never got them. The new settings are already on disk, so a restart picks them up.
        lap_analyzer_send_failed = False
        if self.curr_settings.diff(new_settings, {"LapAnalyzer": []}):
            lap_analyzer_send_failed = not self.send_lap_analyzer_config_change(new_settings.LapAnalyzer)

        needs_restart = self.needs_restart(new_settings)

        # Restart if a field requires it, or a live push failed. A stopped backend is not started just to apply settings
        return (needs_restart
                or not udp_action_codes_applied
                or ((capture_send_failed or lap_analyzer_send_failed) and self.is_running))

    def needs_restart(self, new_settings: PngSettings) -> bool:
        """Whether a field changed that the backend only reads when it starts. Changes nothing"""
        diff = self.curr_settings.diff(new_settings, {
            "Network": [
                "telemetry_port",
                "wdt_interval_sec",
                "broker_xsub_port",
                "broker_router_port",
                "enable_pkt_ordering",
            ],
            "Display" : [
                "local_telemetry_rate",
            ],
            "Logging" : [],
            "Privacy" : [],
            "StreamOverlay" : [],
            "TimeLossInPitsF1": [],
            "TimeLossInPitsF2": [],
            "Prediction": [],
            "HUD": [
                "menu_silence_threshold_sec",
            ],
        })
        if diff:
            self.debug_log(f"{self.DISPLAY_NAME} Restart required fields change: {json.dumps(diff, indent=2)}")
        else:
            self.debug_log(f"{self.DISPLAY_NAME} Restart required fields NO CHANGE")
        return bool(diff)

    def send_forwarding_config_change(self, targets: List[Tuple[str, int]]) -> None:
        """Send updated forwarding targets to the backend without restarting it."""
        self.debug_log(f"Sending forwarding config change to backend. Targets: {targets}")
        rsp = self.mgmt_request("forwarding-config-change",
                                {"targets": [{"host": h, "port": p} for h, p in targets]})
        if rsp.get("status") != "success":
            self.error_log(f"Failed to update forwarding config: {rsp}")
        else:
            self.debug_log(f"Forwarding config change response: {rsp}")

    def send_capture_config_change(self, capture_settings: CaptureSettings) -> bool:
        """Send updated capture settings to the backend without restarting it.

        The whole section is sent; the backend picks out the fields it can apply live.

        Returns:
            bool: True if the backend applied them
        """
        self.debug_log("Sending capture config change to backend...")
        return self._send_simple_config_change("capture-config-change",
                                        {"capture": capture_settings.model_dump(mode="json")})

    def send_lap_analyzer_config_change(self, lap_analyzer_settings: LapAnalyzerSettings) -> bool:
        """Send updated lap analyzer settings to the backend without restarting it.

        Returns:
            bool: True if the backend applied them
        """
        self.debug_log("Sending lap analyzer config change to backend...")
        return self._send_simple_config_change("lap-analyzer-config-change",
                                        {"lap_analyzer": lap_analyzer_settings.model_dump(mode="json")})

    def _send_simple_config_change(self, command: str, value: dict) -> bool:
        """Send a simple config change command to the backend without restarting it.

        Returns:
            bool: True if the backend reported success
        """
        rsp = self.mgmt_request(command, value)
        if rsp.get("status") != "success":
            self.error_log(f"Failed to update {command}: {rsp}")
            return False
        self.debug_log(f"{command} change response: {rsp}")
        return True
