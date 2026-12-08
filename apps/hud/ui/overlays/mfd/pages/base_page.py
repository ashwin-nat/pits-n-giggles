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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from pathlib import Path
from typing import FrozenSet, List, Optional

from PySide6.QtQuick import QQuickItem

from apps.hud.ui.overlays.base.overlay_settings import OverlaySetting
from apps.hud.ui.overlays.base.qml_bridge import QmlBridge
from lib.config import OverlayId, PngSettings
from lib.logger import PngLogger

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class MfdPageBase(QmlBridge):
    """Hostable page content: business logic plus a diff-cached bridge to the
    active page QML item. Pages own no window and no transport — they receive
    events exclusively from their host (MfdOverlay or StandalonePageHost)
    calling dispatch_event.

    Concrete pages subclass this and define KEY, PAGE_QML_FILE, OVERLAY_ID.
    Per-page config is plain typed __init__ args, set before calling
    super().__init__ (which runs setup_page).
    """

    KEY: str = ""
    PAGE_QML_FILE: Path = ""
    OVERLAY_ID: Optional[OverlayId] = None  # window identity used when hosted by StandalonePageHost
    STANDALONE_TITLE_FIELD: str = ""  # HUD field toggling the standalone title bar; required to run standalone
    CONFIG_FIELDS: FrozenSet[str] = frozenset()  # HUD fields on_settings_changed() applies

    @classmethod
    def from_settings(cls, settings: PngSettings, logger: PngLogger) -> "MfdPageBase":  # pylint: disable=unused-argument
        """Construct this page from app settings.

        Default: no page-specific config, just cls(logger). Pages whose __init__
        takes settings-derived kwargs override this, so MfdOverlay and
        OverlaysMgr both build the page the same way instead of each
        duplicating "which settings does this page need" separately.
        """
        return cls(logger)

    def __init__(self, logger: PngLogger):
        assert self.KEY, "KEY must be set in subclass"
        assert self.PAGE_QML_FILE, "PAGE_QML_FILE must be set in subclass"
        assert Path(self.PAGE_QML_FILE).exists(), f"PAGE_QML_FILE does not exist: {self.PAGE_QML_FILE}"

        QmlBridge.__init__(self)
        self._page_item = None
        self.logger = logger

        self.setup_page()

    # ------------------------------------------------------------------
    # QmlBridge: _qml_target implementation
    # ------------------------------------------------------------------
    @property
    def _qml_target(self):
        return self._page_item

    # ------------------------------------------------------------------
    # Abstract hook
    # ------------------------------------------------------------------
    def setup_page(self) -> None:
        """Initialise page state and register event handlers. Must be overridden in subclasses.

        Called at the end of __init__ — subclasses must set their config fields
        before calling super().__init__.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def custom_popover_settings(self) -> List[OverlaySetting]:
        """Page settings, shown in the popover of whichever window hosts the page. None by default."""
        return []

    def on_settings_changed(self, settings: PngSettings, changed: FrozenSet[str]):
        """Apply new values of CONFIG_FIELDS. Called when any of them changes, whether the page is active or not.

        Args:
            settings: The new settings
            changed: Names of the changed HUD fields, including ones this page does not read
        """

    # ------------------------------------------------------------------
    # Page lifecycle
    # ------------------------------------------------------------------
    def _on_page_activated(self, item: QQuickItem):
        """Internal activation — stores item, clears prop cache, then calls the public hook."""
        self._page_item = item
        self._on_target_changed()  # clears _props cache for the fresh item
        self._stats.track_event("__LIFECYCLE__", "activated")
        self.logger.debug("%s | Page activated", self.KEY)
        self.on_page_activated()

    def on_page_activated(self):
        """Called when the page becomes active. Override in subclasses with @final."""

    def _on_page_deactivated(self):
        """Internal deactivation — clears state, then calls the public hook."""
        self._page_item = None
        self._stats.track_event("__LIFECYCLE__", "deactivated")
        self.logger.debug("%s | Page deactivated", self.KEY)
        self.on_page_deactivated()

    def on_page_deactivated(self):
        """Called when the page becomes deactivated. Override in subclasses with @final."""

    @property
    def is_active(self) -> bool:
        return self._page_item is not None
