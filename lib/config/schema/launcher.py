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

from typing import Any, ClassVar, Dict, List

from pydantic import BaseModel, Field

from .diff import ConfigDiffMixin

# -------------------------------------- CLASS  DEFINITIONS ------------------------------------------------------------

class AnnouncementSettings(ConfigDiffMixin, BaseModel):
    """Which one-time feature announcements the user has dismissed."""

    ui_meta: ClassVar[Dict[str, Any]] = {
        "visible" : False,
    }

    # Ids this version does not know are kept, so a downgrade and upgrade does not repeat old announcements
    seen: List[str] = Field(default_factory=list, description="Announcements already seen")


class LauncherSettings(ConfigDiffMixin, BaseModel):
    """State of the launcher window. Hidden from the Settings window, and Reset to Defaults keeps it."""

    ui_meta: ClassVar[Dict[str, Any]] = {
        "visible" : False,
    }

    advanced_mode: bool = Field(default=False, description="Advanced Mode")
    Announcements: AnnouncementSettings = Field(default_factory=AnnouncementSettings, description="Announcements")
