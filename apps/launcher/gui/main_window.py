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
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pydantic import ValidationError
from PySide6.QtCore import (QEvent, QMetaObject, QObject, QSize, Qt,
                            QThreadPool, QTimer, Signal)
from PySide6.QtGui import QCloseEvent, QColor, QFont, QIcon
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QSplitter, QToolTip,
                               QVBoxLayout, QWidget)

from apps.launcher.announcements import (Announcement, AnnouncementAction,
                                         get_unseen_announcements)
from apps.launcher.logger import get_rotating_logger
from apps.launcher.session_import import get_import_dir
from apps.launcher.subsystems import (BackendAppMgr, BrokerAppMgr, HudAppMgr,
                                      McpAppMgr, PngAppMgrBase,
                                      PngAppMgrConfig, WebAppMgr)
from lib.assets_loader import load_fonts, load_icon
from lib.config import (LauncherSettings, PngSettings, load_config_from_json,
                        save_config_to_json)
from lib.debug_bundle import BundleEntry
from lib.file_path import get_app_base_dir, resolve_user_file
from meta.meta import APP_NAME

from ..perf_db import get_db_path, save_session_stats
from .announcement_line import AnnouncementLine
from .changelog_window import ChangelogWindow
from .close_prompt import ClosePrompt
from .console import ConsoleWidget, LogSignals
from .settings import SettingsWindow
from .settings.toggle_switch import ToggleSwitchWidget
from .simple_view import SimpleView
from .subsys_row import SubsystemCard
from .support_bundle_dialog import SupportBundleDialog
from .tasks import SettingsChangeTask, StopSubsystemTask, UpdateCheckTask

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# Child log levels that are written to the log file but never shown in the console widget.
# See lib/logger.py - SILENT and SILENT_WARNING are always emitted, SILENT_DEBUG only in debug mode.
_CONSOLE_SUPPRESSED_LEVELS = frozenset({"SILENT", "SILENT_DEBUG", "SILENT_WARNING"})

# In debug mode a silent level is promoted to its standard counterpart, so it reaches the console
# and reads normally in the log file. SILENT_DEBUG is deliberately absent - it stays file-only even
# in debug mode.
_DEBUG_MODE_LEVEL_PROMOTIONS = {
    "SILENT": "INFO",
    "SILENT_WARNING": "WARNING",
}

_SIMPLE_WIDTH = 820
_MAX_TITLE_WIDTH = 325
_NUM_BLINKS = 4
_BLINK_MS = 400
_ADVANCED_SIZE = QSize(1000, 700)   # The smallest
_MAX_SIZE = 16777215                # Qt's own limit, which means no limit

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class StableTooltipController(QObject):
    """
    Fully deterministic tooltip handling.
    Survives enable/disable, hover churn, and dynamic text updates.
    """

    def eventFilter(self, obj, event):
        if not obj.isEnabled():
            QToolTip.hideText()
            return False

        if event.type() in (QEvent.Enter, QEvent.HoverEnter):
            text = obj.property("_stable_tooltip")
            if text:
                QToolTip.showText(
                    obj.mapToGlobal(obj.rect().bottomRight()),
                    text,
                    obj
                )

        elif event.type() in (QEvent.Leave, QEvent.HoverLeave):
            QToolTip.hideText()

        elif event.type() == QEvent.ToolTip:
            # Prevent Qt from doing anything implicit
            return True

        return False

class _ModeToggle(ToggleSwitchWidget):
    """A smaller, quieter switch for the header."""

    _WIDTH = 36
    _HEIGHT = 20
    _RADIUS = 10
    _KNOB_MARGIN = 4
    _COLOR_KNOB = QColor("#d4d4d4")

class PngLauncherWindow(QMainWindow):
    """Main launcher window"""

    update_data = Signal(object)
    show_error_signal = Signal(str, str)
    show_success_signal = Signal(str, str)

    BUTTON_STYLESHEET = """
        QPushButton {
            background-color: #3e3e3e;
            border: 1px solid #4e4e4e;
            border-radius: 6px;
            padding: 0px;
        }
        QPushButton:hover {
            background-color: #0e639c;
            border: 1px solid #1177bb;
        }
        QPushButton:pressed {
            background-color: #0d5689;
        }
        QPushButton:disabled {
            background-color: #2d2d2d;
            border-color: #2d2d2d;
            opacity: 0.4;
        }
        QToolTip {
            font-family: 'Roboto';
            font-size: 10pt;
            color: white;
            background-color: #202020;
            border: 1px solid #444;
            padding: 3px;
        }
    """
    UPDATE_BLINK_STYLESHEET = """
        QPushButton#updates_btn {
            background-color: #d64a4a;
            border: 1px solid #aa0000;
            border-radius: 6px;
            padding: 0px;
        }
    """

    def __init__(self,
                 ver_str: str,
                 config_file: Optional[str],
                 logo_path: str,
                 debug_mode: bool,
                 replay_mode: bool,
                 integration_test_mode: bool,
                 coverage_enabled: bool,
                 no_heartbeat_stop: bool = False):

        self.app = QApplication(sys.argv)
        super().__init__()
        self.app.setStyleSheet("""
            QToolTip {
                font-family: 'Tahoma';
                font-size: 11pt;
                color: #ffffff;
                background-color: #202020;
                border: 1px solid #444444;
                padding: 4px;
            }
        """)

        # Log colors
        self.log_colors = {
            'INFO': '#4ec9b0',      # Teal
            'SILENT': '#4ec9b0',    # Teal, as INFO
            'DEBUG': '#808080',     # Gray
            'WARNING': '#d7ba7d',   # Yellow
            'ERROR': '#f48771',     # Red
            'CHILD': '#569cd6'      # Blue
        }

        self.ver_str = ver_str
        self.debug_mode = debug_mode
        self._last_open_dir: Optional[str] = str(get_app_base_dir())
        self.closing = threading.Event()    # Set once the launcher starts to shut down
        self._close_confirmed = False       # The user was asked, or there is nobody to ask
        self._close_unattended = False      # request_shutdown() was called
        self._start_time = time.time()

        self.console = None

        # Setup logging
        try:
            self.logger, self.log_file_path = get_rotating_logger(debug_mode=self.debug_mode)
        except PermissionError:
            box = QMessageBox(
                QMessageBox.Icon.Critical,
                APP_NAME + " - " + self.ver_str,
                f"{APP_NAME} cannot write its files here and cannot start.\n\n"
                "This usually happens when the app is launched from a Start Menu shortcut, "
                "where it has no write permission.\n\n"
                f"Please run {APP_NAME} directly from a dedicated folder instead.\n\n"
                "(Create a folder, place the exe in it, and run it from there.)",
            )
            box.setWindowIcon(QIcon(logo_path))
            box.exec()
            sys.exit(1)
        self.log_signals = LogSignals()
        self.log_signals.log_message.connect(self._write_log)
        self.subsystems_short_names = set()

        self.init_icons()
        load_fonts(debug_log_printer=self.debug_log, error_log_printer=self.error_log)
        self.logo_path = logo_path
        self.setWindowIcon(QIcon(self.logo_path))
        self.integration_test_mode = integration_test_mode
        self.logger.debug("Starting with config file %s", config_file)
        self.config_file_path = resolve_user_file(config_file if config_file else "png_config.json")
        # Checked before loading, which creates the file
        self.is_new_user = not Path(self.config_file_path).exists()
        self.settings: PngSettings = load_config_from_json(self.config_file_path, logger=self.logger)
        if self.is_new_user:
            # Everything is new to them
            self.settings = self._with_seen_announcements(Announcement.get_all_ids())
            self.save_settings_to_disk(self.settings)

        # Update button blink timer
        self.update_blink_timer = QTimer(self)
        self.update_blink_timer.setInterval(2000)
        self.update_blink_timer.timeout.connect(self._toggle_update_button_blink)
        self._update_blink_state = False
        self.update_data.connect(self.on_update_data)
        self.newer_versions: List[Dict[str, Any]] = []

        # Common args
        args = [
            "--config-file", self.config_file_path,
        ]

        common_cfg = PngAppMgrConfig(
            window=self,
            settings=self.settings,
            args=args,
            debug_mode=debug_mode,
            coverage_enabled=coverage_enabled,
            integration_test_mode=integration_test_mode,
            no_heartbeat_stop=no_heartbeat_stop
        )

        self.backend_mgr = BackendAppMgr(common_cfg, replay_server=replay_mode)
        self.web_mgr = WebAppMgr(common_cfg)
        self.hud_mgr = HudAppMgr(common_cfg)
        self.broker_mgr = BrokerAppMgr(common_cfg)
        self.subsystems: List[PngAppMgrBase] = [
            self.backend_mgr,
            self.web_mgr,
            self.hud_mgr,
            self.broker_mgr,
            McpAppMgr(common_cfg)
        ]
        for subsystem in self.subsystems:
            assert subsystem.SHORT_NAME
            assert subsystem.SHORT_NAME not in self.subsystems_short_names
            self.subsystems_short_names.add(subsystem.SHORT_NAME)
            subsystem.crashed.connect(self._on_subsystem_crashed)

        self.show_success_signal.connect(self._show_success_safe)
        self.show_error_signal.connect(self._show_error_safe)

        self._tooltip_filter = StableTooltipController()
        self.setup_ui()
        self.close_prompt = ClosePrompt(self)
        # Windows is logging off or shutting down. It would not wait for an answer
        self.app.commitDataRequest.connect(lambda _session: self.request_shutdown())

    def _load_icon(self, relative_path: Path) -> QIcon:
        """
        Load an icon that works in both dev and PyInstaller builds.

        Args:
            relative_path: Path to the icon file, relative to the project root or build bundle.

        Returns:
            QIcon: The loaded icon, or an empty QIcon if loading fails.
        """
        return load_icon(relative_path, self.debug_log, self.error_log)

    def init_icons(self):
        """Init the dict of icons"""
        icons_path_base = Path("assets") / "launcher-icons"
        self.icons: Dict[str, QIcon] = {
            "arrow-down" : self._load_icon(icons_path_base / "arrow-down.svg"),
            "arrow-up" : self._load_icon(icons_path_base / "arrow-up.svg"),
            "arrows-collapse" : self._load_icon(icons_path_base / "arrows-collapse.svg"),
            "arrows-expand" : self._load_icon(icons_path_base / "arrows-expand.svg"),
            "bug" : self._load_icon(icons_path_base / "bug.svg"),
            "caret-right" : self._load_icon(icons_path_base / "caret-right.svg"),
            "caret-down" : self._load_icon(icons_path_base / "caret-down.svg"),
            "dashboard" : self._load_icon(icons_path_base / "dashboard.svg"),
            "discord" : self._load_icon(icons_path_base / "discord.svg"),
            "download" : self._load_icon(icons_path_base / "download.svg"),
            "github" : self._load_icon(icons_path_base / "github.svg"),
            "lock" : self._load_icon(icons_path_base / "lock.svg"),
            "public-only" : self._load_icon(icons_path_base / "public-only.svg"),
            "mfd-interact": self._load_icon(icons_path_base / "mfd-interact.svg"),
            "next-page" : self._load_icon(icons_path_base / "next-page.svg"),
            "prev-page" : self._load_icon(icons_path_base / "prev-page.svg"),
            "reset" : self._load_icon(icons_path_base / "reset.svg"),
            "save" : self._load_icon(icons_path_base / "save.svg"),
            "settings" : self._load_icon(icons_path_base / "settings.svg"),
            "show-hide" : self._load_icon(icons_path_base / "show-hide.svg"),
            "start" : self._load_icon(icons_path_base / "start.svg"),
            "stop" : self._load_icon(icons_path_base / "stop.svg"),
            "twitch" : self._load_icon(icons_path_base / "twitch.svg"),
            "unlock" : self._load_icon(icons_path_base / "unlock.svg"),
            "updates" : self._load_icon(icons_path_base / "updates.svg"),
            "website" : self._load_icon(icons_path_base / "website.svg"),
            "overlay-preview": self._load_icon(Path("assets") / "overlay-preview-icon.svg"),
            "check"          : self._load_icon(icons_path_base / "check.svg"),
            "copy"           : self._load_icon(icons_path_base / "copy.svg"),
            "open-page"      : self._load_icon(icons_path_base / "open-page.svg"),
            "qr-code"        : self._load_icon(icons_path_base / "qr-code.svg"),
            "close"          : self._load_icon(icons_path_base / "close-icon.svg"),
            "import"         : self._load_icon(icons_path_base / "import.svg"),
        }

    def get_icon(self, key: str) -> Optional[QIcon]:
        """Get icon by key"""
        return self.icons.get(key)

    def setup_ui(self):
        """Setup the main UI"""
        self.setWindowTitle(f"{APP_NAME} {self.ver_str}")
        self.thread_pool = QThreadPool.globalInstance()

        # Clean dark theme
        self.setStyleSheet("""
            QMainWindow {
                background-color: #252526;
            }
            QWidget {
                background-color: #252526;
                color: #d4d4d4;
            }
            QLabel {
                color: #d4d4d4;
            }
        """)

        # Central widget
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)

        # Top bar with app info and global buttons
        top_bar_layout = QHBoxLayout()

        # Left side - App icon, name, and version
        app_info_layout = QHBoxLayout()
        app_info_layout.setSpacing(8)

        # App icon
        app_icon_label = QLabel()
        app_icon_label.setPixmap(QIcon(self.logo_path).pixmap(32, 32))
        app_icon_label.setFixedSize(32, 32)
        app_info_layout.addWidget(app_icon_label)

        # App name and version
        title = f"{APP_NAME} - {self.ver_str}"
        app_title_label = QLabel()
        app_title_label.setFont(QFont("Formula1", 11, QFont.Weight.Bold))
        app_title_label.setStyleSheet("color: #d4d4d4; background-color: transparent;")
        # Only a dev build's version is long enough to be cut, as it holds the branch name
        app_title_label.setText(app_title_label.fontMetrics().elidedText(
            title, Qt.TextElideMode.ElideRight, _MAX_TITLE_WIDTH))
        app_title_label.setToolTip(title)
        app_info_layout.addWidget(app_title_label)

        top_bar_layout.addLayout(app_info_layout)
        top_bar_layout.addStretch()

        self.mode_frame = QFrame(objectName="mode_frame")
        mode_layout = QHBoxLayout(self.mode_frame)
        mode_layout.setContentsMargins(8, 4, 8, 4)
        mode_label = QLabel("Advanced mode")
        mode_label.setStyleSheet("font-family: 'Formula1'; font-size: 14px; color: #a0a0a0;")
        mode_layout.addWidget(mode_label)
        self.advanced_toggle = _ModeToggle()
        self.advanced_toggle.toggled.connect(self._on_advanced_toggled)
        mode_layout.addWidget(self.advanced_toggle)
        self._highlight_mode_toggle(False)
        top_bar_layout.addWidget(self.mode_frame)
        top_bar_layout.addSpacing(2)

        # Right side - Global buttons
        global_buttons_widget = QWidget()
        global_buttons_layout = QHBoxLayout(global_buttons_widget)
        global_buttons_layout.setContentsMargins(0, 0, 0, 0)
        global_buttons_layout.setSpacing(6)

        # Settings button
        self.settings_btn = self.build_button(self.get_icon("settings"), self.on_settings_clicked, "Settings")
        global_buttons_layout.addWidget(self.settings_btn)

        # Support bundle button
        self.support_btn = self.build_button(self.get_icon("bug"), self.on_support_clicked, "Support bundle")
        global_buttons_layout.addWidget(self.support_btn)

        # Discord button
        self.discord_btn = self.build_button(self.get_icon("discord"), self.on_discord_clicked, "Join Discord")
        global_buttons_layout.addWidget(self.discord_btn)

        # Website button
        self.website_btn = self.build_button(self.get_icon("website"), self.on_website_clicked, "Tips n' Tricks")
        global_buttons_layout.addWidget(self.website_btn)

        # Updates button
        self.updates_btn = self.build_button(self.get_icon("updates"), self.on_updates_clicked,
                                             "What's New")
        self.updates_btn.setObjectName("updates_btn")
        global_buttons_layout.addWidget(self.updates_btn)

        # Download button
        self.download_btn = self.build_button(self.get_icon("download"), self.on_download_clicked,
                                              "Download Latest Releases")
        global_buttons_layout.addWidget(self.download_btn)

        # Github button
        self.github_btn = self.build_button(self.get_icon("github"), self.on_github_clicked, "Github Repository")
        global_buttons_layout.addWidget(self.github_btn)

        self.simple_view = SimpleView(self, self.broker_mgr, self.backend_mgr, self.web_mgr, self.hud_mgr)
        simple_buttons_widget = QWidget()
        simple_buttons_layout = QHBoxLayout(simple_buttons_widget)
        simple_buttons_layout.setContentsMargins(0, 0, 0, 0)
        simple_buttons_layout.setSpacing(8)
        simple_buttons_layout.addWidget(self.simple_view.settings_button)
        simple_buttons_layout.addWidget(self.simple_view.help_button)

        top_bar_layout.addWidget(simple_buttons_widget)
        top_bar_layout.addWidget(global_buttons_widget)
        main_layout.addLayout(top_bar_layout)

        self.announcements = get_unseen_announcements(self.settings.Launcher.Announcements.seen)
        self._num_announcements = len(self.announcements)
        self.announcement_line = AnnouncementLine()
        self.announcement_line.show_me_clicked.connect(self._on_show_announcement)
        self.announcement_line.got_it_clicked.connect(lambda: self._dismiss_announcements(1))
        self.announcement_line.dismiss_all_clicked.connect(
            lambda: self._dismiss_announcements(len(self.announcements)))
        main_layout.addWidget(self.announcement_line)
        self.simple_view.banner_changed.connect(self._refresh_announcement)
        self._refresh_announcement()

        # Create console first
        self.console = ConsoleWidget()

        # Splitter for subsystems and console
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setStyleSheet("""
            QSplitter::handle {
                background-color: #3e3e3e;
                height: 2px;
            }
        """)

        # Subsystems area
        subsystems_widget = self.create_subsystems_area()
        splitter.addWidget(subsystems_widget)

        # Console area
        console_widget = self.create_console_area()
        splitter.addWidget(console_widget)

        # Set initial sizes (25% subsystems, 75% console)
        splitter.setSizes([200, 600])

        main_layout.addWidget(self.simple_view)
        main_layout.addWidget(splitter)

        # Not stacked widgets: those are as big as their biggest page, and the simple view is the smaller one
        self._simple_widgets = (simple_buttons_widget, self.simple_view)
        self._advanced_widgets = (global_buttons_widget, splitter)
        self._advanced_size = _ADVANCED_SIZE
        self._advanced_maximized = False
        central_widget.installEventFilter(self)
        # Debugging needs the console. The saved choice is left alone
        self._show_mode(advanced=self.debug_mode or self.settings.Launcher.advanced_mode)

        # Initial log
        self.info_log(f"{APP_NAME} {self.ver_str} started")

        # Check for updates in parallel (no-op in dev/beta mode)
        if self.ver_str != "dev" and "beta" not in self.ver_str:
            self.thread_pool.start(UpdateCheckTask(self, self.ver_str))

    def _show_mode(self, advanced: bool):
        """Show the simple view or the advanced one, each at its own size. Both keep updating while hidden"""
        self.advanced_toggle.setChecked(advanced)
        # Hide first, so that the window never has to fit both
        for widget in self._simple_widgets if advanced else self._advanced_widgets:
            widget.hide()
        for widget in self._advanced_widgets if advanced else self._simple_widgets:
            widget.show()

        margin = 10 if advanced else 18
        layout = self.centralWidget().layout()
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(10 if advanced else 14)
        if advanced:
            self.setMaximumSize(_MAX_SIZE, _MAX_SIZE)
            self.setMinimumSize(_ADVANCED_SIZE)
            self.resize(self._advanced_size)
            if self._advanced_maximized:
                self.showMaximized()
        else:
            self._fit_simple_view()

    def _fit_simple_view(self):
        """Make the window exactly as big as the simple view"""
        self.setFixedSize(_SIMPLE_WIDTH, self.centralWidget().layout().totalHeightForWidth(_SIMPLE_WIDTH))

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Keep the window fitted when the simple view's content changes, such as a longer banner"""
        if event.type() == QEvent.Type.LayoutRequest and not self.advanced_toggle.isChecked():
            self._fit_simple_view()
        return super().eventFilter(obj, event)

    def _on_advanced_toggled(self, advanced: bool):
        """Switch modes and remember the choice"""
        if not advanced:
            self._advanced_maximized = self.isMaximized()
            self._advanced_size = self.normalGeometry().size()
            if self._advanced_maximized:
                self.showNormal()
        self._show_mode(advanced)
        self._move_onto_screen()
        self.save_launcher_settings(self.settings.Launcher.model_copy(update={"advanced_mode": advanced}))

    def _refresh_announcement(self):
        """Show the next announcement, if there is one and the user has time for it"""
        if self.announcements:
            self.announcement_line.set_announcement(
                self.announcements[0], self._num_announcements - len(self.announcements) + 1, self._num_announcements)
        self.announcement_line.setVisible(bool(self.announcements) and self.simple_view.is_quiet)

    def _dismiss_announcements(self, count: int):
        """Remember the first ones left as seen, and go on to the one after them"""
        dismissed = self.announcements[:count]
        self.announcements = self.announcements[count:]
        self._refresh_announcement()
        seen = self.settings.Launcher.Announcements.seen
        self.save_launcher_settings(self._with_seen_announcements(
            [*seen, *(announcement.id for announcement in dismissed)]).Launcher)

    def _on_show_announcement(self):
        """Point at what the announcement is about. It stays, so that the user can read on"""
        action = self.announcements[0].action
        if action is AnnouncementAction.HIGHLIGHT_ADVANCED_TOGGLE:
            for blink in range(_NUM_BLINKS):
                QTimer.singleShot(2 * blink * _BLINK_MS, lambda: self._highlight_mode_toggle(True))
                QTimer.singleShot((2 * blink + 1) * _BLINK_MS, lambda: self._highlight_mode_toggle(False))
        elif action is AnnouncementAction.OPEN_LAP_ANALYZER_SETTINGS:
            self.open_settings("LapAnalyzer")

    def _with_seen_announcements(self, seen: List[str]) -> PngSettings:
        """A copy of the settings with these announcement ids as seen"""
        launcher = self.settings.Launcher
        announcements = launcher.Announcements.model_copy(update={"seen": seen})
        return self.settings.model_copy(update={
            "Launcher": launcher.model_copy(update={"Announcements": announcements})})

    def _highlight_mode_toggle(self, highlighted: bool):
        """Draw a frame around the Advanced mode toggle"""
        # Always a border, or the header would move
        colour = "#4ec9b0" if highlighted else "transparent"
        self.mode_frame.setStyleSheet(f"QFrame#mode_frame {{ border: 2px solid {colour}; border-radius: 8px; }}")

    def _move_onto_screen(self):
        """Advanced mode is bigger, so near a screen edge it would open partly outside"""
        if self.isMaximized():
            return
        frame, screen = self.frameGeometry(), self.screen().availableGeometry()
        self.move(max(screen.left(), min(frame.left(), screen.right() - frame.width())),
                  max(screen.top(), min(frame.top(), screen.bottom() - frame.height())))

    def create_subsystems_area(self) -> QWidget:
        """Create the subsystems display area with grid layout"""
        container = QWidget()
        container.setStyleSheet("background-color: #252526;")

        layout = QVBoxLayout()
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Header
        header_label = QLabel("Subsystems")
        header_label.setFont(QFont("Formula1", 12, QFont.Weight.Bold))
        header_label.setStyleSheet("color: #d4d4d4; background-color: transparent;")
        layout.addWidget(header_label)

        # Grid layout for cards
        grid_layout = QGridLayout()
        grid_layout.setSpacing(12)
        grid_layout.setContentsMargins(0, 0, 0, 0)

        # Number of subsystems per row
        NUM_SUBSYS_PER_ROW = 2

        # Add subsystem cards in a grid
        rendered_subsystems_count = 0
        for subsystem in self.subsystems:
            if not subsystem.SHOULD_DISPLAY:
                continue
            row = rendered_subsystems_count // NUM_SUBSYS_PER_ROW
            col = rendered_subsystems_count % NUM_SUBSYS_PER_ROW
            card = SubsystemCard(subsystem)
            grid_layout.addWidget(card, row, col)
            rendered_subsystems_count += 1

        layout.addLayout(grid_layout)
        layout.addStretch()

        container.setLayout(layout)
        return container

    def create_console_area(self) -> QWidget:
        """Create the console area"""
        container = QWidget()
        container.setStyleSheet("background-color: #252526;")

        layout = QVBoxLayout()
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # Header with clear button
        header_layout = QHBoxLayout()

        console_label = QLabel("Console Log")
        console_label.setFont(QFont("Formula1", 12, QFont.Weight.Bold))
        console_label.setStyleSheet("color: #d4d4d4; background-color: transparent;")
        header_layout.addWidget(console_label)

        header_layout.addStretch()

        clear_btn = QPushButton("Clear")
        clear_btn.setFixedHeight(28)
        clear_btn.setStyleSheet("""
            QPushButton {
                background-color: #2d2d2d;
                color: #d4d4d4;
                border: 1px solid #3e3e3e;
                border-radius: 4px;
                padding: 4px 16px;
                font-size: 10px;
            }
            QPushButton:hover {
                background-color: #3e3e3e;
                border: 1px solid #0e639c;
            }
            QPushButton:pressed {
                background-color: #1e1e1e;
            }
        """)
        clear_btn.clicked.connect(self.console.clear)
        header_layout.addWidget(clear_btn)

        layout.addLayout(header_layout)

        # Console widget
        layout.addWidget(self.console)

        container.setLayout(layout)
        return container

    def auto_start_subsystems(self):
        """Auto-start subsystems marked for auto-start"""
        # Ensure the sessions folder exists before any subsystem starts. Several
        # subsystems use it; creating it now avoids coupling/races where the first
        # producer to run owns creation.
        self._create_session_dirs(self.settings)

        for subsystem in self.subsystems:
            if subsystem.get_start_by_default():
                self.debug_log(f"Auto-starting {subsystem.DISPLAY_NAME}...")
                subsystem.start("Initial auto-start")

    def _create_session_dirs(self, settings: PngSettings):
        """Create the sessions folder and its import folder. A failure is logged, not raised"""
        import_dir = get_import_dir(Path(resolve_user_file(settings.Capture.session_dir)))
        try:
            import_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            # E.g. the folder is on an unplugged drive. The rest of the app still works
            self.error_log(f"Cannot create the sessions folder {import_dir.parent}: {e}")

    def format_log_message_colored_self(self, timestamp: str, message: str, level: str) -> str:
        """Format log message with color coding"""
        color = self.log_colors[level]
        formatted = f'<span style="color: #666;">[{timestamp}]</span> '
        formatted += f'<span style="color: {color}; font-weight: bold;">[{level}]</span> '
        formatted += f'<span style="color: #d4d4d4;">{message}</span>'
        return formatted

    def format_log_message_plain_self(self, timestamp: str, message: str, level: str) -> str:
        """Format log message"""
        return f'[{timestamp}] [{level}] {message}'

    def format_log_unknown_message_colored_child(self, timestamp: str, message: str, src: str) -> str:
        """Format unknown log message with color coding"""
        src_color = '#4ec9b0'
        level_color = self.log_colors['INFO']

        # Convert \n --> <br>
        safe_message = message.replace("\n", "<br>")
        # Wrap message to preserve indentation, spaces, tabs
        safe_message = f'<span style="white-space: pre;">{safe_message}</span>'

        return (
            f'<span style="color: #666;">[{timestamp}]</span> '
            f'<span style="color: {src_color}; font-weight: bold;">[{src}]</span> '
            f'<span style="color: {level_color};">[UNKNOWN]</span> '
            f'<span style="color: #d4d4d4;">{safe_message}</span>'
        )

    def format_log_message_colored_child(self,
                                        timestamp: str,
                                        message: str,
                                        level: str,
                                        src: str) -> str:
        """Format log message with color coding"""
        src_color = '#4ec9b0'
        level_color = self.log_colors[level]

        # Convert \n --> <br>
        safe_message = message.replace("\n", "<br>")
        # Wrap message to preserve indentation, spaces, tabs
        safe_message = f'<span style="white-space: pre;">{safe_message}</span>'

        return (
            f'<span style="color: #666;">[{timestamp}]</span> '
            f'<span style="color: {src_color}; font-weight: bold;">[{src}]</span> '
            f'<span style="color: {level_color};">[{level}]</span> '
            f'<span style="color: #d4d4d4;">{safe_message}</span>'
        )

    def format_log_message_plain_child(self,
                                        timestamp: str,
                                        message: str,
                                        level: str,
                                        filename: str,
                                        lineno: int,
                                        src: str) -> str:
        """Format log message"""
        return f'[{timestamp}] [{src}] [{level}] [{filename}:{lineno}] {message}'

    def format_log_unknown_message_plain_child(self,
                                        timestamp: str,
                                        message: str,
                                        src: str) -> str:
        """Format log message"""
        return f'[{timestamp}] [{src}] [UNKNOWN] {message}'

    def info_log(self, message: str, src: str = ''):
        """Thread-safe info logging"""
        self.log_signals.log_message.emit(message, 'INFO', src)

    def debug_log(self, message: str):
        """Thread-safe debug logging"""
        if not self.debug_mode:
            return
        self.log_signals.log_message.emit(message, 'DEBUG', '')

    def silent_log(self, message: str):
        """Thread-safe logging to the log file only. In debug mode it also reaches the console, as INFO"""
        self.log_signals.log_message.emit(message, 'INFO' if self.debug_mode else 'SILENT', '')

    def warning_log(self, message: str):
        """Thread-safe warning logging"""
        self.log_signals.log_message.emit(message, 'WARNING', '')

    def error_log(self, message: str):
        """Thread-safe error logging"""
        self.log_signals.log_message.emit(message, 'ERROR', '')

    def _write_log(self, message: str, level: str, src: str):
        """Write log to console and file"""

        if src:
            self._write_log_child(message, src)
        else:
            self._write_log_self(message, level)

    def _write_log_child(self, message: str, src: str):
        """Write log to console and file. These log messages are from child processes"""

        try:
            obj = json.loads(message)
            timestamp = obj['time']
            level = obj['level']
            filename = obj['filename']
            lineno = obj['lineno']
            text = obj['message']
            stack = obj.get("stack")

            # In debug mode, promote the silent levels to their standard counterparts. SILENT_DEBUG
            # is deliberately left alone - it is file-only even in debug mode
            if self.debug_mode:
                level = _DEBUG_MODE_LEVEL_PROMOTIONS.get(level, level)

            # ---------------- FILE MESSAGE (always written) ----------------

            if stack:
                file_text = f"{text}\n{stack}"
            else:
                file_text = text

            log_msg = self.format_log_message_plain_child(
                timestamp, file_text, level, filename, lineno, src
            )

            # ---------------- CONSOLE MESSAGE (skip if silent) ----------------

            console_msg = None
            if level not in _CONSOLE_SUPPRESSED_LEVELS:
                if stack:
                    console_text = f"{text} (stack trace written to log file)"
                else:
                    console_text = text

                console_msg = self.format_log_message_colored_child(
                    timestamp, console_text, level, src
                )

        except (json.JSONDecodeError, KeyError):
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

            # Unknown messages always go everywhere
            console_msg = self.format_log_unknown_message_colored_child(
                timestamp, message, src
            )
            log_msg = self.format_log_unknown_message_plain_child(
                timestamp, message, src
            )

        # ---------------- WRITE OUTPUT ----------------

        # Console (only if not silent)
        if self.console and console_msg is not None:
            self.console.append_log(console_msg)

        # File (always)
        self.logger.info(log_msg)

    def _write_log_self(self, message: str, level: str):
        """Write log to console and file. These log messages are from the launcher process"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
        console_msg = self.format_log_message_colored_self(timestamp, message, level)
        log_msg = self.format_log_message_plain_self(timestamp, message, level)

        # Write to console widget
        if self.console and level not in _CONSOLE_SUPPRESSED_LEVELS:
            self.console.append_log(console_msg)

        # Map levels to logger methods
        log_map = {
            "DEBUG": self.logger.debug,
            "INFO": self.logger.info,
            "SILENT": self.logger.info,
            "WARNING": self.logger.warning,
            "ERROR": self.logger.error,
        }

        # Get the appropriate log function (fallback = info)
        log_func = log_map[level]

        # Write to rotating file logger
        log_func(log_msg)

    def _ask_before_closing(self):
        """Close the launcher, unless the user decides otherwise because of unsaved data"""
        if self.close_prompt.is_open:
            return
        if self.close_prompt.confirm_close():
            self._close_confirmed = True
            self.close()

    def closeEvent(self, event: QCloseEvent):
        """Stop the subsystems and close. Closes only once _ask_before_closing() allowed it"""
        if not self._close_confirmed:
            event.ignore()
            # Not from in here: Qt drops a request_shutdown() that arrives while a close event is being handled
            QTimer.singleShot(0, self._ask_before_closing)
            return

        self.info_log("Shutting down launcher...")
        self.closing.set()
        self.close_prompt.abort()
        self.close_prompt.dialog.show_message("Shutting down ...")
        self.process_events()
        if self._close_unattended:
            self.close_prompt.log_blockers()

        for subsystem in self.subsystems:
            self.info_log(f"Shutting down {APP_NAME} {self.ver_str} - Stopping subsystem {subsystem.DISPLAY_NAME}...")
            task = StopSubsystemTask(subsystem, "Launcher shutting down")
            self.thread_pool.start(task)

        MAX_TIME_MS = 10000
        elapsed = 0
        INTERVAL = 100
        forced_shutdown = False

        while not self.thread_pool.waitForDone(INTERVAL):
            # kick the event loop to keep the app responsive
            self.process_events()
            elapsed += INTERVAL

            if elapsed >= MAX_TIME_MS:
                self.error_log("Shutdown timeout - continuing forcefully.")
                forced_shutdown = True
                break

        stats = {
            **{subsystem.DISPLAY_NAME: subsystem.get_stats() for subsystem in self.subsystems},
            "uptime_seconds": round(time.time() - self._start_time, 3),
            "version": self.ver_str,
        }
        try:
            save_session_stats(get_app_base_dir(), stats)
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.error_log(f"Failed to save perf stats to DB: {e}")
        self.info_log(f"{APP_NAME} {self.ver_str} shutdown complete (forced={forced_shutdown}).")
        event.accept()

    def run(self):
        """Run the application"""
        self.auto_start_subsystems()
        self.show()
        sys.exit(self.app.exec())

    def process_events(self):
        """Process pending events in the application's event loop"""
        self.app.processEvents()


    def _rearm_hover(self, widget: QWidget):
        """
        Force Qt to re-evaluate hover state.
        Required for stable tooltips when widgets are
        enabled/disabled or tooltip text changes while hovered.
        """
        if widget.underMouse():
            widget.setAttribute(Qt.WA_UnderMouse, False)
            widget.setAttribute(Qt.WA_UnderMouse, True)

    def build_button(
        self,
        icon: QIcon,
        callback: Callable[[], None],
        tooltip: str
    ) -> QPushButton:
        """Build a QPushButton with a stable tooltip."""
        assert icon and not icon.isNull(), f"Failed to load icon: {icon}"

        btn = QPushButton()

        # Required for reliable tooltip delivery
        btn.setAttribute(Qt.WA_Hover, True)
        btn.setMouseTracking(True)

        btn.setIcon(icon)
        btn.setIconSize(QSize(20, 20))
        btn.setFixedSize(32, 32)
        btn.setStyleSheet(self.BUTTON_STYLESHEET)

        btn.clicked.connect(callback)

        # Canonical tooltip storage
        btn.setProperty("_stable_tooltip", tooltip)
        btn.setToolTip(tooltip)
        btn.installEventFilter(self._tooltip_filter)
        return btn

    def set_button_tooltip(self, button: QPushButton, tooltip: str):
        button.setProperty("_stable_tooltip", tooltip)

        if button.underMouse() and button.isEnabled():
            QToolTip.showText(
                button.mapToGlobal(button.rect().bottomRight()),
                tooltip,
                button
            )

    def set_button_state(self, button: QPushButton, enabled: bool):
        button.setEnabled(enabled)

        if not enabled:
            QToolTip.hideText()
        elif button.underMouse():
            tooltip = button.property("_stable_tooltip")
            if tooltip:
                QToolTip.showText(
                    button.mapToGlobal(button.rect().bottomRight()),
                    tooltip,
                    button
                )

    def set_button_icon(self, button: QPushButton, icon: QIcon):
        """Set icon on a QPushButton."""
        button.setIcon(icon)

    def show_success(self, title: str, message: str):
        """Display a success/info message box."""
        self.show_success_signal.emit(title, message)

    def show_error(self, title: str, message: str):
        """Display an error message box."""
        self.show_error_signal.emit(title, message)

    def select_file(self, title="Select File", file_filter="All Files (*.*)"):
        """Open a file dialog and return path or None."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            title,
            self._last_open_dir,
            file_filter
        )
        if file_path:
            self._last_open_dir = str(Path(file_path).parent)
            return file_path
        return None

    def select_files(self, title: str, file_filter: str) -> List[str]:
        """Open a file dialog that takes several files and return their paths. Empty if cancelled."""
        file_paths, _ = QFileDialog.getOpenFileNames(self, title, self._last_open_dir, file_filter)
        if file_paths:
            self._last_open_dir = str(Path(file_paths[0]).parent)
        return file_paths

    def on_settings_clicked(self):
        """Handle settings button click"""
        self.open_settings()

    def open_settings(self, settings_path: Optional[str] = None):
        """Open the Settings window

        Args:
            settings_path: A section ("Network") or field ("Network.telemetry_port") to open it at
        """
        if not self.hud_mgr.lock_before("opening Settings"):
            return

        dialog = SettingsWindow(self, self.settings, self.icons, self.on_settings_changed)
        if settings_path:
            dialog.show_setting(settings_path)
        dialog.exec()

    def set_overlays_enabled(self, enabled: bool):
        """Turn the overlays on or off, as Settings would. Nothing changes if the user cancels or none is selected"""
        if not self.hud_mgr.lock_before("turning them off"):
            return
        new_settings = self.settings.model_dump()
        new_settings["HUD"]["enabled"] = enabled
        try:
            validated_settings = PngSettings.model_validate(new_settings)
        except ValidationError:
            self.show_error("In-game overlays", "No overlay is selected. Select at least one in Settings > Overlays.")
            return
        self.save_settings_to_disk(validated_settings)
        # Only the overlays care, so unlike a Settings save this tells nobody else and does not wait
        needs_restart = self.hud_mgr.on_settings_change(validated_settings)
        self.update_settings(validated_settings)
        if needs_restart:
            self.thread_pool.start(lambda: self.hud_mgr.restart("Overlays switched on or off"))

    def on_support_clicked(self):
        """Handle support bundle button click"""
        log_path = Path(self.log_file_path)
        config_path = Path(self.config_file_path)
        fixed = [
            BundleEntry(log_path, f"logs/{log_path.name}"),
            *(BundleEntry(log_path.with_name(f"{log_path.name}.{n}"), f"logs/{log_path.name}.{n}")
              for n in range(1, 4)),
            BundleEntry(config_path, f"config/{config_path.name}"),
            BundleEntry(get_db_path(get_app_base_dir()), "perf/png_perf.db"),
        ]
        info_lines = [
            f"Debug mode: {self.debug_mode}",
            f"Config file: {config_path.resolve()}",
            f"Log file: {log_path}",
            f"Session dir: {self.settings.Capture.session_dir}",
        ]
        data_dir = (get_app_base_dir() / self.settings.Capture.session_dir_path).resolve()
        start_dir = str(data_dir if data_dir.is_dir() else get_app_base_dir().resolve())
        SupportBundleDialog(self, self.ver_str, fixed, info_lines, self._flush_log_handlers, start_dir).exec()

    def _flush_log_handlers(self):
        for handler in self.logger.handlers:
            handler.flush()

    def on_discord_clicked(self):
        """Handle Discord button click"""
        webbrowser.open("https://discord.gg/qQsSEHhW2V")

    def on_website_clicked(self):
        """Handle website button click"""
        webbrowser.open("https://pitsngiggles.com/blog")

    def on_updates_clicked(self):
        """Handle updates button click"""
        self.debug_log(f"Updates button clicked, newer_versions count: {len(self.newer_versions)}")
        if self.newer_versions:
            dialog = ChangelogWindow(self, self.newer_versions, self.icons)
            dialog.exec()
        else:
            self.show_success("No Updates", "You are running the latest version!")

    def on_download_clicked(self):
        """Handle download button click"""
        webbrowser.open("https://pitsngiggles.com/releases")

    def on_github_clicked(self):
        """Handle GitHub button click"""
        webbrowser.open("https://github.com/ashwin-nat/pits-n-giggles")

    def on_settings_changed(self, new_settings: PngSettings) -> bool:
        """Save and apply new settings, unless that loses data and the user decides against it

        Returns:
            bool: False if the user cancelled. Nothing has changed then.
        """
        if self.backend_mgr.needs_restart(new_settings) and not self.close_prompt.confirm_restart(self.backend_mgr):
            return False

        # Save to disk before restarting subsystems so that the new settings are available
        self.save_settings_to_disk(new_settings)
        # Before the web app restarts: it only watches a folder that exists
        self._create_session_dirs(new_settings)

        for subsystem in self.subsystems:
            self.debug_log(f"On settings change for {subsystem.DISPLAY_NAME}...")
            task = SettingsChangeTask(subsystem, new_settings)
            self.thread_pool.start(task)

        while not self.thread_pool.waitForDone(100):
            # kick the event loop to keep the app responsive
            self.process_events()

        self.update_settings(new_settings)
        self.show_success("Settings Changed", "The settings have been saved and applied successfully.")
        return True

    def update_settings(self, new_settings: PngSettings):
        """Update the local settings and propagate to all subsystems"""
        self.settings = new_settings
        for subsystem in self.subsystems:
            subsystem.curr_settings = self.settings
        self.simple_view.refresh()

    def save_launcher_settings(self, launcher_settings: LauncherSettings):
        """Replace the Launcher section and save. Applies to the launcher only, so no subsystem restarts"""
        new_settings = self.settings.model_copy(update={"Launcher": launcher_settings})
        # Every manager's copy too, or the next overlay save would write the old section back
        self.update_settings(new_settings)
        self.save_settings_to_disk(new_settings)

    def save_settings_to_disk(self, settings: PngSettings, path: Optional[str] = None):
        """Save the settings to disk"""
        if not path:
            path = self.config_file_path
        try:
            save_config_to_json(settings, path)
        except Exception as e: # pylint: disable=broad-exception-caught
            self.error_log(f"Failed to save settings to {path}: {e}")

        self.info_log("Settings saved successfully to disk")

    def mark_update_button_available(self):
        """Mark the update button as available"""
        if not self.update_blink_timer.isActive():
            self.update_blink_timer.start()

    def _toggle_update_button_blink(self):
        """Toggle the update button blink state"""
        self._update_blink_state = not self._update_blink_state
        if self._update_blink_state:
            self.updates_btn.setStyleSheet(self.UPDATE_BLINK_STYLESHEET)
        else:
            self.updates_btn.setStyleSheet(self.BUTTON_STYLESHEET)

    def _show_error_safe(self, title: str, message: str):
        QMessageBox.critical(self, title, message)

    def _on_subsystem_crashed(self, title: str, message: str, will_restart: bool):
        """Tell the user a subsystem crashed. In the simple view, the banner covers one that restarts by itself"""
        if will_restart and not self.advanced_toggle.isChecked():
            return
        QMessageBox.critical(self, title, message)

    def _show_success_safe(self, title: str, message: str):
        QMessageBox.information(self, title, message)

    def request_shutdown(self):
        """
        Thread-safe request to shutdown by injecting a close event. Nobody is asked about unsaved data
        """
        self._close_unattended = True
        self._close_confirmed = True
        QMetaObject.invokeMethod(self, "close", Qt.ConnectionType.QueuedConnection)

    def on_update_data(self, newer_versions: List[Dict[str, Any]]):
        """Handle incoming updates event"""
        self.newer_versions = newer_versions
        self.simple_view.show_update(newer_versions[0]["tag_name"].lstrip("v"))
        self.mark_update_button_available()
