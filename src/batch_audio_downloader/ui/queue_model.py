"""Table model exposing the queue manager's items to a QTableView."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from ..core.models import DownloadItem, Status
from ..core.queue import QueueManager
from . import theme
from .formatting import format_duration, format_speed

(
    COL_INDEX,
    COL_TITLE,
    COL_STATUS,
    COL_PROGRESS,
    COL_SPEED,
    COL_ETA,
    COL_OUTPUT,
    COL_MESSAGE,
    COL_ACTION,
) = range(9)
HEADERS = ["#", "Title", "Status", "Progress", "Speed", "ETA", "Output", "Message", ""]
#: Default widths (logical pixels); the title column stretches.
DEFAULT_WIDTHS = {
    COL_INDEX: 36,
    COL_STATUS: 104,
    COL_PROGRESS: 120,
    COL_SPEED: 78,
    COL_ETA: 52,
    COL_OUTPUT: 220,
    COL_MESSAGE: 260,
    COL_ACTION: 26,
}
ITEM_ROLE = Qt.ItemDataRole.UserRole + 1

_SHOW_RATE = frozenset({Status.DOWNLOADING})
_RIGHT = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
_LEFT = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def output_text(item: DownloadItem) -> str:
    if item.output_path:
        return Path(item.output_path).name
    if item.options is not None and item.options.dest_dir:
        return item.options.dest_dir
    return ""


class QueueModel(QAbstractTableModel):
    def __init__(self, manager: QueueManager, parent=None):
        super().__init__(parent)
        self._manager = manager
        manager.rows_about_to_insert.connect(lambda first, last: self.beginInsertRows(QModelIndex(), first, last))
        manager.rows_inserted.connect(self._rows_inserted)
        manager.rows_about_to_remove.connect(lambda first, last: self.beginRemoveRows(QModelIndex(), first, last))
        manager.rows_removed.connect(self._rows_removed)
        manager.item_changed.connect(self._row_changed)
        manager.paused_changed.connect(lambda _paused: self.refresh())

    def _rows_inserted(self) -> None:
        self.endInsertRows()

    def _rows_removed(self) -> None:
        self.endRemoveRows()
        self.refresh()  # row numbers below the removed row changed

    def _row_changed(self, row: int) -> None:
        if 0 <= row < len(self._manager.items):
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(HEADERS) - 1))

    def refresh(self) -> None:
        if self._manager.items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._manager.items) - 1, len(HEADERS) - 1))

    def item_at(self, row: int) -> DownloadItem | None:
        items = self._manager.items
        return items[row] if 0 <= row < len(items) else None

    # -- Qt API --

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._manager.items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _RIGHT if section in (COL_INDEX, COL_SPEED, COL_ETA) else _LEFT
        if role == Qt.ItemDataRole.ToolTipRole and section == COL_ACTION:
            return "Retry"
        return None

    def status_text(self, item: DownloadItem) -> str:
        if item.status is Status.QUEUED and self._manager.is_paused:
            return "Queued (paused)"
        return item.status.value

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.item_at(index.row())
        if item is None:
            return None
        col = index.column()
        if role == ITEM_ROLE:
            return item
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_INDEX:
                return str(index.row() + 1)
            if col == COL_TITLE:
                return item.display_title
            if col == COL_STATUS:
                return self.status_text(item)
            if col == COL_PROGRESS:
                return f"{item.progress:.1f}%"
            if col == COL_SPEED:
                return format_speed(item.speed) if item.status in _SHOW_RATE else ""
            if col == COL_ETA:
                return format_duration(item.eta) if item.status in _SHOW_RATE and item.eta is not None else ""
            if col == COL_OUTPUT:
                return output_text(item)
            if col == COL_MESSAGE:
                return item.message
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_TITLE:
                lines = [item.display_title]
                if item.title:
                    lines.append(item.url)
                return "\n".join(lines)
            if col == COL_OUTPUT:
                return item.output_path or (item.options.dest_dir if item.options else None)
            if col == COL_MESSAGE and item.message:
                detail = getattr(item.last_error, "detail", "") if item.last_error else ""
                return item.message if not detail or detail in item.message else f"{item.message}\n\n{detail}"
            if col == COL_ACTION and item.can_retry:
                return "Retry this download"
            return None
        if role == Qt.ItemDataRole.ForegroundRole:
            t = theme.current()
            if col == COL_STATUS:
                return QColor(t.status_color(item.status))
            if col == COL_MESSAGE and item.status is Status.FAILED:
                return QColor(t.status_color(Status.FAILED))
            if col in (COL_INDEX, COL_SPEED, COL_ETA, COL_OUTPUT, COL_MESSAGE):
                return QColor(t.text_dim)
            if col == COL_TITLE and item.status is Status.CANCELLED:
                return QColor(t.text_dim)
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _RIGHT if col in (COL_INDEX, COL_SPEED, COL_ETA) else _LEFT
        return None
