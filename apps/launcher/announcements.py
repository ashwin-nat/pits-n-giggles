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

"""One-time notes that point out a new feature to people who update. Add one to ANNOUNCEMENTS."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass
from enum import Enum, auto
from typing import Collection, List, Optional, Tuple

# -------------------------------------- TYPES -------------------------------------------------------------------------

class AnnouncementAction(Enum):
    """What "Show me" does."""
    HIGHLIGHT_ADVANCED_TOGGLE = auto()
    OPEN_LAP_ANALYZER_SETTINGS = auto()


@dataclass(frozen=True)
class Announcement:
    """One line in the launcher window, until the user clicks it away.

    Attributes:
        id: Saved in the user's config once seen. Never rename or reuse one
        title: Shown in bold before the text
        action: Adds a "Show me" button
    """
    id: str
    title: str
    text: str
    action: Optional[AnnouncementAction] = None

    @classmethod
    def get_all_ids(cls) -> List[str]:
        """The ids of all current announcements, oldest first."""
        return [announcement.id for announcement in ANNOUNCEMENTS]

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# Oldest first. Remove one once it is old news
ANNOUNCEMENTS: Tuple[Announcement, ...] = (
    Announcement("simple-view", "New simple view.", "Want the old layout? Turn on Advanced mode.",
                 AnnouncementAction.HIGHLIGHT_ADVANCED_TOGGLE),
    Announcement("lap-analyzer", "Lap Analyzer.",
                 "Compare laps, trace by trace, in the dashboard. On by default, with more sensors in Settings.",
                 AnnouncementAction.OPEN_LAP_ANALYZER_SETTINGS),
)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def get_unseen_announcements(seen: Collection[str]) -> List[Announcement]:
    """The announcements whose id is not in seen, oldest first."""
    return [announcement for announcement in ANNOUNCEMENTS if announcement.id not in seen]
