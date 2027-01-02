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
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional
from unittest.mock import Mock

import allure
import pytest
import qrcode
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox

from apps.launcher import announcements
from apps.launcher.announcements import Announcement, AnnouncementAction
from apps.launcher.gui import (PngLauncherWindow, close_prompt, main_window,
                               simple_view)
from apps.launcher.gui.qr_popup import draw_qr_code
from apps.launcher.gui.settings import SettingsWindow
from apps.launcher.subsystems.base_mgr import AppState, SubsystemHealth
from lib.config import PngSettings, save_config_to_json
from lib.ipc import ShutdownBlocker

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
        # Only for tooltips, but each window would restyle all the ones in KEEP_ALIVE, slower every time
        patch.setattr(app, "setStyleSheet", Mock())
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

# ------------------------- ANNOUNCEMENTS ------------------------------------------------------------------------------

@pytest.fixture
def updating_user(config_file: Path) -> None:
    """Someone who already has a config file, from a version without announcements."""
    save_config_to_json(PngSettings(), str(config_file))


def _seen(config_file: Path) -> List[str]:
    return json.loads(config_file.read_text(encoding="utf-8"))["Launcher"]["Announcements"]["seen"]


@pytest.fixture
def three_announcements(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three announcements, "a", "b" and "c". Only "b" has a "Show me"."""
    actions = {"b": AnnouncementAction.HIGHLIGHT_ADVANCED_TOGGLE}
    monkeypatch.setattr(announcements, "ANNOUNCEMENTS",
                        tuple(Announcement(id_, id_, "text", actions.get(id_)) for id_ in "abc"))


@allure.story("Announcements")
@allure.title("No two announcements share an id")
def test_announcement_ids():
    """Looks at the real announcements.

    Expected: unique ids, or dismissing one would hide another."""
    ids = Announcement.get_all_ids()
    assert len(set(ids)) == len(ids)


@allure.story("Announcements")
@allure.title("A new user sees no announcement")
def test_new_user(make_window, config_file: Path):
    """Starts without a config file, then again with the one that the first start saved.

    Expected: no announcement either time, and every current one is saved as seen."""
    assert make_window().announcement_line.isHidden()
    assert _seen(config_file) == Announcement.get_all_ids()
    assert make_window().announcement_line.isHidden()


@allure.story("Announcements")
@allure.title("Got it goes through the announcements, with a counter")
@pytest.mark.usefixtures("updating_user", "three_announcements")
def test_got_it(make_window, config_file: Path):
    """Someone with three unseen announcements clicks Show me and Got it until they are through.

    Expected: 1/3 to 3/3 in order. Only Got it marks one as seen. The last one has no Dismiss all, and after it
    the line is gone, also at the next start."""
    window = make_window()
    line = window.announcement_line
    for number, id_ in enumerate("abc", start=1):
        assert not line.isHidden()
        assert window.announcements[0].id == id_
        assert line.counter.text() == f"{number}/3"
        assert line.show_me_button.isHidden() is (id_ != "b")
        assert line.dismiss_all_button.isHidden() is (id_ == "c")

        line.show_me_button.click()
        assert _seen(config_file) == list("abc"[:number - 1])
        line.got_it_button.click()
        assert _seen(config_file) == list("abc"[:number])

    window.simple_view.banner_changed.emit()
    assert line.isHidden()
    assert make_window().announcement_line.isHidden()


@allure.story("Announcements")
@allure.title("Show me on the Lap Analyzer announcement opens its settings page")
@pytest.mark.usefixtures("updating_user")
def test_show_lap_analyzer(make_window, config_file: Path, monkeypatch: pytest.MonkeyPatch):
    """Someone goes on to the real Lap Analyzer announcement and clicks Show me.

    Expected: Settings opens at the Lap Analyzer page, and the announcement is not marked as seen."""
    opened = []
    monkeypatch.setattr(main_window.SettingsWindow, "exec", lambda dialog: opened.append(
        dialog.category_field_names[dialog.category_list.currentRow()]))
    window = make_window()
    while window.announcements[0].id != "lap-analyzer":
        window.announcement_line.got_it_button.click()

    window.announcement_line.show_me_button.click()

    assert opened == ["LapAnalyzer"]
    assert "lap-analyzer" not in _seen(config_file)


@allure.story("Announcements")
@allure.title("Dismiss all hides the rest for good")
@pytest.mark.usefixtures("updating_user", "three_announcements")
def test_dismiss_all_announcements(make_window, config_file: Path):
    """Someone with three unseen announcements reads one and restarts the launcher, then clicks Dismiss all.

    Expected: the second start counts only the two left. After the click all three are seen, next to an id from a
    newer version that was already in the config."""
    settings = PngSettings()
    settings.Launcher.Announcements.seen = ["newer"]
    save_config_to_json(settings, str(config_file))
    make_window().announcement_line.got_it_button.click()
    line = make_window().announcement_line
    assert line.counter.text() == "1/2"

    line.dismiss_all_button.click()

    assert line.isHidden()
    assert _seen(config_file) == ["newer", "a", "b", "c"]


@allure.story("Announcements")
@pytest.mark.parametrize("receiving, crashed, shown", [
    (None, False, True),
    (True, False, False),
    (False, False, True),
    (None, True, False),
])
@allure.title("With receiving={receiving} and crashed={crashed}, an announcement is shown: {shown}")
@pytest.mark.usefixtures("updating_user")
def test_announcement_waits(make_window, receiving: Optional[bool], crashed: bool, shown: bool):
    """Everything runs, then the game sends data or stops, or the web app crashes.

    Expected: the announcement is hidden while data arrives or something is wrong, and is back afterwards."""
    window = make_window()
    for mgr in window.subsystems:
        mgr._health = SubsystemHealth(AppState.RUNNING)
    window.simple_view.refresh()

    window.backend_mgr._receiving = receiving
    if crashed:
        window.web_mgr._health = SubsystemHealth(AppState.CRASHED, gave_up=True)
    window.simple_view.refresh()
    assert window.announcement_line.isHidden() is not shown

    window.backend_mgr._receiving = None
    window.web_mgr._health = SubsystemHealth(AppState.RUNNING)
    window.simple_view.refresh()
    assert not window.announcement_line.isHidden()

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

# ------------------------- CLOSE PROMPT -------------------------------------------------------------------------------

UNSAVED = "unsaved-session"
SAVING = "save-in-progress"
UNSAVED_TEXT = "Race at Baku has not been saved."
SAVE_AND_QUIT, QUIT_WITHOUT_SAVING, CANCEL = "Save and quit", "Quit without saving", "Cancel"


class FakeCore:
    """Stands in for Core behind the window's real BackendAppMgr.

    Attributes:
        answers: Blocker codes for each shutdown check, in order. The last one repeats.
        reply: What a manual save replies.
        on_save: Called on a manual save, to write its file or report a failure.
        num_saves: How many manual saves were requested.
    """

    def __init__(self, window: PngLauncherWindow, path: Path) -> None:
        self.answers: List[List[str]] = [[]]
        self.reply: Dict[str, str] = {"status": "success", "path": str(path)}
        self.on_save: Callable[[], Any] = path.touch
        self.num_saves = 0
        self._mgr = window.backend_mgr
        self._mgr.query_shutdown_blockers = self._query
        self._mgr.mgmt_request = self._save

    def _query(self, _reason: str) -> list:
        codes = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        detail = {"session_uid": 1, "session_type": "Race", "circuit": "Baku", "was_saved": False}
        return [(ShutdownBlocker(code, detail), self._mgr._shutdown_blocker_handlers[code]) for code in codes]

    def _save(self, command: str) -> Dict[str, str]:
        assert command == "manual-save"
        self.num_saves += 1
        self.on_save()
        return self.reply


@pytest.fixture
def window(make_window, app: QApplication, monkeypatch: pytest.MonkeyPatch) -> PngLauncherWindow:
    """A window that can be closed for real."""
    app.setQuitOnLastWindowClosed(False)
    monkeypatch.setattr(main_window, "save_session_stats", Mock())
    monkeypatch.setattr(close_prompt, "_POLL_SEC", 0.02)
    return make_window()


@pytest.fixture
def core(window: PngLauncherWindow, tmp_path: Path) -> FakeCore:
    """The window's Core. A manual save writes its file straight away, unless a test changes that."""
    return FakeCore(window, tmp_path / "session.pngt")


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> Dict[str, list]:
    """Answers each question with the next of "answers", and records what it said in "shown"."""
    state = {"answers": [], "shown": []}

    def _exec(box: QMessageBox) -> None:
        state["shown"].append((box.text(), box.informativeText(), {button.text() for button in box.buttons()}))
        answer = state["answers"].pop(0)
        next(button for button in box.buttons() if button.text() == answer).click()
    monkeypatch.setattr(QMessageBox, "exec", _exec)
    return state


def _pump_until(window: PngLauncherWindow, condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        window.process_events()
        time.sleep(0.01)


@allure.story("Close prompt")
@pytest.mark.parametrize("answer, closes, num_saves", [
    (SAVE_AND_QUIT, True, 1), (QUIT_WITHOUT_SAVING, True, 0), (CANCEL, False, 0)])
@allure.title("Closing with an unsaved session: {answer}")
def test_close_prompt(window, core: FakeCore, boxes, answer: str, closes: bool, num_saves: int):
    """The window is closed during a race, and the user picks one of the three buttons. The save takes a moment.

    Expected: one question that names the race. Save and quit saves, waits and closes, Quit without saving just
    closes. Cancel leaves the window open, and closing it again asks again."""
    boxes["answers"] = [answer]
    core.answers = [[UNSAVED], [SAVING], [UNSAVED]] if answer == SAVE_AND_QUIT else [[UNSAVED]]

    with allure.step("Close the window"):
        window.close()
        _pump_until(window, lambda: boxes["shown"] and not window.close_prompt.is_open)
        window.process_events()
        assert boxes["shown"] == [(UNSAVED_TEXT, "", {SAVE_AND_QUIT, QUIT_WITHOUT_SAVING, CANCEL})]
        assert window.isVisible() is not closes
        assert window.closing.is_set() is closes
        assert core.num_saves == num_saves

    if not closes:
        with allure.step("Close it again"):
            boxes["answers"] = [QUIT_WITHOUT_SAVING]
            window.close()
            _pump_until(window, lambda: not window.isVisible())
            assert len(boxes["shown"]) == 2


@allure.story("Close prompt")
@pytest.mark.parametrize("answers", [[[]], [[SAVING], [SAVING], []]], ids=["nothing", "save running"])
@allure.title("Closing without a question: {answers}")
def test_close_without_question(window, core: FakeCore, boxes, answers: List[List[str]]):
    """The window is closed when nothing would be lost, or while a save is running that ends soon after.

    Expected: it closes without a question, after the last save."""
    core.answers = answers
    window.close()
    _pump_until(window, lambda: not window.isVisible())
    assert boxes["shown"] == []
    assert core.answers == [[]]


@allure.story("Close prompt")
@pytest.mark.parametrize("failure", ["refused", "no file", "write failed"])
@allure.title("The question comes back if Save and quit fails: {failure}")
def test_failed_save(window, core: FakeCore, boxes, failure: str):
    """Save and quit, but Core refuses, the file never appears, or the .pngt next to it fails. The next try works.

    Expected: the same question with the error, then the window closes."""
    write_file = core.on_save
    def _fail() -> None:
        core.on_save = write_file
        if failure == "refused":
            core.reply = {"status": "error", "message": "disk full"}
        elif failure == "write failed":
            write_file()
            window.backend_mgr._last_save_failed = True
    good_reply, core.on_save = core.reply, _fail
    core.answers = [[UNSAVED]]
    boxes["answers"] = [SAVE_AND_QUIT, SAVE_AND_QUIT]
    get_error = window.backend_mgr.mgmt_request
    def _reply(command: str) -> Dict[str, str]:
        reply = get_error(command)
        core.reply = good_reply
        return reply
    window.backend_mgr.mgmt_request = _reply

    assert window.close_prompt.confirm_close() is True

    assert core.num_saves == 2
    assert [text for text, _, _ in boxes["shown"]] == [UNSAVED_TEXT] * 2
    assert boxes["shown"][0][1] == ""
    assert "could not be saved" in boxes["shown"][1][1]


@allure.story("Close prompt")
@allure.title("A save that never ends can be given up on")
def test_endless_save(window, core: FakeCore, boxes, monkeypatch: pytest.MonkeyPatch):
    """The window is closed while a save is running that does not end.

    Expected: the wait screen names it and "Quit anyway" closes at once. Left alone for the longest wait, it becomes
    a question, without an offer to save."""
    core.answers = [[SAVING]]
    dialog = window.close_prompt.dialog

    with allure.step("The longest wait passes"):
        monkeypatch.setattr(close_prompt, "_MAX_WAIT_SEC", 0.1)
        boxes["answers"] = [CANCEL]
        assert window.close_prompt.confirm_close() is False
        assert boxes["shown"] == [("Saving Race at Baku...", "", {QUIT_WITHOUT_SAVING, CANCEL})]
        assert not dialog.isVisible()

    with allure.step("Quit anyway"):
        monkeypatch.setattr(close_prompt, "_MAX_WAIT_SEC", 60)
        window.close()
        _pump_until(window, lambda: True)
        QTimer.singleShot(100, dialog.quit_button.click)
        _pump_until(window, lambda: not window.isVisible())
        assert len(boxes["shown"]) == 1


@allure.story("Close prompt")
@pytest.mark.parametrize("asking", [False, True])
@allure.title("A shutdown request never waits for an answer (question open: {asking})")
def test_request_shutdown(window, core: FakeCore, asking: bool):
    """The integration runner asks the launcher to shut down during a race, before or while the question is open.

    Expected: the window closes, and so does the question. The log says what was lost."""
    core.answers = [[UNSAVED]]
    window.warning_log = Mock()
    if asking:
        # The real question, whose own event loop delivers this
        QTimer.singleShot(300, window.request_shutdown)
        window.close()
    else:
        window.request_shutdown()
    _pump_until(window, lambda: not window.isVisible() and not window.close_prompt.is_open)

    assert window.close_prompt._box is None
    window.warning_log.assert_called_once_with(f"Closing without asking: {UNSAVED_TEXT}")
    assert core.num_saves == 0


@allure.story("Settings that restart Core")
@pytest.mark.parametrize("field, unsaved, answer, applied", [
    ("telemetry_port", True, "Apply anyway", True),
    ("telemetry_port", True, CANCEL, False),
    ("telemetry_port", False, None, True),
    ("udp_tyre_delta_action_code", True, None, True),
])
@allure.title("Saving {field} (unsaved session: {unsaved}, answer: {answer})")
def test_settings_restart(window, core: FakeCore, boxes, config_file: Path, monkeypatch: pytest.MonkeyPatch,
                          field: str, unsaved: bool, answer: Optional[str], applied: bool):
    """A setting is saved in the Settings window. The UDP port restarts Core, the wheel button does not.

    Expected: a question only for the port during an unsaved session. After Cancel, the file and the settings in use
    are untouched, and the Settings window still has the change as unsaved."""
    monkeypatch.setattr(main_window, "SettingsChangeTask", Mock(return_value=Mock()))
    window.thread_pool = Mock()
    window.show_success = Mock()
    core.answers = [[UNSAVED] if unsaved else []]
    boxes["answers"] = [answer]
    before = getattr(window.settings.Network, field)
    settings_window = SettingsWindow(window, window.settings, window.icons, window.on_settings_changed)
    setattr(settings_window.working_settings.Network, field, 7)

    settings_window.on_save()

    assert len(boxes["shown"]) == (answer is not None)
    expected = 7 if applied else before
    assert getattr(window.settings.Network, field) == expected
    assert _saved(config_file, "Network", field) == expected
    assert settings_window._has_unsaved_changes() is not applied
