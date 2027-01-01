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
"""The launcher window's own config section: who writes it, and who must leave it alone. The methods run on stub
windows, so no QApplication is needed."""

from types import SimpleNamespace
from unittest.mock import Mock

import allure
import pytest
from PySide6.QtWidgets import QMessageBox

from apps.launcher.gui.main_window import PngLauncherWindow
from apps.launcher.gui.settings import SettingsWindow
from lib.config import (AnnouncementSettings, LauncherSettings, NetworkSettings,
                        PngSettings, load_config_from_json)

pytestmark = allure.feature("Launcher window settings")

# ----------------------------------------------------------------------------------------------------------------------

@pytest.fixture(name="launcher")
def _launcher() -> LauncherSettings:
    return LauncherSettings(advanced_mode=True, Announcements=AnnouncementSettings(seen=["simple-view"]))


@allure.story("Reset to Defaults")
@allure.title("Reset to Defaults keeps the Launcher section")
def test_reset_keeps_launcher_section(monkeypatch, launcher):
    """
    Confirms Reset to Defaults with a changed port, advanced mode on and one announcement seen.

    Expected: the port is back at its default and the Launcher section is unchanged.
    """
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog = Mock(working_settings=PngSettings(Network=NetworkSettings(telemetry_port=12345), Launcher=launcher))

    SettingsWindow.on_reset(dialog)

    assert dialog.working_settings == PngSettings(Launcher=launcher)


@allure.story("Saving")
@allure.title("Saving the Launcher section updates the file and every manager's copy")
def test_save_launcher_settings(tmp_path, launcher):
    """
    Saves a new Launcher section on a window with two managers and a changed port.

    Expected: the window, both managers and the file have the new section, and the port is kept.
    """
    path = str(tmp_path / "config.json")
    settings = PngSettings(Network=NetworkSettings(telemetry_port=12345))
    window = Mock(settings=settings, config_file_path=path,
                  subsystems=[SimpleNamespace(curr_settings=settings) for _ in range(2)])
    window.update_settings = lambda new: PngLauncherWindow.update_settings(window, new)
    window.save_settings_to_disk = lambda new: PngLauncherWindow.save_settings_to_disk(window, new)

    PngLauncherWindow.save_launcher_settings(window, launcher)

    expected = PngSettings(Network=NetworkSettings(telemetry_port=12345), Launcher=launcher)
    assert window.settings == expected
    assert [mgr.curr_settings for mgr in window.subsystems] == [expected, expected]
    assert load_config_from_json(path) == expected
