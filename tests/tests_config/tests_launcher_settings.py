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

# pylint: skip-file

"""The Launcher section: launcher window state that the user never edits in the Settings window."""

import json

import allure
import pytest

from lib.config import LauncherSettings, PngSettings, load_config_from_json

pytestmark = allure.feature("LauncherSettings")

@pytest.fixture
def config_path(tmp_path):
    return tmp_path / "config.json"

@allure.story("Defaults")
@allure.title("A config without the Launcher section loads with simple mode and no announcements seen")
def test_default_values(config_path):
    """
    Loads a config written before the Launcher section existed.

    Expected: advanced mode is off, nothing is marked seen, the other values are kept, and the section is now on disk.
    """
    config_path.write_text(json.dumps({"Network": {"telemetry_port": 12345}}), encoding="utf-8")

    settings = load_config_from_json(str(config_path))

    assert settings.Launcher.advanced_mode is False
    assert settings.Launcher.Announcements.seen == []
    assert settings.Network.telemetry_port == 12345
    assert json.loads(config_path.read_text(encoding="utf-8"))["Launcher"] == {
        "advanced_mode": False, "Announcements": {"seen": []}}

@allure.story("Announcements")
@allure.title("Announcement ids this version does not know are kept")
def test_unknown_announcement_ids_kept(config_path):
    """
    Loads a config whose seen list has an id that no version has used.

    Expected: the id is still there after the load, in memory and on disk.
    """
    seen = ["from-a-newer-version", "simple-view"]
    config_path.write_text(json.dumps({"Launcher": {"Announcements": {"seen": seen}}}), encoding="utf-8")

    assert load_config_from_json(str(config_path)).Launcher.Announcements.seen == seen
    assert json.loads(config_path.read_text(encoding="utf-8"))["Launcher"]["Announcements"]["seen"] == seen

@allure.story("Bad value isolation")
@allure.title("A bad seen list ({seen}) resets only that list")
@pytest.mark.parametrize("seen", [["simple-view", 5], [None, {}], "simple-view", None])
def test_bad_seen_resets_only_the_list(config_path, seen):
    """
    Loads a config with advanced mode on and a seen list that has bad entries, or is not a list.

    Expected: the list is emptied and advanced mode stays on.
    """
    config_path.write_text(json.dumps({"Launcher": {"advanced_mode": True, "Announcements": {"seen": seen}}}),
                           encoding="utf-8")

    launcher = load_config_from_json(str(config_path)).Launcher

    assert launcher.Announcements.seen == []
    assert launcher.advanced_mode is True

@allure.story("Overlay saves")
@allure.title("Saving an overlay change keeps the Launcher section")
def test_overlay_changes_keep_launcher():
    """
    Applies an overlay setting change to settings with advanced mode on.

    Expected: the copy that gets saved still has advanced mode on.
    """
    settings = PngSettings(Launcher=LauncherSettings(advanced_mode=True))

    assert settings.with_overlay_changes({}, {}).Launcher.advanced_mode is True
