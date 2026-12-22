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

"""OverlaysIcons: the shared team logo and tyre icon lookup, with the MY_TEAM override from the HUD settings."""

import allure
import pytest

from apps.hud.ui.overlays.base.overlays_icons import OverlaysIcons
from lib.config import PngSettings

pytestmark = allure.feature("Overlays icons")


def _settings(logo=None) -> PngSettings:
    settings = PngSettings()
    settings.HUD.my_team_logo_path = str(logo) if logo else None
    return settings


@allure.story("MY_TEAM logo")
@allure.title("MY_TEAM resolves to the user's logo file when one is set")
def test_my_team_logo_override(tmp_path):
    """
    Initialises OverlaysIcons with a logo file set for MY_TEAM.

    Expected: MY_TEAM gives that file's URI, and another team keeps its own bundled logo.
    """
    logo = tmp_path / "logo.png"
    logo.touch()

    icons = OverlaysIcons(_settings(logo))

    assert icons.team_logo("MY_TEAM") == logo.as_uri()
    assert icons.team_logo("Ferrari").endswith("ferrari.svg")


@allure.story("MY_TEAM logo")
@allure.title("MY_TEAM and unknown teams get the default logo with no override")
@pytest.mark.parametrize("team", ["MY_TEAM", "__unknown__"])
def test_default_logo_without_override(team):
    """
    Initialises OverlaysIcons with no logo set.

    Expected: the team looks up the default logo.
    """
    icons = OverlaysIcons(_settings())

    assert icons.team_logo(team).endswith("default.svg")


@allure.story("Tyre icons")
@allure.title("An unknown compound gets the default tyre icon")
def test_unknown_compound_default_icon():
    """
    Looks up a compound that has no icon.

    Expected: the default tyre icon URI, not a blank value.
    """
    icons = OverlaysIcons(_settings())

    assert icons.tyre_icon("Unknown").endswith("default_tyre.svg")
    assert icons.tyre_icon("Soft").endswith(".svg")
