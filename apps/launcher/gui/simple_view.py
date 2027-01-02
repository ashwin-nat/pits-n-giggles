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

import webbrowser
from datetime import datetime
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLayout, QMenu,
                               QPushButton, QVBoxLayout, QWidget)

from apps.launcher.home_status import (Banner, BannerAction, Part, Tone,
                                       describe_sessions, get_banner,
                                       get_status_details)
from apps.launcher.lan_address import find_lan_addresses, get_dashboard_hosts
from apps.launcher.radio_quotes import pick_quote
from apps.launcher.subsystems import (BackendAppMgr, BrokerAppMgr, HudAppMgr,
                                      PngAppMgrBase, WebAppMgr)
from apps.launcher.subsystems.base_mgr import SHUTTING_DOWN_STATES, AppState

from .qr_popup import QrPopup

if TYPE_CHECKING:
    from .main_window import PngLauncherWindow

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_UDP_SETUP_URL = "https://pitsngiggles.com/blog/setting-up-udp-telemetry-f1"
_REFRESH_MS = 30_000
_COPIED_MS = 1500

STYLESHEET = """
    QLabel, QPushButton, QMenu { font-family: 'Formula1'; font-size: 14px; }
    QLabel { background: transparent; border: none; }
    QLabel[role="muted"] { color: #a0a0a0; }
    QLabel[role="title"] { font-weight: bold; min-height: 22px; }
    QFrame#card { background-color: #1e1e1e; border: 1px solid #3e3e3e; border-radius: 8px; }
    QFrame#banner { border-radius: 8px; background-color: #333333; }
    QFrame#banner[tone="good"] { background-color: #1e3a32; }
    QFrame#banner[tone="warning"] { background-color: #3d3d2a; }
    QFrame#banner[tone="error"] { background-color: #3d2a2a; }
    QFrame#banner QLabel#banner_title { font-size: 16px; font-weight: bold; }
    QFrame#banner[tone="good"] QLabel#banner_title { color: #4ec9b0; }
    QFrame#banner[tone="warning"] QLabel#banner_title { color: #d7ba7d; }
    QFrame#banner[tone="error"] QLabel#banner_title { color: #f48771; }
    QFrame#banner QLabel#detail { font-size: 13px; }
    QPushButton { background-color: #3e3e3e; color: #d4d4d4; border: none; border-radius: 6px; padding: 7px 14px; }
    QPushButton:hover { background-color: #4e4e4e; }
    QPushButton:pressed { background-color: #333333; }
    QPushButton:disabled { background-color: #2d2d2d; color: #6a6a6a; }
    QPushButton::menu-indicator { image: none; width: 0px; }
    QPushButton#primary { background-color: #0e639c; color: white; padding: 5px; }
    QPushButton#primary:hover { background-color: #1177bb; }
    QPushButton#primary:disabled { background-color: #2d2d2d; color: #6a6a6a; }
    QPushButton#icon { padding: 5px; }
    QPushButton#pill { border-radius: 10px; padding: 2px 10px; }
    QPushButton#pill:checked { background-color: #1e3a32; color: #4ec9b0; }
    QPushButton#pill:checked:hover { background-color: #285046; }
    QMenu { background-color: #2d2d2d; border: 1px solid #4e4e4e; padding: 4px; }
    QMenu::item { padding: 6px 24px 6px 8px; }
    QMenu::icon { padding-left: 8px; }
    QMenu::item:selected { background-color: #0e639c; }
"""

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class SimpleView(QWidget):
    """The home screen: is it working, how do I open it, how do I change it.

    Owns its widgets. All state and actions come from the managers and the window.
    """

    banner_changed = Signal()

    def __init__(self, window: "PngLauncherWindow", broker: BrokerAppMgr, backend: BackendAppMgr, web: WebAppMgr,
                 hud: HudAppMgr):
        super().__init__()
        self._window = window
        self._backend = backend
        self._web = web
        self._hud = hud
        self._parts: Dict[Part, PngAppMgrBase] = {
            Part.BROKER: broker, Part.CORE: backend, Part.WEB: web, Part.OVERLAYS: hud}
        self._quote = pick_quote(None)
        self._was_receiving = False
        self._web_was_running = False
        self._banner: Optional[Banner] = None
        self._tips_open = False
        self._urls: List[str] = []

        self.setStyleSheet(STYLESHEET)
        self.settings_button = self._build_button("Settings", window.on_settings_clicked)
        self.help_button = self._build_help_button()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._build_update_line())
        layout.addWidget(self._build_banner())
        cards = QHBoxLayout()
        cards.setSpacing(12)
        cards.addWidget(self._build_dashboard_card(), stretch=1)
        cards.addWidget(self._build_overlays_card(), stretch=1)
        layout.addLayout(cards)
        layout.addWidget(self._build_sessions_card())

        # Each block registers with every subsystem it shows or controls, and only locks its own buttons.
        # Bound methods only: these signals come from worker threads, and a lambda would run on those
        web.health_changed.connect(self._refresh_dashboard)
        for signal in (hud.health_changed, hud.locked_changed):
            signal.connect(self._refresh_overlays)
        for signal in (backend.health_changed, backend.saves_changed, web.health_changed, web.sessions_changed):
            signal.connect(self._refresh_sessions)
        for signal in (*(mgr.health_changed for mgr in self._parts.values()), backend.receiving_changed):
            signal.connect(self._refresh_banner)

        # Keeps "2 min ago" correct, and notices a network that connects later
        self._timer = QTimer(self, interval=_REFRESH_MS)
        self._timer.timeout.connect(self._on_timer)
        self._timer.start()

        self._find_addresses()
        self.refresh()

    # -------------------------------------- STATE ---------------------------------------------------------------------

    def refresh(self):
        """Update every block. Call when the settings change."""
        self._refresh_dashboard()
        self._refresh_banner()
        self._refresh_overlays()
        self._refresh_sessions()

    @property
    def is_quiet(self) -> bool:
        """True while nothing is wrong and no data arrives, so a feature announcement does not get in the way.
        Changes with banner_changed"""
        return not self._backend.receiving and not any(
            mgr.health.gave_up or mgr.health.will_restart for mgr in self._parts.values())

    def show_update(self, version: str):
        """Say that a newer version is available."""
        self._update_label.setText(f"Version {version} is available")
        self._update_line.show()

    def _on_timer(self):
        self._find_addresses()
        self.refresh()

    def _find_addresses(self):
        self._lan_addresses = find_lan_addresses()

    def _refresh_banner(self):
        receiving = bool(self._backend.receiving)
        if receiving and not self._was_receiving:
            self._quote = pick_quote(self._quote)
        self._was_receiving = receiving

        settings = self._window.settings
        banner = get_banner({part: mgr.health for part, mgr in self._parts.items()}, self._backend.receiving, settings,
                            self._quote, self._lan_addresses[0] if self._lan_addresses else None)
        for index, (label, detail) in enumerate(zip(self._details, get_status_details(settings), strict=True)):
            label.setText(f'<a href="{index}" style="color: #a0a0a0; text-decoration: none">'
                          f"{detail.label}: <b>{detail.value}</b></a>")
            label.setToolTip(detail.tooltip)

        if banner == self._banner:
            return
        self._banner = banner
        self._banner_frame.setProperty("tone", banner.tone.value)
        self._banner_title.setText(f"{'○' if banner.tone is Tone.NEUTRAL else '●'} {banner.title}")
        self.banner_changed.emit()
        self._banner_tips.setText(f'<div style="line-height: 125%">{banner.tips}</div>')
        self._show_tips(bool(banner.tips) and self._tips_open)
        for action, button in self._banner_buttons.items():
            button.setVisible(action in banner.actions)
        # A stylesheet does not notice a changed property by itself
        for widget in (self._banner_frame, self._banner_title):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def _show_tips(self, is_open: bool):
        """Expand or collapse the banner's tips"""
        self._tips_open = is_open
        text = self._banner.text
        if self._banner.tips:
            text += f' <a href="tips" style="color: #a0a0a0">{"Hide" if is_open else "Show"} tips</a>'
        self._banner_text.setText(text)
        self._banner_text.setVisible(bool(text))
        self._banner_tips.setVisible(is_open)

    def _refresh_dashboard(self):
        health = self._web.health
        web_running = health.state is AppState.RUNNING
        is_down = health.state is AppState.STOPPED or health.gave_up
        if web_running and not self._web_was_running:
            self._find_addresses()
        self._web_was_running = web_running

        network = self._window.settings.Network
        proto = self._window.settings.HTTPS.proto
        hosts = get_dashboard_hosts(network.bind_address, self._lan_addresses)
        self._urls = [f"{proto}://{host}:{network.server_port}" for host in hosts]

        self._retry_button.setVisible(is_down)
        for widget in (self._url_label, self._dashboard_button):
            widget.setVisible(not is_down)
        for button in (self._copy_button, self._qr_button):
            button.setVisible(bool(self._urls) and not is_down)
        for button in (self._dashboard_button, self._copy_button, self._qr_button):
            button.setEnabled(web_running)
        self._url_label.setText(self._urls[0] if self._urls else self._web.local_url)
        if is_down:
            self._address_label.setText("The dashboard is not running")
        elif self._urls:
            self._address_label.setText("On a phone or tablet:")
        elif self._lan_addresses:
            self._address_label.setText("On this PC only (Server Bind Address setting):")
        else:
            self._address_label.setText("On this PC only, as it has no network:")

    def _refresh_overlays(self):
        enabled = self._window.settings.HUD.enabled
        health = self._hud.health
        running = health.state is AppState.RUNNING
        editing = running and not self._hud.locked
        self._overlays_switch.setVisible(self._hud.supported)
        self._overlays_switch.setChecked(enabled)
        self._overlays_switch.setText("On" if enabled else "Off")
        self._overlays_switch.setToolTip(f"Turn the overlays {'off' if enabled else 'on'}")
        # Held only until the last switch has gone through
        self._overlays_switch.setEnabled(health.state not in SHUTTING_DOWN_STATES)

        if not self._hud.supported:
            text = "Overlays need Windows"
        elif not enabled:
            text = "Off"
        elif editing:
            text = "Drag an overlay to move it. Right-click it for its settings"
        elif running:
            text = "Shown on top of the game"
        elif health.gave_up:
            text = "Not running"
        elif health.state is AppState.STOPPED:
            text = "Stopped. Start them in Advanced mode"
        else:
            text = "Starting..."
        self._overlays_label.setText(text)

        self._edit_button.setText(" Done" if editing else " Move and resize")
        self._edit_button.setIcon(self._window.get_icon("lock" if editing else "unlock"))
        self._edit_button.setEnabled(running)
        self._show_hide_button.setEnabled(running)
        self._reset_button.setVisible(editing)

    def _refresh_sessions(self):
        count, text = describe_sessions(
            self._web.sessions_summary, self._backend.is_saving, self._backend.last_save_failed,
            self._window.settings.Capture, datetime.now())
        self._sessions_count.setText(count)
        self._sessions_label.setText(text)
        self._save_button.setEnabled(self._backend.health.state is AppState.RUNNING)
        self._import_button.setEnabled(self._web.health.state is AppState.RUNNING and not self._web.importing)

    # -------------------------------------- ACTIONS -------------------------------------------------------------------

    def _on_banner_action(self, action: BannerAction):
        if action is BannerAction.SHOW_HOW:
            webbrowser.open(_UDP_SETUP_URL)
        elif action is BannerAction.GET_HELP:
            self._window.on_support_clicked()
        elif action is BannerAction.CHANGE_PORT:
            self._window.open_settings(self._banner.settings_path)
        else:
            # Not start(): this also resets the restart counter
            self._parts[self._banner.part].start_stop(f"{action.value} pressed")

    def _on_tips_clicked(self):
        self._show_tips(not self._tips_open)

    def _open_detail(self, index: str):
        self._window.open_settings(get_status_details(self._window.settings)[int(index)].settings_path)

    def _on_retry_clicked(self):
        self._web.start_stop("Retry pressed")

    def _on_copy_clicked(self):
        QGuiApplication.clipboard().setText(self._urls[0])
        self._copy_button.setIcon(self._window.get_icon("check"))
        QTimer.singleShot(_COPIED_MS, self._reset_copy_button)

    def _reset_copy_button(self):
        self._copy_button.setIcon(self._window.get_icon("copy"))

    def _on_qr_clicked(self):
        self._find_addresses()
        self.refresh()
        if self._urls:
            QrPopup(self._window, self._urls, QIcon(self._window.logo_path)).exec()

    def _on_overlays_switched(self, enabled: bool):
        self._window.set_overlays_enabled(enabled)
        # The switch already moved, but the change may have been refused
        self.refresh()

    # -------------------------------------- LAYOUT --------------------------------------------------------------------

    def _build_button(self, text: str, callback: Callable[[], None], name: str = "",
                      icon: Optional[str] = None) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        # The header's buttons are not children of this view
        button.setStyleSheet(STYLESHEET)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon:
            button.setIcon(self._window.get_icon(icon))
            # Qt has no setting for the gap between icon and text
            button.setText(f" {text}" if text else "")
        button.clicked.connect(callback)
        return button

    def _build_help_button(self) -> QPushButton:
        window = self._window
        button = self._build_button("Help  ▾", lambda: None)
        menu = QMenu(button)
        for icon, text, callback in (
            ("updates", "What's New", window.on_updates_clicked),
            ("website", "Tips n' Tricks", window.on_website_clicked),
            ("discord", "Join the community!", window.on_discord_clicked),
            ("bug", "Create a support bundle", window.on_support_clicked),
            ("github", "GitHub", window.on_github_clicked),
        ):
            menu.addAction(window.get_icon(icon), text).triggered.connect(callback)
        button.setMenu(menu)
        return button

    def _build_update_line(self) -> QFrame:
        self._update_line, layout = _build_card(QHBoxLayout)
        self._update_label = QLabel()
        layout.addWidget(self._update_label)
        layout.addStretch()
        layout.addWidget(self._build_button("What's New", self._window.on_updates_clicked))
        layout.addWidget(self._build_button("Download", self._window.on_download_clicked))
        self._update_line.hide()
        return self._update_line

    def _build_banner(self) -> QFrame:
        self._banner_frame = QFrame(objectName="banner")
        outer = QVBoxLayout(self._banner_frame)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(8)
        layout = QHBoxLayout()
        layout.setSpacing(24)
        outer.addLayout(layout)

        left = QVBoxLayout()
        left.setSpacing(4)
        self._banner_title = QLabel(objectName="banner_title")
        self._banner_text = QLabel(wordWrap=True)
        self._banner_text.setTextFormat(Qt.TextFormat.RichText)
        self._banner_text.linkActivated.connect(self._on_tips_clicked)
        left.addWidget(self._banner_title)
        left.addWidget(self._banner_text)
        left.addStretch(1)
        layout.addLayout(left, stretch=1)

        # Beside the text, so that a state with buttons is no taller than one without
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._banner_buttons: Dict[BannerAction, QPushButton] = {}
        for action in BannerAction:
            button = self._build_button(action.value, lambda _checked=False, action=action:
                                        self._on_banner_action(action))
            self._banner_buttons[action] = button
            buttons.addWidget(button)
        layout.addLayout(buttons)

        right = QVBoxLayout()
        right.setSpacing(4)
        self._details = []
        for _ in get_status_details(self._window.settings):
            label = QLabel(objectName="detail")
            label.linkActivated.connect(self._open_detail)
            self._details.append(label)
            right.addWidget(label, alignment=Qt.AlignmentFlag.AlignRight)
        right.addStretch(1)
        layout.addLayout(right)

        self._banner_tips = QLabel(wordWrap=True)
        outer.addWidget(self._banner_tips)
        return self._banner_frame

    def _build_dashboard_card(self) -> QFrame:
        card, layout = _build_card(QVBoxLayout)
        layout.addWidget(_build_title("Dashboard"))
        layout.addWidget(_build_muted("Live timing, tyres, fuel and past sessions"))
        self._address_label = _build_muted("")
        layout.addWidget(self._address_label)
        links = QHBoxLayout()
        links.setSpacing(8)
        self._url_label = QLabel()
        self._dashboard_button = self._build_button("", self._web.open_dashboard, "primary", "open-page")
        self._dashboard_button.setToolTip("Open the dashboard on this PC")
        self._copy_button = self._build_button("", self._on_copy_clicked, "icon", "copy")
        self._copy_button.setToolTip("Copy the address")
        self._qr_button = self._build_button("", self._on_qr_clicked, "icon", "qr-code")
        self._qr_button.setToolTip("Show a QR code to scan with your phone")
        self._retry_button = self._build_button("Retry", self._on_retry_clicked)
        links.addWidget(self._retry_button)
        links.addWidget(self._url_label)
        links.addWidget(self._dashboard_button)
        links.addWidget(self._copy_button)
        links.addWidget(self._qr_button)
        links.addStretch()
        layout.addLayout(links)
        layout.addStretch()
        return card

    def _build_overlays_card(self) -> QFrame:
        card, layout = _build_card(QVBoxLayout)
        title_row = QHBoxLayout()
        title_row.addWidget(_build_title("In-game overlays"))
        title_row.addStretch()
        self._overlays_switch = self._build_button("", self._on_overlays_switched, "pill")
        self._overlays_switch.setCheckable(True)
        title_row.addWidget(self._overlays_switch)
        layout.addLayout(title_row)
        self._overlays_label = _build_muted("")
        layout.addWidget(self._overlays_label)

        buttons = QHBoxLayout()
        self._edit_button = self._build_button("Move and resize", self._hud.lock_callback, icon="unlock")
        self._show_hide_button = self._build_button("Show / hide", self._hud.hide_show_callback, icon="show-hide")
        self._reset_button = self._build_button("Reset", self._hud.reset_callback)
        self._reset_button.setToolTip("Reset all overlays (right-click to reset a single overlay)")
        self._hud.add_reset_menu(self._reset_button)
        for button in (self._edit_button, self._show_hide_button, self._reset_button):
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        return card

    def _build_sessions_card(self) -> QFrame:
        card, layout = _build_card(QHBoxLayout)
        text = QVBoxLayout()
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(_build_title("Sessions"))
        self._sessions_count = _build_muted("")
        title_row.addWidget(self._sessions_count, stretch=1)
        text.addLayout(title_row)
        self._sessions_label = QLabel(wordWrap=True)
        text.addWidget(self._sessions_label)
        layout.addLayout(text, stretch=1)
        self._save_button = self._build_button("Save now", self._backend.manual_save, icon="save")
        layout.addWidget(self._save_button)
        self._import_button = self._build_button("Import session", self._web.import_callback, icon="import")
        layout.addWidget(self._import_button)
        return card

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def _build_card(layout_type: Callable[[QWidget], QLayout]) -> tuple[QFrame, QLayout]:
    card = QFrame(objectName="card")
    layout = layout_type(card)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    return card, layout


def _build_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "title")
    return label


def _build_muted(text: str) -> QLabel:
    label = QLabel(text, wordWrap=True)
    label.setProperty("role", "muted")
    return label
