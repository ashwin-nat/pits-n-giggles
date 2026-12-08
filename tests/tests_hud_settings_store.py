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

"""The HUD's live settings store: what an overlay popover commit applies, rejects and reports back on lock."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import allure
import pytest
from pydantic import ValidationError

from apps.hud.ui.infra.settings_store import SettingsStore
from lib.config import PngSettings

pytestmark = allure.feature("HUD settings store")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Commit")
@allure.title("A commit applies the value and reports the field as changed and edited")
def test_commit_applies_value():
    """
    Commits a new radar range to a store holding default settings.

    Expected: the field is reported as changed, the store's settings and edited fields carry the new value, and the
    original settings object is untouched.
    """
    original = PngSettings()
    default = original.HUD.track_radar_range_m
    store = SettingsStore(original)

    changed = store.commit({"track_radar_range_m": 30})

    assert changed == {"track_radar_range_m"}
    assert store.settings.HUD.track_radar_range_m == 30
    assert store.edited_fields() == {"track_radar_range_m": 30}
    assert original.HUD.track_radar_range_m == default


@allure.story("Commit")
@allure.title("Committing the current value changes and edits nothing")
def test_commit_current_value():
    """
    Commits the value a field already has, as releasing a slider where it started does.

    Expected: nothing is reported as changed and the edited fields stay empty.
    """
    store = SettingsStore(PngSettings())

    changed = store.commit({"circuit_info_length": store.settings.HUD.circuit_info_length})

    assert not changed
    assert not store.edited_fields()


@allure.story("Commit")
@allure.title("An invalid commit is rejected as a whole")
def test_commit_invalid():
    """
    Commits a valid radar idle opacity together with a radar range above its maximum.

    Expected: a ValidationError, with the settings neither replaced nor modified, and nothing marked as edited.
    """
    store = SettingsStore(PngSettings())
    before = store.settings

    with pytest.raises(ValidationError):
        store.commit({"track_radar_idle_opacity": 55, "track_radar_range_m": 999})

    assert store.settings is before
    assert store.settings == PngSettings()
    assert not store.edited_fields()


@allure.story("Edited fields")
@allure.title("Edited fields keep every changed field at its latest value")
def test_edited_fields_accumulate():
    """
    Changes one field twice, another once, then returns the first to its default.

    Expected: both fields are listed with their latest values, so a lock after an earlier save still writes the
    return to the default.
    """
    store = SettingsStore(PngSettings())
    default = store.settings.HUD.track_radar_range_m

    store.commit({"track_radar_range_m": 30})
    store.commit({"circuit_info_length": 900})
    store.commit({"track_radar_range_m": default})

    assert store.edited_fields() == {"track_radar_range_m": default, "circuit_info_length": 900}
