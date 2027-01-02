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

from PySide6.QtCore import Qt, Signal, SignalInstance
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from apps.launcher.announcements import Announcement

from .simple_view import STYLESHEET

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class AnnouncementLine(QFrame):
    """Shows one announcement at a time. The window decides which one, when, and what the buttons do."""

    show_me_clicked = Signal()
    got_it_clicked = Signal()
    dismiss_all_clicked = Signal()

    def __init__(self):
        super().__init__(objectName="card")
        self.setStyleSheet(STYLESHEET)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(8)
        self._text = QLabel(wordWrap=True)
        layout.addWidget(self._text, stretch=1)
        self.counter = QLabel()
        self.counter.setProperty("role", "muted")
        layout.addWidget(self.counter)
        self.show_me_button = self._add_button("Show me", self.show_me_clicked)
        self.got_it_button = self._add_button("Got it", self.got_it_clicked)
        self.dismiss_all_button = self._add_button("Dismiss all", self.dismiss_all_clicked)

    def _add_button(self, text: str, clicked: SignalInstance) -> QPushButton:
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(clicked)
        self.layout().addWidget(button)
        return button

    def set_announcement(self, announcement: Announcement, number: int, total: int):
        """Show an announcement, the number-th of total. The last one has nothing after it to dismiss."""
        self._text.setText(f"<b>{announcement.title}</b> {announcement.text}")
        self.counter.setText(f"{number}/{total}")
        self.counter.setVisible(total > 1)
        self.show_me_button.setVisible(announcement.action is not None)
        self.dismiss_all_button.setVisible(number < total)
