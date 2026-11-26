"""Cell painting for the queue table: native progress bars and a small per-row retry button."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionProgressBar, QStyleOptionViewItem

from ..core.models import Status
from . import icons, theme
from .queue_model import ITEM_ROLE

_NO_TEXT = frozenset({Status.QUEUED, Status.RETRYING, Status.WAITING_NETWORK, Status.CANCELLED})


def _paint_background(painter: QPainter, option: QStyleOptionViewItem) -> None:
    opt = QStyleOptionViewItem(option)
    opt.text = ""
    style = opt.widget.style() if opt.widget else None
    if style is not None:
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class ProgressDelegate(QStyledItemDelegate):
    """Draws the platform progress bar with the percentage inside, like torrent clients do."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        _paint_background(painter, option)
        item = index.data(ITEM_ROLE)
        if item is None:
            return
        status = item.status
        if status in (Status.DONE, Status.SKIPPED, Status.CONVERTING):
            fraction = 1.0
        elif status is Status.FAILED:
            fraction = 0.0
        else:
            fraction = max(0.0, min(item.progress / 100.0, 1.0))
        if status is Status.CONVERTING:
            text = "Converting"
        elif status is Status.FAILED or (status in _NO_TEXT and not item.progress):
            text = ""
        else:
            text = f"{fraction * 100:.1f}%"

        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(2, 2, -2, -2)
        bar.minimum = 0
        bar.maximum = 1000
        bar.progress = int(fraction * 1000)
        bar.text = text
        bar.textVisible = True
        bar.textAlignment = Qt.AlignmentFlag.AlignCenter
        bar.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Horizontal
        bar.direction = option.direction
        bar.fontMetrics = option.fontMetrics
        palette = QPalette(option.palette)
        t = theme.current()
        chunk = {
            Status.DONE: "#3f8f4e" if t.name == "dark" else "#3aa655",
            Status.SKIPPED: "#3f8f4e" if t.name == "dark" else "#3aa655",
            Status.PAUSED: "#9c7a2e" if t.name == "dark" else "#d9a441",
            Status.CONVERTING: "#6b5aa6" if t.name == "dark" else "#8b72d6",
        }.get(status)
        if chunk:
            palette.setColor(QPalette.ColorRole.Highlight, QColor(chunk))
        palette.setColor(QPalette.ColorRole.Text, QColor(t.text))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        bar.palette = palette
        widget = option.widget
        style = widget.style() if widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ProgressBar, bar, painter, widget)


class RetryButtonDelegate(QStyledItemDelegate):
    """A small icon button shown on failed/cancelled rows."""

    clicked = Signal(int)

    @staticmethod
    def _button_rect(option: QStyleOptionViewItem) -> QRect:
        size = min(option.rect.height() - 2, 20)
        rect = option.rect
        return QRect(rect.center().x() - size // 2, rect.center().y() - size // 2, size, size)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        _paint_background(painter, option)
        item = index.data(ITEM_ROLE)
        if item is None or not item.can_retry:
            return
        button = self._button_rect(option)
        if option.state & QStyle.StateFlag.State_MouseOver:
            painter.save()
            painter.setPen(QPen(QColor(theme.current().border)))
            painter.setBrush(QColor(theme.current().button))
            painter.drawRect(button.adjusted(0, 0, -1, -1))
            painter.restore()
        icons.icon("retry").paint(painter, button.adjusted(2, 2, -2, -2))

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            item = index.data(ITEM_ROLE)
            if item is not None and item.can_retry and self._button_rect(option).contains(event.position().toPoint()):
                self.clicked.emit(index.row())
                return True
        return super().editorEvent(event, model, option, index)


class MiddleElideDelegate(QStyledItemDelegate):
    """Shortens long paths in the middle so both the drive and the file/folder name stay visible."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().initStyleOption(option, index)
        option.textElideMode = Qt.TextElideMode.ElideMiddle
