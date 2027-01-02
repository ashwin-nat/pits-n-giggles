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

import threading
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMessageBox, QPushButton

from apps.launcher.session_import import (ImportResult, find_already_imported,
                                          import_sessions)
from lib.child_proc_mgmt import extract_sessions_summary_from_line
from lib.config import PngSettings
from lib.error_status import PNG_ERROR_CODE_HTTP_PORT_IN_USE
from lib.file_path import resolve_user_file

from .base_mgr import ExitReason, PngAppMgrBase, PngAppMgrConfig

if TYPE_CHECKING:
    from apps.launcher.gui import PngLauncherWindow

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class WebAppMgr(PngAppMgrBase):
    """Implementation of PngApp for the unified web subsystem (live dashboard + save viewer)"""

    MODULE_PATH = "apps.web"
    DISPLAY_NAME = "Web"
    SHORT_NAME = "WEB"

    # Emitted from any thread. Carries nothing: read sessions_summary and importing
    sessions_changed = Signal()
    _import_finished = Signal(object)   # ImportResult, from the import thread

    def __init__(self,
                 common_cfg: PngAppMgrConfig):
        """Initialize the web manager
        :param common_cfg: Common configuration for the web app manager
        """

        extra_args = []
        if common_cfg.debug_mode:
            extra_args.append("--debug")
        temp_args = common_cfg.args + extra_args
        self._update_local_url(common_cfg.settings)

        config = replace(common_cfg,
                         args=temp_args,
                         post_start_cb=self.post_start,
                         post_stop_cb=self.post_stop
        )

        super().__init__(
            config=config,
        )
        self.register_exit_reason(PNG_ERROR_CODE_HTTP_PORT_IN_USE, ExitReason(
            code=PNG_ERROR_CODE_HTTP_PORT_IN_USE,
            status="HTTP Port Conflict",
            title="HTTP port in use",
            message="The HTTP port is already in use by another process. Please close the other process and try again or change the port.",
            can_restart=False,
            settings_field='Network -> "Pits n\' Giggles HTTP Server Port"',
            settings_path="Network.server_port"
        ))
        self._sessions_summary: Optional[Dict[str, Any]] = None
        self.register_line_handler(self._handle_sessions_summary)
        self._importing = False
        self._import_finished.connect(self._on_import_finished)

    @property
    def sessions_summary(self) -> Optional[Dict[str, Any]]:
        """The last {"count", "latest": {"session-type", "track", "date"} or None} the web app reported, kept while it
        is down. None until the first one"""
        return self._sessions_summary

    @property
    def importing(self) -> bool:
        """True while an import is copying files"""
        return self._importing

    def _handle_sessions_summary(self, line: str) -> bool:
        """Keep the summary of the saved sessions

        Args:
            line (str): stdout line

        Returns:
            bool: True if a sessions summary
        """
        summary = extract_sessions_summary_from_line(line)
        if summary is None:
            return False
        self._sessions_summary = summary
        self.sessions_changed.emit()
        return True

    def get_buttons(self) -> List[QPushButton]:
        """Return a list of button objects directly
        :return: List of button objects
        """

        self.start_stop_button = self.build_button(self.get_icon("start"), self.start_stop_callback, "Start")
        self.open_dashboard_button = self.build_button(self.get_icon("dashboard"), self.open_dashboard,
                                                       "Open Dashboard")
        self.open_obs_overlay_button = self.build_button(self.get_icon("twitch"), self.open_obs_overlay,
                                                         "Open Stream Overlay")
        self.import_button = self.build_button(self.get_icon("import"), self.import_callback, "Import Session Data")

        return [
            self.start_stop_button,
            self.open_dashboard_button,
            self.open_obs_overlay_button,
            self.import_button,
        ]

    def open_dashboard(self):
        """Open the dashboard viewer in a web browser."""
        webbrowser.open(self.local_url, new=2)

    def open_obs_overlay(self):
        """Open the OBS overlay page in a web browser."""
        webbrowser.open(f'{self.local_url}/player-stream-overlay', new=2)

    def import_callback(self):
        """Let the user pick session files, and copy them into the sessions folder in the background."""
        # A web restart enables the button again while an import is still running
        if self._importing:
            return
        files = [Path(file) for file in self.window.select_files("Import Sessions", "Session files (*.pngt *.json)")]
        if not files:
            return

        session_dir = Path(resolve_user_file(self.curr_settings.Capture.session_dir))
        replace_existing = False
        if existing := find_already_imported(files, session_dir):
            answer = self._ask_replace(len(existing), len(files))
            if answer is None:
                return
            replace_existing = answer

        self._importing = True
        self.sessions_changed.emit()
        self.set_button_state(self.import_button, False)
        self.info_log(f"Importing {len(files)} session file(s)...")
        # Its own thread: saving settings waits for the shared pool. Not a daemon, so a close finishes the current file
        threading.Thread(target=self._run_import, args=(files, session_dir, replace_existing),
                         name="Session import").start()

    def _ask_replace(self, num_existing: int, num_files: int) -> Optional[bool]:
        """Ask what to do with files that were already imported

        Returns:
            Optional[bool]: True to replace them, False to skip them, None to cancel the import
        """
        box = QMessageBox(QMessageBox.Icon.Question, "Import Sessions",
                          f"Already imported: {num_existing} of the {num_files} chosen file(s). "
                          "Replace them or skip them?",
                          parent=self.window)
        replace_button = box.addButton("Replace", QMessageBox.ButtonRole.AcceptRole)
        skip_button = box.addButton("Skip", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(skip_button)
        box.exec()
        if box.clickedButton() is replace_button:
            return True
        return False if box.clickedButton() is skip_button else None

    def _run_import(self, files: List[Path], session_dir: Path, replace_existing: bool):
        """Import thread: copy the files, then report back to the UI thread"""
        result = import_sessions(files, session_dir, replace_existing, should_stop=self.window.closing.is_set)
        for name, reason in result.failed.items():
            self.error_log(f"Could not import {name}: {reason}")
        self._import_finished.emit(result)

    def _on_import_finished(self, result: ImportResult):
        """Tell the user how the import went"""
        self._importing = False
        self.sessions_changed.emit()
        if self.window.closing.is_set():
            return
        self.set_button_state(self.import_button, self.is_running)

        box = QMessageBox(QMessageBox.Icon.Warning if result.failed else QMessageBox.Icon.Information,
                          "Import Sessions", str(result), QMessageBox.StandardButton.Close, self.window)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()

    def on_settings_change(self, new_settings: PngSettings) -> bool:
        """Handle changes in settings for the web application

        :param new_settings: New settings

        :return: True if the app needs to be restarted
        """

        diff = self.curr_settings.diff(new_settings, {
            "Network": [
                "server_port",
                "bind_address",
                "broker_xpub_port",
                "broker_router_port",
            ],
            "Display": [
                "refresh_interval",
                "save_viewer_poll_interval_secs",
                "auto_open_dashboard",
            ],
            "Capture": [
                "session_dir",
            ],
            "HTTPS": [],
            "SaveViewer": [],
        })
        self.debug_log(f"{self.DISPLAY_NAME} Settings changed: {diff}")
        self._update_local_url(new_settings)
        return bool(diff)

    def _update_local_url(self, settings: PngSettings):
        """Keep the address that this PC opens the web app at"""
        network = settings.Network
        self.local_url = f"{settings.HTTPS.proto}://{network.local_host}:{network.server_port}"

    def post_start(self):
        """Update buttons after app start"""
        self.set_button_icon(self.start_stop_button, self.get_icon("stop"))
        self.set_button_tooltip(self.start_stop_button, "Stop")
        self.set_button_state(self.start_stop_button, True)
        self.set_button_state(self.open_dashboard_button, True)
        self.set_button_state(self.open_obs_overlay_button, True)
        self.set_button_state(self.import_button, True)

    def post_stop(self):
        """Update buttons after app stop"""
        self.set_button_icon(self.start_stop_button, self.get_icon("start"))
        self.set_button_tooltip(self.start_stop_button, "Start")
        self.set_button_state(self.start_stop_button, True)
        self.set_button_state(self.open_dashboard_button, False)
        self.set_button_state(self.open_obs_overlay_button, False)
        self.set_button_state(self.import_button, False)

    def start_stop_callback(self):
        """Start or stop the web application."""
        # disable the button. enable in post_start/post_stop
        self.set_button_state(self.start_stop_button, False)
        self.set_button_state(self.open_dashboard_button, False)
        self.set_button_state(self.open_obs_overlay_button, False)
        self.set_button_state(self.import_button, False)
        try:
            # Call the start_stop method
            self.start_stop("Button pressed")
        except Exception as e: # pylint: disable=broad-exception-caught
            # Log the error or handle it as needed
            self.debug_log(f"{self.DISPLAY_NAME}:Error during start/stop: {e}")
            # If no exception, it will be handled in post_start/post_stop
            self.set_button_state(self.start_stop_button, True)
