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

"""Modal dialog behind the launcher's "Support bundle" button: explains the bundle, takes optional attachments,
builds the zip on a worker thread behind a busy indicator."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import platform
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

import PySide6
from PySide6.QtCore import (QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QDragEnterEvent,
                           QDragMoveEvent, QDropEvent, QPainter)
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from lib.debug_bundle import (BundleCancelled, BundleEntry, build_bundle,
                              collect_attachments, total_size)
from meta.meta import APP_NAME_SNAKE

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# Chat upload limits sit around here (Discord's free tier is 25 MB).
_ATTACH_WARN_BYTES = 25 * 1024 * 1024

_INCLUDED = (
    "Launcher log (covers every part of the app)",
    "Settings file",
    "Performance stats database",
    "Basic system info (app version, operating system)",
)

_NOTE = (
    "The log may contain file paths, which can include your Windows user name. Look through the files yourself "
    "if you are unsure. Nothing is ever uploaded automatically."
)

_STYLE = """
QDialog { background-color: #252526; }
QLabel { color: #d4d4d4; background: transparent; }
QLabel#title { font-size: 16pt; font-weight: bold; color: #ffffff; }
QLabel#section { font-size: 10pt; font-weight: bold; color: #ffffff; }
QLabel#muted { color: #8a8a8a; }
QLabel#warn { color: #d7ba7d; }
QLabel#ok { font-size: 12pt; font-weight: bold; color: #4ec9b0; }
QLabel#err { font-size: 12pt; font-weight: bold; color: #f48771; }
QFrame#card { background-color: #2d2d2d; border: 1px solid #3a3a3a; border-radius: 8px; }
QPushButton {
    background-color: #3e3e3e; color: #d4d4d4; border: 1px solid #4e4e4e; border-radius: 6px; padding: 6px 14px;
}
QPushButton:hover { background-color: #4a4a4a; border-color: #5a5a5a; }
QPushButton:disabled { color: #6a6a6a; background-color: #2d2d2d; border-color: #2d2d2d; }
QPushButton#primary { background-color: #0e639c; border-color: #1177bb; color: #ffffff; }
QPushButton#primary:hover { background-color: #1177bb; }
QPushButton#primary:disabled { background-color: #2d2d2d; border-color: #2d2d2d; color: #6a6a6a; }
QTableWidget {
    background-color: #1e1e1e; color: #d4d4d4; border: 1px solid #3a3a3a; border-radius: 8px;
    gridline-color: transparent; selection-background-color: #0e639c; selection-color: #ffffff; outline: 0;
}
QTableWidget::item { padding: 4px 8px; border: none; }
QHeaderView::section {
    background-color: #2d2d2d; color: #8a8a8a; border: none; padding: 6px 8px; font-weight: bold;
}
QProgressBar { background-color: #1e1e1e; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background-color: #0e639c; border-radius: 3px; }
"""

_COL_NAME, _COL_FOLDER, _COL_SIZE = range(3)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def _fmt_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"

def _repolish(widget: QWidget):
    """Re-apply the stylesheet after an objectName change."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class _DropTable(QTableWidget):
    """Table of attachments that takes files and folders dragged in from Explorer or Finder."""

    paths_dropped = Signal(list)

    def __init__(self):
        super().__init__(0, 3)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setHorizontalHeaderLabels(["Name", "Folder", "Size"])
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setShowGrid(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_FOLDER, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_COL_SIZE, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(_COL_FOLDER, 70)
        self.setColumnWidth(_COL_SIZE, 90)

    def paintEvent(self, event):  # pylint: disable=invalid-name
        super().paintEvent(event)
        if self.rowCount() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#6a6a6a"))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, "Drop files or folders here")

    def dragEnterEvent(self, event: QDragEnterEvent):  # pylint: disable=invalid-name
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent):  # pylint: disable=invalid-name
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):  # pylint: disable=invalid-name
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.paths_dropped.emit(paths)
            event.acceptProposedAction()

class _BuildSignals(QObject):
    finished = Signal(str)   # error text, empty on success
    cancelled = Signal()

class _BuildTask(QRunnable):
    def __init__(self, dest: Path, entries: List[BundleEntry], info_header: str, cancel: threading.Event):
        super().__init__()
        self.signals = _BuildSignals()
        self._dest = dest
        self._entries = entries
        self._info_header = info_header
        self._cancel = cancel

    def run(self):
        try:
            build_bundle(self._dest, self._entries, self._info_header, self._cancel.is_set)
        except BundleCancelled:
            self.signals.cancelled.emit()
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.signals.finished.emit(str(e) or type(e).__name__)
        else:
            self.signals.finished.emit("")

class SupportBundleDialog(QDialog):
    """Asks, then builds. `fixed_entries` are always included; the user adds attachments on top."""

    def __init__(self,
                 parent: QWidget,
                 ver_str: str,
                 fixed_entries: List[BundleEntry],
                 info_lines: List[str],
                 flush_logs: Callable[[], None],
                 start_dir: str):
        super().__init__(parent)
        self._ver_str = ver_str
        self._fixed_entries = fixed_entries
        self._info_lines = info_lines
        self._flush_logs = flush_logs
        self._last_dir = start_dir
        self._data_dir = start_dir
        self._attachments: List[Path] = []
        self._cancel = threading.Event()
        self._building = False
        self._task: Optional[_BuildTask] = None
        self._dest = Path()

        self.setWindowTitle("Create support bundle")
        self.setModal(True)
        self.setMinimumWidth(600)
        self.setStyleSheet(_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        self._form = QWidget()
        form = QVBoxLayout(self._form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(14)

        title = QLabel("Create support bundle")
        title.setObjectName("title")
        form.addWidget(title)
        subtitle = QLabel("One zip file you can send to whoever is helping you.")
        subtitle.setObjectName("muted")
        form.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(4)
        included_title = QLabel("Included")
        included_title.setObjectName("section")
        card_layout.addWidget(included_title)
        for item in _INCLUDED:
            card_layout.addWidget(QLabel(f"\u2022  {item}"))
        note = QLabel(_NOTE)
        note.setObjectName("muted")
        note.setWordWrap(True)
        card_layout.addSpacing(6)
        card_layout.addWidget(note)
        form.addWidget(card)

        attach_title = QLabel("Attachments (optional)")
        attach_title.setObjectName("section")
        form.addWidget(attach_title)

        self._table = _DropTable()
        self._table.setMinimumHeight(150)
        self._table.paths_dropped.connect(self._add_paths)
        form.addWidget(self._table)

        attach_buttons = QHBoxLayout()
        for text, handler in (("Add files...", self._add_files), ("Add folder...", self._add_folder),
                              ("Remove", self._remove_selected)):
            btn = QPushButton(text)
            btn.clicked.connect(handler)
            attach_buttons.addWidget(btn)
        attach_buttons.addStretch()
        open_btn = QPushButton("Open data folder")
        open_btn.clicked.connect(self._open_data_dir)
        attach_buttons.addWidget(open_btn)
        form.addLayout(attach_buttons)

        self._size_label = QLabel()
        self._size_label.setObjectName("muted")
        self._size_label.setWordWrap(True)
        form.addWidget(self._size_label)
        layout.addWidget(self._form)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)  # busy animation, no exact progress
        self._progress.setTextVisible(False)
        self._progress.hide()
        layout.addWidget(self._progress)
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.hide()
        layout.addWidget(self._status)
        self._detail = QLabel()
        self._detail.setObjectName("muted")
        self._detail.setWordWrap(True)
        self._detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._detail.hide()
        layout.addWidget(self._detail)

        layout.addStretch()
        buttons = QHBoxLayout()
        buttons.addStretch()
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self._cancel_btn)
        self._create_btn = QPushButton("Create")
        self._create_btn.setObjectName("primary")
        self._create_btn.setDefault(True)
        self._create_btn.clicked.connect(self._on_create)
        buttons.addWidget(self._create_btn)
        layout.addLayout(buttons)

        self._refresh_size()

    # ---- attachments ----

    def _add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Attach files", self._last_dir)
        if files:
            self._last_dir = str(Path(files[0]).parent)
            self._add_paths([Path(f) for f in files])

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Attach folder", self._last_dir)
        if folder:
            self._last_dir = str(Path(folder).parent)
            self._add_paths([Path(folder)])

    def _open_data_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._data_dir))

    def _add_paths(self, paths: List[Path]):
        for path in paths:
            if path in self._attachments:
                continue
            self._attachments.append(path)
            row = self._table.rowCount()
            self._table.insertRow(row)
            name = QTableWidgetItem(path.name or str(path))
            name.setToolTip(str(path))
            folder = QTableWidgetItem("\u2713" if path.is_dir() else "")
            folder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            size = QTableWidgetItem(_fmt_size(total_size(collect_attachments([path]))))
            size.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(row, _COL_NAME, name)
            self._table.setItem(row, _COL_FOLDER, folder)
            self._table.setItem(row, _COL_SIZE, size)
        self._refresh_size()

    def _remove_selected(self):
        rows = sorted({index.row() for index in self._table.selectionModel().selectedRows()}, reverse=True)
        for row in rows:
            del self._attachments[row]
            self._table.removeRow(row)
        self._refresh_size()

    def _refresh_size(self):
        size = total_size(collect_attachments(self._attachments))
        large = size > _ATTACH_WARN_BYTES
        if not self._attachments:
            text = "No attachments"
        else:
            text = f"{len(self._attachments)} attached, {_fmt_size(size)} in total"
        if large:
            text += " - large, it may not fit in a chat upload. Consider sharing it another way."
        self._size_label.setText(text)
        self._size_label.setObjectName("warn" if large else "muted")
        _repolish(self._size_label)

    # ---- build ----

    def _show_stage(self, status: str, detail: str = "", object_name: str = "section", busy: bool = False):
        self._form.hide()
        self._status.setText(status)
        self._status.setObjectName(object_name)
        _repolish(self._status)
        self._status.show()
        self._detail.setText(detail)
        self._detail.setVisible(bool(detail))
        self._progress.setVisible(busy)
        self._create_btn.hide()
        QTimer.singleShot(0, self.adjustSize)

    def _on_create(self):
        default = Path.home() / "Desktop"
        if not default.is_dir():
            default = Path.home()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = f"png-support-{self._ver_str}-{stamp}.zip"
        dest, _ = QFileDialog.getSaveFileName(self, "Save support bundle", str(default / name), "Zip files (*.zip)")
        if not dest:
            return

        self._flush_logs()
        entries = [*self._fixed_entries, *collect_attachments(self._attachments)]
        header = "\n".join([f"{APP_NAME_SNAKE} support bundle",
                            f"Created: {datetime.now().isoformat(timespec='seconds')}",
                            f"App version: {self._ver_str}",
                            f"OS: {platform.platform()}",
                            f"Python: {platform.python_version()}",
                            f"PySide6: {PySide6.__version__}",
                            *self._info_lines])

        self._building = True
        self._dest = Path(dest)
        self._show_stage("Creating bundle...", busy=True)

        self._task = _BuildTask(self._dest, entries, header, self._cancel)
        self._task.setAutoDelete(False)
        self._task.signals.finished.connect(self._on_finished)
        self._task.signals.cancelled.connect(self._on_cancelled)
        QThreadPool.globalInstance().start(self._task)

    def _on_finished(self, error: str):
        self._building = False
        self._cancel_btn.setObjectName("primary")
        self._cancel_btn.setText("Close")
        _repolish(self._cancel_btn)
        if error:
            self._show_stage("Could not create the bundle", error, "err")
            return
        self._show_stage("Bundle created", f"{self._dest}\n\nSend this file to whoever asked for it.", "ok")
        self._reveal(self._dest)

    def _on_cancelled(self):
        self._building = False
        self.reject()

    @staticmethod
    def _reveal(path: Path):
        """Open the folder with the file selected where the OS can, else just the folder."""
        if sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{path}"])  # pylint: disable=consider-using-with
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])  # pylint: disable=consider-using-with
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def reject(self):
        """Cancel mid-build waits for the worker to delete the partial zip, then closes."""
        if self._building:
            self._cancel.set()
            self._status.setText("Cancelling...")
            self._cancel_btn.setEnabled(False)
            return
        super().reject()
