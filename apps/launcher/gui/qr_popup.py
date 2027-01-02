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

from typing import List

import qrcode
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_QR_SIZE_PX = 360
_LOGO_SHARE = 0.18      # Of the code's width. Error correction H still reads it with this much covered
_LOGO_PADDING_PX = 6

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def draw_qr_code(text: str, logo: QIcon) -> QImage:
    """A QR code of text with the logo in the centre. Always dark on white, since many cameras fail on inverted ones."""
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H)
    code.add_data(text)
    modules = code.get_matrix()     # Includes the white border

    # A whole number of pixels per module, or the edges blur
    scale = _QR_SIZE_PX // len(modules)
    size = scale * len(modules)
    image = QImage(size, size, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    for y, row in enumerate(modules):
        for x, is_dark in enumerate(row):
            if is_dark:
                painter.fillRect(x * scale, y * scale, scale, scale, QColor("black"))

    logo_size = int(size * _LOGO_SHARE)
    logo_rect = QRect((size - logo_size) // 2, (size - logo_size) // 2, logo_size, logo_size)
    pad = _LOGO_PADDING_PX
    painter.fillRect(logo_rect.adjusted(-pad, -pad, pad, pad), QColor("white"))
    painter.drawPixmap(logo_rect, logo.pixmap(logo_size, logo_size))
    painter.end()
    return image

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class QrPopup(QDialog):
    """Shows the dashboard's address as a QR code for a phone or tablet."""

    def __init__(self, parent: QWidget, urls: List[str], logo: QIcon):
        """
        Args:
            parent (QWidget): The window to open over
            urls (List[str]): The dashboard's addresses, the likeliest first. At least one
            logo (QIcon): Drawn in the centre of the code
        """
        super().__init__(parent)
        self.setWindowTitle("Open the dashboard on another device")
        self._logo = logo

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        self._code = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._code)

        self._address = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self._address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._address.setStyleSheet("font-size: 15px; font-weight: bold;")
        layout.addWidget(self._address)

        if len(urls) > 1:
            picker = QComboBox()
            picker.addItems(urls)
            picker.setStyleSheet("padding: 4px; border: 1px solid #4e4e4e; border-radius: 4px;")
            picker.currentTextChanged.connect(self._show_url)
            layout.addWidget(QLabel("Not loading on your device? Try another address of this PC:"))
            layout.addWidget(picker)

        notes = "Your phone must be on the same Wi-Fi or network as this PC."
        if urls[0].startswith("https:"):
            notes += "\nIt may show a security warning first, which you can accept."
        note_label = QLabel(notes, alignment=Qt.AlignmentFlag.AlignCenter)
        note_label.setStyleSheet("color: #a0a0a0;")
        layout.addWidget(note_label)

        close_button = QPushButton("Close")
        close_button.setStyleSheet("background-color: #3e3e3e; border-radius: 6px; padding: 7px 16px;")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button, alignment=Qt.AlignmentFlag.AlignCenter)

        self._show_url(urls[0])

    def _show_url(self, url: str):
        self._code.setPixmap(QPixmap.fromImage(draw_qr_code(url, self._logo)))
        self._address.setText(url)
