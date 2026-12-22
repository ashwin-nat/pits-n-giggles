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

from collections import defaultdict
from pathlib import Path

from lib.assets_loader import load_team_logos_uri_dict, load_tyre_icons_uri_dict
from lib.config import PngSettings

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class OverlaysIcons:
    """Team logo and tyre icon URIs shared by every overlay and MFD page, with the user's overrides applied.

    OverlaysMgr builds one instance at startup and passes it to every overlay and page, which only look icons up.
    """

    def __init__(self, settings: PngSettings):
        logo = settings.HUD.my_team_logo_path
        self._team_logos: defaultdict[str, str] = load_team_logos_uri_dict(my_team_logo=Path(logo) if logo else None)
        self._tyre_icons: defaultdict[str, str] = load_tyre_icons_uri_dict()

    def team_logo(self, team: str) -> str:
        """File URI of the logo for a team name; unknown teams get the default logo."""
        return self._team_logos[team]

    def tyre_icon(self, compound: str) -> str:
        """File URI of the icon for a visual tyre compound; unknown compounds get the default icon."""
        return self._tyre_icons[compound]
