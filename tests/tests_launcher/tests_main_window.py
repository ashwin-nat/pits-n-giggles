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
#
"""The launcher's real window, on Qt's offscreen platform. No subsystem is ever started."""

# pylint: disable=redefined-outer-name,protected-access

import json
import logging
from pathlib import Path
from typing import Callable, Iterator, List
from unittest.mock import Mock

import allure
import pytest
import qrcode
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from apps.launcher.gui import PngLauncherWindow, main_window, simple_view
from apps.launcher.gui.qr_popup import draw_qr_code
from apps.launcher.subsystems.base_mgr import AppState, SubsystemHealth
from lib.config import PngSettings

pytestmark = allure.feature("Launcher window")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

# Until the worker exits: freeing a window with its managers and timers can crash Qt
KEEP_ALIVE: List[object] = []


@pytest.fixture(scope="module", autouse=True)
def app() -> Iterator[QApplication]:
    """The worker's one QApplication. Qt allows no second one, so the windows get this one too."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        KEEP_ALIVE.append(app)
        patch.setattr(main_window, "QApplication", lambda _argv: app)
        # Not the real log file, which a running launcher may have open
        patch.setattr(main_window, "get_rotating_logger",
                      lambda debug_mode: (logging.getLogger("launcher-window-test"), "png.log"))
        yield app


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    """Where the window under test keeps its settings."""
    return tmp_path / "png_config.json"


@pytest.fixture
def make_window(config_file: Path) -> Iterator[Callable[..., PngLauncherWindow]]:
    """Builds a window on config_file. Message boxes are recorded in show_error instead of shown."""
    windows = []

    def _make(debug_mode: bool = False) -> PngLauncherWindow:
        window = PngLauncherWindow("dev", str(config_file), "assets/logo.png", debug_mode, False, False, False)
        window.show_error = Mock()
        window.hud_mgr.restart = Mock()
        window.hud_mgr.lock_before = Mock(return_value=True)
        windows.append(window)
        KEEP_ALIVE.append(window)
        window.show()
        return window

    yield _make
    for window in windows:
        window.simple_view._timer.stop()
        window.hide()


def _saved(config_file: Path, section: str, field: str) -> bool:
    return json.loads(config_file.read_text(encoding="utf-8"))[section][field]


def _without_overlays(settings: PngSettings) -> PngSettings:
    values = settings.model_dump()
    values["HUD"] = {name: False if name.startswith("show_") and value is True else value
                     for name, value in values["HUD"].items()} | {"enabled": False}
    return PngSettings.model_validate(values)

# ------------------------- OVERLAYS SWITCH ----------------------------------------------------------------------------

@allure.story("Overlays switch")
@allure.title("Switching the overlays saves the setting and restarts only them")
def test_overlays_switch(make_window, config_file: Path):
    """The overlays are switched off and on again in the simple view.

    Expected: each time the setting is saved and the overlays restart once. Switching to the current state again
    restarts nothing."""
    window = make_window()
    for count, enabled in enumerate((False, True), start=1):
        window.set_overlays_enabled(enabled)
        window.thread_pool.waitForDone()

        assert window.settings.HUD.enabled is enabled
        assert _saved(config_file, "HUD", "enabled") is enabled
        assert window.hud_mgr.restart.call_count == count

    window.set_overlays_enabled(True)
    window.thread_pool.waitForDone()
    assert window.hud_mgr.restart.call_count == 2


@allure.story("Overlays switch")
@allure.title("The overlays stay off when none is selected")
def test_overlays_switch_with_none_selected(make_window):
    """The overlays are off and no overlay is selected in Settings. The user clicks the switch.

    Expected: an error message, and both the setting and the switch stay off."""
    window = make_window()
    window.update_settings(_without_overlays(window.settings))

    window.simple_view._overlays_switch.click()

    window.show_error.assert_called_once()
    window.hud_mgr.restart.assert_not_called()
    assert not window.settings.HUD.enabled
    assert not window.simple_view._overlays_switch.isChecked()


@allure.story("Overlays switch")
@allure.title("Declining to lock the overlays cancels the switch")
def test_overlays_switch_cancelled(make_window):
    """The overlays are being moved. The user clicks the switch, then answers No to locking them.

    Expected: nothing changes, and the switch shows that they are still on."""
    window = make_window()
    before = window.settings
    window.hud_mgr.lock_before.return_value = False

    window.simple_view._overlays_switch.click()

    assert window.settings is before
    window.hud_mgr.restart.assert_not_called()
    assert window.simple_view._overlays_switch.isChecked() is before.HUD.enabled

# ------------------------- MODES --------------------------------------------------------------------------------------

@allure.story("Advanced mode")
@allure.title("The mode is remembered and each mode has its own window size")
def test_mode_switch(make_window, config_file: Path):
    """Starts in the simple view, switches to Advanced mode, enlarges the window, and switches back and forth.

    Expected: the choice is saved each time. The simple view is always the same width, and Advanced mode comes back at
    the size it was left at. A new window opens in the saved mode."""
    window = make_window()
    assert (window.simple_view.isHidden(), window.width()) == (False, 820)

    window._on_advanced_toggled(True)
    assert window.simple_view.isHidden()
    assert _saved(config_file, "Launcher", "advanced_mode") is True
    window.resize(1200, 800)

    window._on_advanced_toggled(False)
    assert (window.simple_view.isHidden(), window.width()) == (False, 820)
    assert _saved(config_file, "Launcher", "advanced_mode") is False

    window._on_advanced_toggled(True)
    assert (window.width(), window.height()) == (1200, 800)
    assert make_window().simple_view.isHidden()


@allure.story("Advanced mode")
@allure.title("Debug mode opens Advanced mode without remembering it")
def test_debug_mode(make_window, config_file: Path):
    """Starts with --debug while the simple view is the saved choice.

    Expected: Advanced mode is shown, and the saved choice is still the simple view."""
    window = make_window(debug_mode=True)

    assert window.simple_view.isHidden()
    assert window.advanced_toggle.isChecked()
    assert _saved(config_file, "Launcher", "advanced_mode") is False

# ------------------------- DASHBOARD CARD -----------------------------------------------------------------------------

@allure.story("Dashboard card")
@pytest.mark.parametrize("state, gave_up, retry, usable", [
    ("RUNNING", False, False, True),
    ("STARTING", False, False, False),
    ("STOPPED", False, True, False),
    ("CRASHED", True, True, False),
])
@allure.title("With the web app {state} (gave up: {gave_up}), Retry is offered: {retry}")
def test_dashboard_card(make_window, monkeypatch: pytest.MonkeyPatch, state: str, gave_up: bool, retry: bool,
                        usable: bool):
    """The web app is in different states on a PC with a network address.

    Expected: its address can be opened, copied and scanned only while it runs. Retry takes their place when it is
    down for good, and starts it."""
    monkeypatch.setattr(simple_view, "find_lan_addresses", lambda: ["192.168.0.2"])
    window = make_window()
    view, web = window.simple_view, window.web_mgr
    web.start_stop = Mock()
    web._health = SubsystemHealth(AppState[state], gave_up=gave_up)
    view.refresh()

    for button in (view._dashboard_button, view._copy_button, view._qr_button):
        assert button.isEnabled() is usable
        assert button.isHidden() is retry
    assert view._retry_button.isHidden() is not retry

    view._retry_button.click()
    web.start_stop.assert_called_once()


@allure.story("Dashboard card")
@allure.title("A network that connects later is noticed")
def test_network_connects_later(make_window, monkeypatch: pytest.MonkeyPatch):
    """The launcher starts offline, then the PC gets an address. The view's timer fires.

    Expected: first the localhost address without a QR button, then the new address with one."""
    addresses = []
    monkeypatch.setattr(simple_view, "find_lan_addresses", lambda: list(addresses))
    window = make_window()
    view = window.simple_view
    window.web_mgr._health = SubsystemHealth(AppState.RUNNING)
    view.refresh()
    assert view._url_label.text() == "http://localhost:4768"
    assert view._qr_button.isHidden()

    addresses.append("192.168.0.2")
    view._timer.timeout.emit()

    assert view._url_label.text() == "http://192.168.0.2:4768"
    assert not view._qr_button.isHidden()


@allure.story("Dashboard card")
@pytest.mark.parametrize("bind_address, url", [
    ("0.0.0.0", "http://localhost:4768"),
    ("127.0.0.1", "http://localhost:4768"),
    ("192.168.0.5", "http://192.168.0.5:4768"),
])
@allure.title("Bound to {bind_address}, the dashboard opens at {url}")
def test_open_dashboard(make_window, monkeypatch: pytest.MonkeyPatch, bind_address: str, url: str):
    """The Server Bind Address is changed, then the dashboard is opened.

    Expected: an address the server answers on. Bound to one adapter, it does not answer on localhost."""
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: opened.append(url))
    web = make_window().web_mgr
    values = web.curr_settings.model_dump()
    values["Network"]["bind_address"] = bind_address
    web.on_settings_change(PngSettings.model_validate(values))

    web.open_dashboard()

    assert opened == [url]


@allure.story("Sessions card")
@allure.title("Import session is locked while an import runs")
def test_import_button(make_window):
    """The web app runs, and an import starts and ends.

    Expected: the button is only disabled in between."""
    window = make_window()
    web, button = window.web_mgr, window.simple_view._import_button
    web._health = SubsystemHealth(AppState.RUNNING)

    for importing in (False, True, False):
        web._importing = importing
        web.sessions_changed.emit()
        assert button.isEnabled() is not importing

# ------------------------- QR CODE ------------------------------------------------------------------------------------

@allure.story("QR code")
@pytest.mark.parametrize("url", ["http://10.0.0.2:4768", "https://192.168.100.127:65535"])
@allure.title("The QR code of {url} is drawn right, with the logo only in the centre")
def test_qr_code(url: str):
    """Draws the code with a red logo, and compares each module with the one the qrcode library asks for.

    Expected: dark on white everywhere outside the centre quarter, which holds the logo."""
    logo = QPixmap(64, 64)
    logo.fill(QColor("red"))
    image = draw_qr_code(url, QIcon(logo))
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H)
    code.add_data(url)
    modules = code.get_matrix()
    scale = image.width() // len(modules)

    def _color(x: int, y: int) -> QColor:
        return image.pixelColor(x * scale + scale // 2, y * scale + scale // 2)

    count = len(modules)
    centre = range(count * 3 // 8, count - count * 3 // 8)
    for y, row in enumerate(modules):
        for x, is_dark in enumerate(row):
            if x not in centre or y not in centre:
                assert _color(x, y) == QColor("black" if is_dark else "white"), (x, y)
    assert _color(count // 2, count // 2) == QColor("red")
