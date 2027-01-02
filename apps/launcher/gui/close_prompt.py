# MIT License
#
# Copyright (c) [2027] [Ashwin Natarajan]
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

import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QLabel, QLayout, QMessageBox,
                               QPushButton, QVBoxLayout)

from apps.launcher.subsystems import PngAppMgrBase
from apps.launcher.subsystems.base_mgr import ShutdownBlockerHandler
from lib.ipc import ShutdownBlocker

if TYPE_CHECKING:
    from apps.launcher.gui import PngLauncherWindow

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_POLL_SEC = 0.5
_MAX_WAIT_SEC = 60.0

Blockers = List[Tuple[ShutdownBlocker, ShutdownBlockerHandler]]

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class _WaitAbandoned(Exception):
    """The user chose to quit without waiting, or the launcher is shutting down regardless"""

class ShutdownDialog(QDialog):
    """Says what the launcher is busy with while it closes. Modal, and the user cannot dismiss it."""

    def __init__(self, parent: "PngLauncherWindow"):
        super().__init__(parent)
        self.setWindowTitle("Please wait")
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowCloseButtonHint)

        self._label = QLabel()
        self._label.setFont(QFont("Formula1"))
        self._label.setAlignment(Qt.AlignCenter)
        self._label.setMinimumSize(200, 50)
        self.quit_button = QPushButton("Quit anyway")
        # Or Enter, still held from the prompt before, would press it
        self.quit_button.setAutoDefault(False)

        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        layout.addWidget(self._label)
        layout.addWidget(self.quit_button)

    def show_message(self, text: str, can_quit: bool = False):
        """Show the dialog with this text

        Args:
            text: What is going on
            can_quit: Offer the "Quit anyway" button
        """
        self._label.setText(text)
        self.quit_button.setVisible(can_quit)
        self.show()

    def reject(self):
        """Ignore Esc and Alt+F4"""

class ClosePrompt:
    """Asks the user before the launcher closes, or Core restarts, if that would lose data."""

    def __init__(self, window: "PngLauncherWindow"):
        """
        Args:
            window: The launcher window. Its subsystems are the ones asked.
        """
        self._window = window
        self._executor = ThreadPoolExecutor(thread_name_prefix="close-prompt")
        self._box: Optional[QMessageBox] = None
        self._quit_anyway = False
        self.is_open = False
        self.dialog = ShutdownDialog(window)
        self.dialog.quit_button.clicked.connect(self._on_quit_anyway)

    def confirm_close(self) -> bool:
        """Wait for running saves, and ask the user about unsaved sessions. Blocks, but keeps the GUI alive.

        Returns:
            bool: True to close the launcher. False if the user cancelled, or if it is closing already.
        """
        self.is_open = True
        self._quit_anyway = False
        self.dialog.show_message("Shutting down ...")
        try:
            return self._resolve_blockers()
        except _WaitAbandoned:
            return self._quit_anyway
        finally:
            self.is_open = False
            if not self._window.closing.is_set():
                self.dialog.hide()

    def confirm_restart(self, subsystem: PngAppMgrBase) -> bool:
        """Warn the user if applying settings restarts a subsystem that has unsaved data

        Args:
            subsystem: The subsystem that would restart

        Returns:
            bool: True to go ahead, False if the user cancelled.
        """
        try:
            blockers = self._query_blockers([subsystem], "restart")
        except _WaitAbandoned:
            return False
        if not blockers:
            return True
        box = self._build_box(blockers, f"This change restarts {subsystem.DISPLAY_NAME}, so that data will be lost.")
        apply_button = box.addButton("Apply anyway", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        return self._show_box(box) is apply_button

    def log_blockers(self):
        """Log what closing now loses, for a close that nobody is there to answer for"""
        for blocker, handler in self._query_blockers(self._window.subsystems, "launcher-exit", can_abandon=False):
            self._window.warning_log(f"Closing without asking: {handler.describe(blocker.detail)}")

    def abort(self):
        """Close the question, if one is open, as if the user had cancelled"""
        if self._box:
            self._box.reject()

    def _on_quit_anyway(self):
        self._quit_anyway = True

    def _resolve_blockers(self) -> bool:
        """Body of confirm_close(). Raises _WaitAbandoned if a wait is cut short."""
        blockers, error = self._wait_for_saves(), None
        while blockers:
            # Only if it covers all of them. It never covers a save that took too long
            can_save = all(handler.remedy for _, handler in blockers)
            box = self._build_box(blockers, error)
            save_button = box.addButton("Save and quit", QMessageBox.ButtonRole.AcceptRole) if can_save else None
            quit_button = box.addButton("Quit without saving", QMessageBox.ButtonRole.DestructiveRole)
            cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(save_button or cancel_button)

            self.dialog.hide()
            clicked = self._show_box(box)
            if clicked is quit_button:
                return True
            if save_button is None or clicked is not save_button:
                return False

            error = self._save(blockers)
            if error is None:
                return True
        return True

    def _save(self, blockers: Blockers) -> Optional[str]:
        """Save everything that is unsaved, and wait until it is written

        Returns:
            Optional[str]: What went wrong, None if nothing.
        """
        self.dialog.show_message("Saving ...", can_quit=True)
        errors = self._run_in_background([handler.remedy for _, handler in blockers])
        if not any(errors):
            # The session itself is still unfinished, so it is still reported. Only the saves matter here
            if any(handler.wait for _, handler in self._wait_for_saves()):
                return "The save is taking unusually long."
            errors = [handler.get_remedy_error() for _, handler in blockers]
        return "\n".join(filter(None, errors)) or None

    def _wait_for_saves(self) -> Blockers:
        """Wait for the blockers that clear on their own

        Returns:
            Blockers: What is left. After _MAX_WAIT_SEC that includes the ones waited for.
        """
        deadline = time.monotonic() + _MAX_WAIT_SEC
        while True:
            blockers = self._query_blockers(self._window.subsystems, "launcher-exit")
            running = [handler.describe(blocker.detail) for blocker, handler in blockers if handler.wait]
            if not running or time.monotonic() > deadline:
                return blockers
            self.dialog.show_message("\n".join(running), can_quit=True)
            next_poll = time.monotonic() + _POLL_SEC
            while time.monotonic() < next_poll:
                self._pump_events()

    def _query_blockers(self, subsystems: List[PngAppMgrBase], reason: str, can_abandon: bool = True) -> Blockers:
        """Ask the subsystems, all at once, what stopping them would lose"""
        results = self._run_in_background(
            [lambda subsystem=subsystem: subsystem.query_shutdown_blockers(reason) for subsystem in subsystems],
            can_abandon)
        return [blocker for blockers in results for blocker in blockers]

    def _run_in_background(self, calls: List[Callable[[], Any]], can_abandon: bool = True) -> List[Any]:
        """Run blocking calls off the GUI thread and return their results, while the GUI stays alive"""
        futures = [self._executor.submit(call) for call in calls]
        while not all(future.done() for future in futures):
            self._pump_events(can_abandon)
        return [future.result() for future in futures]

    def _pump_events(self, can_abandon: bool = True):
        self._window.process_events()
        if can_abandon and (self._quit_anyway or self._window.closing.is_set()):
            raise _WaitAbandoned
        time.sleep(0.01)

    def _build_box(self, blockers: Blockers, note: Optional[str]) -> QMessageBox:
        """A question that lists the blockers. The caller adds the buttons"""
        box = QMessageBox(self._window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Unsaved data")
        box.setText("\n".join(handler.describe(blocker.detail) for blocker, handler in blockers))
        if note:
            box.setInformativeText(note)
        return box

    def _show_box(self, box: QMessageBox) -> Any:
        """Show the question and return the button that was clicked"""
        self._box = box
        try:
            box.exec()
        finally:
            self._box = None
        return box.clickedButton()
