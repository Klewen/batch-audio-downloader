"""Download history browser."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from ..core.history import History, HistoryEntry
from ..core.models import Status
from . import theme
from .formatting import format_bytes, format_duration
from .shell import reveal_in_explorer

_STATUS_TEXT = {"done": "Downloaded", "skipped": "Skipped", "failed": "Failed"}
_STATUS_KIND = {"done": Status.DONE, "skipped": Status.SKIPPED, "failed": Status.FAILED}


class HistoryDialog(QDialog):
    def __init__(self, history: History, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Download history")
        self.resize(980, 560)
        self._history = history
        self._entries: list[HistoryEntry] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        top = QHBoxLayout()
        top.addWidget(QLabel("Search:"))
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search title, link or file…")
        self._search.setClearButtonEnabled(True)
        top.addWidget(self._search, 1)
        layout.addLayout(top)

        self._model = QStandardItemModel(0, 5, self)
        self._model.setHorizontalHeaderLabels(["Date", "Title", "Status", "Size", "File / error"])
        self._table = QTableView()
        self._table.setModel(self._model)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(21)
        header = self._table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(4, 300)
        self._table.doubleClicked.connect(self._open_selected)
        layout.addWidget(self._table, 1)

        bottom = QHBoxLayout()
        self._count = QLabel("")
        self._count.setObjectName("Dim")
        bottom.addWidget(self._count)
        bottom.addStretch(1)
        self._open = QPushButton("Show in Folder")
        self._open.clicked.connect(self._open_selected)
        self._copy = QPushButton("Copy Links")
        self._copy.clicked.connect(self._copy_links)
        self._delete = QPushButton("Remove")
        self._delete.clicked.connect(self._delete_selected)
        clear = QPushButton("Clear History")
        clear.clicked.connect(self._clear)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for button in (self._open, self._copy, self._delete, clear, close):
            bottom.addWidget(button)
        layout.addLayout(bottom)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.reload)
        self._search.textChanged.connect(lambda _text: self._search_timer.start())
        self._table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.reload()

    def reload(self) -> None:
        self._entries = self._history.entries(limit=2000, search=self._search.text().strip())
        self._model.removeRows(0, self._model.rowCount())
        for entry in self._entries:
            date = QStandardItem(entry.created_local.strftime("%Y-%m-%d %H:%M"))
            title = QStandardItem(entry.title or entry.url)
            title.setToolTip(f"{entry.title or ''}\n{entry.url}".strip())
            status = QStandardItem(_STATUS_TEXT.get(entry.status, entry.status))
            kind = _STATUS_KIND.get(entry.status)
            status.setForeground(QColor(theme.current().status_color(kind) if kind else theme.current().text))
            size_text = format_bytes(entry.file_size) if entry.file_size else ""
            if entry.duration:
                size_text = f"{size_text}  ·  {format_duration(entry.duration)}" if size_text else ""
            size = QStandardItem(size_text)
            detail_text = entry.error if entry.status == "failed" else (entry.file_path or "")
            detail = QStandardItem(detail_text or "")
            detail.setToolTip(detail_text or "")
            if entry.status == "failed":
                detail.setForeground(QColor(theme.current().text_dim))
            self._model.appendRow([date, title, status, size, detail])
        total = self._history.count()
        shown = len(self._entries)
        self._count.setText(f"{shown} of {total} entries" if shown != total else f"{total} entries")
        self._update_buttons()

    def _selected(self) -> list[HistoryEntry]:
        rows = sorted({index.row() for index in self._table.selectionModel().selectedRows()})
        return [self._entries[row] for row in rows if 0 <= row < len(self._entries)]

    def _update_buttons(self) -> None:
        selected = self._selected()
        self._open.setEnabled(any(e.file_path and Path(e.file_path).exists() for e in selected))
        self._copy.setEnabled(bool(selected))
        self._delete.setEnabled(bool(selected))

    def _open_selected(self, *_args) -> None:
        for entry in self._selected():
            if entry.file_path and Path(entry.file_path).exists():
                reveal_in_explorer(entry.file_path)
                return

    def _copy_links(self) -> None:
        links = [entry.url for entry in self._selected()]
        if links:
            QGuiApplication.clipboard().setText("\n".join(links))

    def _delete_selected(self) -> None:
        selected = self._selected()
        if selected:
            self._history.delete([entry.id for entry in selected])
            self.reload()

    def _clear(self) -> None:
        answer = QMessageBox.question(
            self,
            "Clear history",
            "Remove all history entries? Downloaded files are not deleted.\n\n"
            "Without history, files that were renamed or moved cannot be recognised as already downloaded.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._history.clear()
            self.reload()
