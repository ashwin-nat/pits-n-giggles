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

"""Declarative overlay settings. An overlay lists them in popover_settings(); the popover renders them.

Every value is read through a callable, so the popover can re-read them all after any change.
A control tied to a config field gets its tooltip from the schema; `tooltip` is for the others, or to override it.
"""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple, Union

from lib.config import HudSettings

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class Toggle:
    """A checkbox. With a field, a click is committed to that HUD field and on_change is not used."""
    label: str
    value: Callable[[], bool]
    on_change: Optional[Callable[[bool], None]] = None
    field: Optional[str] = None
    enabled: Callable[[], bool] = lambda: True
    tooltip: Optional[str] = None

    @classmethod
    def for_config_field(cls, name: str, label: str, value: Callable[[], bool],
                         enabled: Callable[[], bool] = lambda: True) -> "Toggle":
        """A checkbox that commits to a config field."""
        return cls(label, value, field=name, enabled=enabled)


@dataclass(frozen=True)
class Slider:
    """An integer slider, with an optional label above it.

    With a field, on_change only previews while dragging; the value is committed to that HUD field on release.
    A field slider without on_change has no preview.
    """
    label: Optional[str]
    lo: int
    hi: int
    unit: str
    value: Callable[[], int]
    on_change: Optional[Callable[[int], None]]
    enabled: Callable[[], bool] = lambda: True
    field: Optional[str] = None
    tooltip: Optional[str] = None

    @classmethod
    def for_config_field(cls, name: str, label: str, unit: str,
                         value: Callable[[], int], on_change: Optional[Callable[[int], None]] = None,
                         enabled: Callable[[], bool] = lambda: True) -> "Slider":
        """A slider that commits to a config field, with the range it declares."""
        ui = HudSettings.model_fields[name].json_schema_extra["ui"] # pylint: disable=unsubscriptable-object
        return cls(label, ui["min"], ui["max"], unit, value, on_change, enabled, field=name)


@dataclass(frozen=True)
class Choice:
    """A labelled drop-down over a HUD field's allowed values. A pick is committed to that field."""
    label: str
    options: Tuple[Any, ...]
    value: Callable[[], Any]
    field: str
    text: Callable[[Any], str] = lambda option: str(getattr(option, "value", option))
    tooltip: Optional[str] = None


@dataclass(frozen=True)
class Note:
    """A wrapped warning line, shown while visible() is true."""
    text: Callable[[], str]
    visible: Callable[[], bool]


@dataclass(frozen=True)
class Text:
    """A wrapped line of static information."""
    text: str


@dataclass(frozen=True)
class Pager:
    """A title between previous and next arrows, for settings that come in pages.

    The callbacks change what popover_settings() returns, then ask for the popover to be rebuilt.
    """
    text: str
    on_prev: Callable[[], None]
    on_next: Callable[[], None]


@dataclass(frozen=True)
class Divider:
    """A thin horizontal line between groups."""


OverlaySetting = Union[Toggle, Slider, Choice, Note, Text, Pager, Divider]

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def get_tooltip(setting: Union[Toggle, Slider, Choice]) -> Optional[str]:
    """The control's own tooltip, else its config field's ext_info and per-option tooltips, one per line."""
    if setting.tooltip or not setting.field:
        return setting.tooltip
    ui = HudSettings.model_fields[setting.field].json_schema_extra["ui"] # pylint: disable=unsubscriptable-object
    options = [f"{option}: {text}" for option, text in ui.get("tooltips", {}).items()]
    return "\n".join([*ui.get("ext_info", []), *options]) or None
