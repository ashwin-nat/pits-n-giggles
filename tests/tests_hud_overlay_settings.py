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

"""The declarative settings an overlay lists for its popover: which tooltip each control shows."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from typing import Optional

import allure
import pytest

from apps.hud.ui.overlays.base.overlay_settings import Toggle, get_tooltip
from lib.config import HudSettings

pytestmark = allure.feature("Overlay popover settings")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Tooltip")
@allure.title("Tooltip of a control for {field} comes from the schema")
@pytest.mark.parametrize("field, schema_key", [
    ("input_overlay_default_reference", "ext_info"),
    ("timing_tower_tyre_info_mode", "tooltips"),
])
def test_config_field_tooltip(field: str, schema_key: str):
    """A control for a config field, with no tooltip of its own.

    Expected: it shows the field's ext_info, or a line per option naming the option and its tooltip."""
    text = HudSettings.model_fields[field].json_schema_extra["ui"][schema_key]
    expected = text if schema_key == "ext_info" else [f"{option}: {tip}" for option, tip in text.items()]

    assert get_tooltip(Toggle("Label", value=lambda: True, field=field)) == "\n".join(expected)


@allure.story("Tooltip")
@allure.title("field={field}, own tooltip={own} -> {expected}")
@pytest.mark.parametrize("field, own, expected", [
    (None, None, None),
    (None, "Own text", "Own text"),
    ("input_overlay_default_reference", "Own text", "Own text"),
    ("track_radar_show_track", None, None),
])
def test_own_or_no_tooltip(field: Optional[str], own: Optional[str], expected: Optional[str]):
    """Controls with and without a config field and a tooltip of their own.

    Expected: their own tooltip is used first. With none there or in the schema, there is no tooltip."""
    assert get_tooltip(Toggle("Label", value=lambda: True, field=field, tooltip=own)) == expected
