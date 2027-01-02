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

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton

from lib.child_proc_mgmt import (extract_pngt_save_end_from_line,
                                 extract_pngt_save_start_from_line,
                                 extract_receiving_from_line,
                                 extract_session_save_failed_from_line)
from lib.error_status import PNG_ERROR_CODE_UDP_TELEMETRY_PORT_IN_USE

from ..base_mgr import (STOPPABLE_STATES, ExitReason, PngAppMgrConfig,
                        ShutdownBlockerHandler, SubsystemHealth)
from .settings_change import BackendSettingsChangeBase

if TYPE_CHECKING:
    from apps.launcher.gui import PngLauncherWindow

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class BackendAppMgr(BackendSettingsChangeBase):
    """Implementation of PngApp for backend services"""

    MODULE_PATH = "apps.backend"
    DISPLAY_NAME = "Core"
    SHORT_NAME = "CORE"

    # Emitted from any thread. They carry nothing: read the properties named here
    receiving_changed = Signal()    # receiving
    saves_changed = Signal()        # is_saving, last_save_failed

    def __init__(self,
                 common_cfg: PngAppMgrConfig,
                 replay_server: bool):
        """Initialize the backend manager
        :param common_cfg: Common configuration for the backend app manager
        :param replay_server: Whether to run the replay server
        """

        extra_args = []
        if common_cfg.debug_mode:
            extra_args.append("--debug")
        if replay_server:
            extra_args.append("--replay-server")
        final_args = [*common_cfg.args, *extra_args]

        config = replace(common_cfg,
                         args=final_args,
                         post_start_cb=self.post_start,
                         post_stop_cb=self.post_stop
        )

        super().__init__(
            config=config,
        )
        self._receiving: Optional[bool] = None
        self._is_saving = False
        self._last_save_failed = False
        self._exit_save_path: Optional[Path] = None
        self.register_exit_reason(PNG_ERROR_CODE_UDP_TELEMETRY_PORT_IN_USE, ExitReason(
            code=PNG_ERROR_CODE_UDP_TELEMETRY_PORT_IN_USE,
            status="UDP Port Conflict",
            title="UDP port in use",
            message="The UDP port is already in use by another process. Please close the other process and try again or change the port.",
            can_restart=False,
            settings_field='Network -> "F1 UDP Telemetry Port"',
            settings_path="Network.telemetry_port"
        ))
        self.register_shutdown_blocker_handler("unsaved-session", ShutdownBlockerHandler(
            describe=self._describe_unsaved_session, remedy=self._start_exit_save,
            get_remedy_error=self._get_exit_save_error))
        self.register_shutdown_blocker_handler("save-in-progress", ShutdownBlockerHandler(
            describe=self._describe_save_in_progress, wait=True))
        self.register_line_handler(self._handle_pngt_write_notification)
        self.register_line_handler(self._handle_save_failed_notification)
        self.register_line_handler(self._handle_receiving_notification)

    @property
    def receiving(self) -> Optional[bool]:
        """True while the game is sending data, False once it stopped, None if it has not sent any since Core started"""
        return self._receiving

    @property
    def is_saving(self) -> bool:
        """True while a .pngt is being written"""
        return self._is_saving

    @property
    def last_save_failed(self) -> bool:
        """True from a failed save until the next one starts"""
        return self._last_save_failed

    def _describe_unsaved_session(self, detail: Dict[str, Any]) -> str:
        """Line for the user about a session that has not been saved, or has gone on since"""
        session = f"{detail['session_type']} at {detail['circuit']}"
        if detail["was_saved"]:
            return f"{session} has changed since it was last saved."
        return f"{session} has not been saved."

    def _describe_save_in_progress(self, detail: Dict[str, Any]) -> str:
        """Line for the user about a session that is being saved"""
        return f"Saving {detail['session_type']} at {detail['circuit']}..."

    def _start_exit_save(self) -> Optional[str]:
        """Save the session because the launcher is closing. Returns what went wrong, if anything"""
        # With the lap analyzer off there may be no .pngt write to clear an earlier failure
        self._last_save_failed = False
        rsp = self.mgmt_request("manual-save")
        if rsp["status"] != "success":
            return f"The session could not be saved: {rsp.get('message') or 'unknown error'}"
        self._exit_save_path = Path(rsp["path"])
        self.info_log(f"Saving before closing: {self._exit_save_path}")
        return None

    def _get_exit_save_error(self) -> Optional[str]:
        """What went wrong with _start_exit_save()'s save, if anything. Call it once the save has ended"""
        # Core replies before the files are complete, so its reply does not say whether they ever were
        if self._last_save_failed or not self._exit_save_path.exists():
            return f"The session could not be saved to {self._exit_save_path.parent}."
        return None

    def _finalize_stop(self, health: SubsystemHealth, label: Optional[str] = None):
        """Forget what the process that just ended was doing"""
        super()._finalize_stop(health, label)
        # After the state left STOPPABLE_STATES, so a late token from the dead process cannot set it again
        with self._process_lock:
            self._receiving = None
        self.receiving_changed.emit()
        self._is_saving = False
        self.saves_changed.emit()

    def get_buttons(self) -> List[QPushButton]:
        """Return a list of button objects directly
        :return: List of button objects
        """

        self.start_stop_button = self.build_button(self.get_icon("start"), self.start_stop_callback, "Start")
        self.manual_save_button = self.build_button(self.get_icon("save"), self.manual_save, "Manual Save")

        return [
            self.start_stop_button,
            self.manual_save_button,
        ]

    def post_start(self):
        """Update buttons after app start"""
        self.set_button_icon(self.start_stop_button, self.get_icon("stop"))
        self.set_button_tooltip(self.start_stop_button, "Stop")
        self.set_button_state(self.start_stop_button, True)
        self.set_button_state(self.manual_save_button, True)
        self._set_activity_label(None)

    def post_stop(self):
        """Update buttons after app stop"""
        self.set_button_icon(self.start_stop_button, self.get_icon("start"))
        self.set_button_tooltip(self.start_stop_button, "Start")
        self.set_button_state(self.start_stop_button, True)
        self.set_button_state(self.manual_save_button, False)
        self._set_activity_label(None)

    def manual_save(self):
        """Send a manual save command to the backend."""
        self.debug_log("Sending manual save command to backend...")
        rsp = self.mgmt_request("manual-save")

        status = rsp["status"]
        message = rsp.get("message")

        if status == "success":
            self.info_log(f"Manual save started. Path {message}")
            self.show_success("Manual Save Started",
                              f"The session is being saved to:\n{message}\n\nA large session can take a few seconds to finish writing.")

        else:
            error = rsp.get("error")
            message = rsp.get("message", "")
            self.info_log(f"Error in manual save: error={error} message={message}")

            error_details = "\n".join(filter(None, [error, message])) or "Unknown error"
            self.show_error("Manual Save Error", error_details)

    def start_stop_callback(self):
        """Start or stop the backend application."""
        # disable the button. enable in post_start/post_stop
        self.set_button_state(self.start_stop_button, False)
        self.set_button_state(self.manual_save_button, False)
        try:
            # Call the start_stop method
            self.start_stop("Stop button pressed")
        except Exception as e: # pylint: disable=broad-exception-caught
            # Log the error or handle it as needed
            self.debug_log(f"{self.DISPLAY_NAME}:Error during start/stop: {e}")
            # If no exception, it will be handled in post_start/post_stop
            self.set_button_state(self.start_stop_button, True)

    def _handle_pngt_write_notification(self, line: str) -> bool:
        """Handle the pngt write status. set the label

        Args:
            line (str): stdout line

        Returns:
            bool: True if a pngt write (start/end) notification
        """
        if extract_pngt_save_start_from_line(line):
            self.debug_log("Received pngt save start notification")
            self._set_activity_label("Saving")
            self._is_saving = True
            self._last_save_failed = False
            self.saves_changed.emit()
            return True

        if extract_pngt_save_end_from_line(line):
            self.debug_log("Received pngt save end notification")
            self._set_activity_label(None)
            self._is_saving = False
            self.saves_changed.emit()
            return True

        return False

    def _handle_save_failed_notification(self, line: str) -> bool:
        """Remember that a save failed

        Args:
            line (str): stdout line

        Returns:
            bool: True if a failed save notification
        """
        file_path = extract_session_save_failed_from_line(line)
        if file_path is None:
            return False
        self.debug_log(f"Received save failed notification: {file_path}")
        self._last_save_failed = True
        self.saves_changed.emit()
        return True

    def _handle_receiving_notification(self, line: str) -> bool:
        """Track whether the game is sending data

        Args:
            line (str): stdout line

        Returns:
            bool: True if a receiving notification
        """
        receiving = extract_receiving_from_line(line)
        if receiving is None:
            return False
        self.debug_log(f"Received receiving notification: {receiving}")
        with self._process_lock:
            # STARTING counts too: the game may already be sending before Core reports ready
            if self._state not in STOPPABLE_STATES:
                return True
            self._receiving = receiving
        self.receiving_changed.emit()
        return True
