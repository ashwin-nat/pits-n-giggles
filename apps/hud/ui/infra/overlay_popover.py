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

import html
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QFont, QGuiApplication, QHideEvent
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QSlider, QToolButton, QVBoxLayout,
                               QWidget)

from lib.logger import PngLogger

from ..overlays import BaseOverlay
from ..overlays.base.overlay_settings import (Choice, Divider, Note,
                                              OverlaySetting, Pager, Slider,
                                              Text, Toggle, get_tooltip)

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class _LabelRow(QWidget):
    """A label or checkbox, followed by an info icon if there is a tooltip. Hovering either shows it."""

    def __init__(self, parent: QWidget, label: QWidget, tooltip: Optional[str]):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(label)
        if tooltip:
            icon = QLabel("ⓘ", self)
            icon.setCursor(Qt.CursorShape.WhatsThisCursor)
            layout.addWidget(icon)
            # Rich text, because Qt does not wrap a plain text tooltip
            rich_text = f"<qt>{html.escape(tooltip).replace('\n', '<br>')}</qt>"
            label.setToolTip(rich_text)
            icon.setToolTip(rich_text)
        layout.addStretch()


class _ToggleRow(_LabelRow):
    """A checkbox."""

    def __init__(self, parent: QWidget, setting: Toggle):
        self.box = QCheckBox(setting.label)
        super().__init__(parent, self.box, get_tooltip(setting))


class _SliderRow(QWidget):
    """An optional label above a slider and its value text."""

    def __init__(self, parent: QWidget, setting: Slider):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        tooltip = get_tooltip(setting)
        assert setting.label or not tooltip, "A slider needs a label to show its tooltip on"
        if setting.label:
            layout.addWidget(_LabelRow(self, QLabel(setting.label), tooltip))

        row = QHBoxLayout()
        row.setSpacing(8)
        self._unit = setting.unit
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(setting.lo, setting.hi)
        self._text = QLabel(self)
        self._text.setMinimumWidth(52)
        self._text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider.valueChanged.connect(self._show_value)
        row.addWidget(self.slider, 1)
        row.addWidget(self._text)
        layout.addLayout(row)

    def set_value(self, value: int):
        """Show value without emitting valueChanged."""
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self._show_value(self.slider.value())

    def _show_value(self, value: int):
        self._text.setText(f"{value}{self._unit}")


class _ChoiceRow(QWidget):
    """A label above a drop-down."""

    def __init__(self, parent: QWidget, setting: Choice):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(_LabelRow(self, QLabel(setting.label), get_tooltip(setting)))
        self.combo = QComboBox(self)
        self.combo.addItems([setting.text(option) for option in setting.options])
        layout.addWidget(self.combo)


class _PagerRow(QWidget):
    """A title between previous and next arrows."""

    def __init__(self, parent: QWidget, setting: Pager):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.prev_button = self._make_arrow(Qt.ArrowType.LeftArrow, setting.on_prev)
        self.next_button = self._make_arrow(Qt.ArrowType.RightArrow, setting.on_next)
        title = QLabel(setting.text, self)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.prev_button)
        layout.addWidget(title, 1)
        layout.addWidget(self.next_button)

    def _make_arrow(self, arrow: Qt.ArrowType, on_click: Callable[[], None]) -> QToolButton:
        button = QToolButton(self)
        button.setArrowType(arrow)
        button.clicked.connect(on_click)
        return button


class OverlayPopover(QWidget):
    """Popup that renders an overlay's popover_settings() and applies every change live.

    Usage: `popover.open_for(overlay, global_pos)`; `refresh(overlay)` after a value changes from elsewhere,
    `rebuild(overlay)` after the list of settings does.
    Clicking outside closes it (Qt.Popup). Settings tied to a config field are passed to commit.
    """

    _STYLE = """
        QWidget#OverlayPopoverInner {
            background-color: rgba(32, 32, 32, 255);
            border: 1px solid #E10600;
            border-radius: 8px;
        }
        QLabel, QCheckBox {
            color: white;
            font-family: "Formula1";
            font-size: 14px;
            background: transparent;
        }
        QLabel#OverlayPopoverTitle {
            font-size: 16px;
        }
        QToolButton {
            color: white;
            background-color: #1e1e1e;
            border: 1px solid #8a8a8a;
            border-radius: 3px;
            padding: 3px 8px;
        }
        QToolButton:hover {
            border: 1px solid #E10600;
        }
        QLabel#OverlayPopoverNote {
            color: #F5B400;
            font-size: 12px;
        }
        QLabel#OverlayPopoverText {
            color: #a0a0a0;
            font-size: 12px;
        }
        QFrame#OverlayPopoverDivider {
            background-color: rgba(255, 255, 255, 40);
            border: none;
        }
        QCheckBox::indicator {
            width: 14px;
            height: 14px;
            border: 1px solid #8a8a8a;
            border-radius: 3px;
            background-color: #1e1e1e;
        }
        QCheckBox::indicator:checked {
            border: 1px solid #E10600;
            background-color: #E10600;
        }
        QCheckBox:disabled, QLabel:disabled {
            color: rgba(255, 255, 255, 110);
        }
        QComboBox {
            color: white;
            font-family: "Formula1";
            font-size: 14px;
            background-color: #1e1e1e;
            border: 1px solid #8a8a8a;
            border-radius: 3px;
            padding: 2px 6px;
        }
        QComboBox QAbstractItemView {
            color: white;
            background-color: #1e1e1e;
            selection-background-color: #E10600;
        }
        QSlider::groove:horizontal {
            border: 1px solid #3e3e3e;
            height: 6px;
            background-color: #1e1e1e;
            border-radius: 3px;
        }
        QSlider::handle:horizontal {
            background-color: #E10600;
            border: 1px solid #E10600;
            width: 16px;
            margin: -6px 0;
            border-radius: 8px;
        }
        QSlider::handle:horizontal:disabled {
            background-color: #5a5a5a;
            border: 1px solid #5a5a5a;
        }
        /* Same look as the tooltips in the launcher's Settings window */
        QToolTip {
            font-family: "Tahoma";
            font-size: 11pt;
            background-color: #1e1e1e;
            color: #d4d4d4;
            border: 1px solid #555555;
            padding: 4px;
        }
    """

    def __init__(self, logger: PngLogger, commit: Callable[[Dict[str, Any]], None]):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(280)
        self._logger = logger
        self._commit = commit
        self._overlay: Optional[BaseOverlay] = None
        self._rendered: List[Tuple[OverlaySetting, QWidget]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._inner = QWidget(self)
        self._inner.setObjectName("OverlayPopoverInner")
        outer.addWidget(self._inner)

        self._layout = QVBoxLayout(self._inner)
        self._layout.setContentsMargins(14, 12, 14, 14)
        self._layout.setSpacing(10)
        self._title = QLabel(self._inner)
        self._title.setObjectName("OverlayPopoverTitle")
        self._title.setFont(QFont("Formula1"))
        self._layout.addWidget(self._title)

        self.setStyleSheet(self._STYLE)

    def open_for(self, overlay: BaseOverlay, global_pos: QPoint):
        """Render overlay's settings and show the popover at global_pos, kept on that screen."""
        self._logger.debug("%s | Opening overlay popover at (%d, %d)",
                           overlay.OVERLAY_ID, global_pos.x(), global_pos.y())
        self._overlay = overlay
        self._title.setText(overlay.OVERLAY_ID.display_name)
        self._render(overlay.popover_settings())
        self.move(self._clamped_pos(global_pos))
        self.show()

    def refresh(self, overlay: BaseOverlay):
        """Re-read every value if open on overlay, so it never shows state changed elsewhere."""
        if self.isVisible() and overlay is self._overlay:
            self._sync()

    def rebuild(self, overlay: BaseOverlay):
        """Render the settings again if open on overlay. A drag still in progress is committed."""
        if self.isVisible() and overlay is self._overlay:
            self._commit_drags()
            self._render(overlay.popover_settings())

    def hideEvent(self, event: QHideEvent):
        """Log the close: an outside click, or the lock. A drag still in progress is committed."""
        self._logger.debug("%s | Overlay popover closed", self._overlay.OVERLAY_ID)
        self._commit_drags()
        super().hideEvent(event)

    # ---------------------------------------------------------
    def _commit_drags(self):
        """Commit a held slider, whose release would otherwise never arrive."""
        for setting, widget in self._rendered:
            if isinstance(setting, Slider) and setting.field and widget.slider.isSliderDown():
                self._commit({setting.field: widget.slider.value()})

    def _render(self, settings: List[OverlaySetting]):
        for _setting, widget in self._rendered:
            self._layout.removeWidget(widget)
            widget.hide()  # deleteLater() waits for the event loop; until then it would still paint and take input
            widget.deleteLater()
        self._rendered = [(setting, self._make_widget(setting)) for setting in settings]
        for _setting, widget in self._rendered:
            self._layout.addWidget(widget)
            widget.show()  # On an open popover Qt shows it later, and _sync() would size without it
        self._sync()

    def _make_widget(self, setting: OverlaySetting) -> QWidget:
        if isinstance(setting, Toggle):
            toggle = _ToggleRow(self._inner, setting)
            toggle.box.toggled.connect(lambda on: self._on_toggled(setting, on))
            return toggle
        if isinstance(setting, Slider):
            row = _SliderRow(self._inner, setting)
            row.slider.valueChanged.connect(lambda v: self._on_slider_value(setting, row.slider, v))
            if setting.field:
                row.slider.sliderReleased.connect(lambda: self._on_slider_released(setting, row.slider))
            return row
        if isinstance(setting, Choice):
            choice = _ChoiceRow(self._inner, setting)
            # activated, not currentIndexChanged: only the user's picks, never _sync()
            choice.combo.activated.connect(lambda i: self._on_chosen(setting, i))
            return choice
        if isinstance(setting, Pager):
            return _PagerRow(self._inner, setting)
        if isinstance(setting, Note):
            return self._make_wrapped_label("OverlayPopoverNote")
        if isinstance(setting, Text):
            label = self._make_wrapped_label("OverlayPopoverText")
            label.setText(setting.text)
            label.setFixedHeight(label.heightForWidth(label.width()))
            return label
        assert isinstance(setting, Divider), f"Unknown overlay setting {setting!r}"
        line = QFrame(self._inner)
        line.setObjectName("OverlayPopoverDivider")
        line.setFixedHeight(1)
        return line

    def _make_wrapped_label(self, object_name: str) -> QLabel:
        """A full-width wrapped label. Fix its height with heightForWidth() once it has its text."""
        label = QLabel(self._inner)
        label.setObjectName(object_name)
        label.setWordWrap(True)
        # Fixed width and height, measured with the stylesheet font: a wrapped label's height otherwise depends
        # on a width Qt only settles later, so the first resize comes out short
        label.ensurePolished()
        margins = self._layout.contentsMargins()
        label.setFixedWidth(self.width() - margins.left() - margins.right())
        return label

    def _on_toggled(self, setting: Toggle, on: bool):
        if setting.field:
            self._commit({setting.field: on})
        else:
            setting.on_change(on)
        self._sync()

    def _on_chosen(self, setting: Choice, index: int):
        self._commit({setting.field: setting.options[index]})
        self._sync()

    def _on_slider_value(self, setting: Slider, slider: QSlider, value: int):
        if setting.on_change:
            setting.on_change(value)
        elif slider.isSliderDown():
            return  # Nothing previews the value, so _sync() would snap the handle back
        # Wheel, keys and track clicks never press the handle, so no release follows them
        if setting.field and not slider.isSliderDown():
            self._commit({setting.field: value})
        self._sync()

    def _on_slider_released(self, setting: Slider, slider: QSlider):
        self._commit({setting.field: slider.value()})
        self._sync()

    def _sync(self):
        """Re-read every setting into its widget: values, enabled state, note visibility."""
        for setting, widget in self._rendered:
            if isinstance(setting, Toggle):
                widget = cast(_ToggleRow, widget)
                widget.box.blockSignals(True)
                widget.box.setChecked(setting.value())
                widget.box.blockSignals(False)
                widget.box.setEnabled(setting.enabled())
            elif isinstance(setting, Choice):
                widget = cast(_ChoiceRow, widget)
                widget.combo.setCurrentIndex(setting.options.index(setting.value()))
            elif isinstance(setting, Slider):
                widget = cast(_SliderRow, widget)
                widget.set_value(setting.value())
                widget.setEnabled(setting.enabled())
            elif isinstance(setting, Note):
                widget = cast(QLabel, widget)
                widget.setText(setting.text())
                widget.setFixedHeight(widget.heightForWidth(widget.width()))
                widget.setVisible(setting.visible())
        # Activate now: the minimum height a shown note set only drops on the next (deferred) layout pass
        self._layout.activate()
        self.layout().activate()
        self.adjustSize()
        if self.isVisible():
            # A note appearing grows it downwards, possibly past the screen edge
            self.move(self._clamped_pos(self.pos()))

    def _clamped_pos(self, global_pos: QPoint) -> QPoint:
        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        area: QRect = screen.availableGeometry()
        x = min(max(global_pos.x(), area.left()), area.right() - self.width())
        y = min(max(global_pos.y(), area.top()), area.bottom() - self.height())
        return QPoint(x, y)
