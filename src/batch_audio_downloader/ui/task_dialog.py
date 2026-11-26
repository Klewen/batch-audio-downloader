"""A small modal dialog that runs a long task (component install, engine update) on a thread."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..core.installer import InstallCancelled
from ..core.models import Status
from . import theme
from .formatting import format_bytes

SEP = "\\"
ZWSP = chr(0x200B)  # zero-width space: allows line breaks after path separators

#: task(progress, cancel_event) -> result text
Task = Callable[[Callable[[str, int, int], None], threading.Event], str]


class _Signals(QObject):
    progress = Signal(str, int, int)
    done = Signal(bool, str)


class TaskDialog(QDialog):
    def __init__(self, title: str, description: str, start_label: str, task: Task, parent=None, details: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(440)
        self._task = task
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.succeeded = False
        self.result_text = ""

        self._signals = _Signals(self)
        self._signals.progress.connect(self._on_progress)
        self._signals.done.connect(self._on_done)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)
        self._description = QLabel(description)
        self._description.setWordWrap(True)

        self._description.setTextFormat(Qt.TextFormat.RichText)
        self._description.setOpenExternalLinks(True)
        layout.addWidget(self._description)
        if details:
            # Zero-width spaces let long paths wrap at separators instead of being cut off.
            details_label = QLabel(details.replace(SEP, SEP + ZWSP))
            details_label.setObjectName("Dim")
            details_label.setWordWrap(True)
            details_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(details_label)

        self._stage = QLabel("")
        self._stage.hide()
        layout.addWidget(self._stage)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.hide()
        layout.addWidget(self._bar)

        self._buttons = QDialogButtonBox()
        self._start = QPushButton(start_label)
        self._close = QPushButton("Cancel")
        self._buttons.addButton(self._start, QDialogButtonBox.ButtonRole.AcceptRole)
        self._buttons.addButton(self._close, QDialogButtonBox.ButtonRole.RejectRole)
        self._start.clicked.connect(self._begin)
        self._close.clicked.connect(self._close_clicked)
        layout.addWidget(self._buttons)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

    def _begin(self) -> None:
        self._start.setEnabled(False)
        self._stage.show()
        self._bar.show()
        self._bar.setRange(0, 0)
        self._stage.setText("Starting…")
        signals = self._signals

        def runner() -> None:
            try:
                text = self._task(lambda stage, done, total: signals.progress.emit(stage, done, total), self._cancel)
            except InstallCancelled:
                signals.done.emit(False, "Cancelled.")
            except Exception as exc:
                signals.done.emit(False, str(exc) or exc.__class__.__name__)
            else:
                signals.done.emit(True, text)

        self._thread = threading.Thread(target=runner, name="task-dialog", daemon=True)
        self._thread.start()

    def _on_progress(self, stage: str, done: int, total: int) -> None:
        if total > 0:
            self._bar.setRange(0, 1000)
            self._bar.setValue(int(done * 1000 / total))
            if total > 1:
                stage = f"{stage}  ·  {format_bytes(done)} of {format_bytes(total)}"
        else:
            self._bar.setRange(0, 0)
        self._stage.setText(stage)

    def _on_done(self, ok: bool, text: str) -> None:
        self._thread = None
        self.succeeded = ok
        self.result_text = text
        self._bar.setRange(0, 1)
        self._bar.setValue(1 if ok else 0)
        self._stage.setText(text)
        failed_color = theme.current().status_color(Status.FAILED)
        self._stage.setStyleSheet("" if ok else f"color: {failed_color};")
        self._close.setText("Close")
        if not ok:
            self._start.setText("Try again")
            self._start.setEnabled(True)
            self._cancel.clear()

    def _close_clicked(self) -> None:
        if self._thread is not None:
            self._cancel.set()
            self._stage.setText("Cancelling…")
            return
        if self.succeeded:
            self.accept()
        else:
            self.reject()

    def closeEvent(self, event) -> None:
        if self._thread is not None:
            self._cancel.set()
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self._thread is not None:
            self._cancel.set()
            return
        super().reject()
