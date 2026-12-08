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

from typing import Any, Dict, FrozenSet, Set

from lib.config import PngSettings

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class SettingsStore:
    """The HUD's live copy of the settings, and which HUD fields were edited in it. Not thread safe."""

    def __init__(self, settings: PngSettings):
        self._settings = settings
        self._edited: Set[str] = set()

    @property
    def settings(self) -> PngSettings:
        """The current settings. Replaced, never mutated, by commit()."""
        return self._settings

    def commit(self, changes: Dict[str, Any]) -> FrozenSet[str]:
        """Apply new values to HUD fields.

        Args:
            changes: HUD field name to new value

        Returns:
            The names whose value actually changed

        Raises:
            ValidationError: The result is invalid; nothing is applied
        """
        new_settings = self._settings.with_overlay_changes({}, changes)
        changed = frozenset(self._settings.HUD.diff(new_settings.HUD, list(changes)))
        self._settings = new_settings
        self._edited |= changed
        return changed

    def edited_fields(self) -> Dict[str, Any]:
        """Every HUD field commit() has changed, with its current value."""
        return {name: getattr(self._settings.HUD, name) for name in self._edited}
