"""Settings dialog (compact, form based)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .. import paths
from ..core.deps import DependencyReport
from ..core.settings import MAX_RETRIES, MIN_RETRIES, Settings

_SOURCE_TEXT = {"bundled": "bundled", "app": "installed by this app", "system": "from PATH", "missing": "missing"}


class SettingsDialog(QDialog):
    install_components_requested = Signal()
    update_engine_requested = Signal()

    def __init__(self, settings: Settings, report: DependencyReport, engine_source: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        files = QGroupBox("Files")
        form = QFormLayout(files)
        form.setContentsMargins(8, 6, 8, 6)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(5)
        self.template = QComboBox()
        self.template.addItem("Video title", "title")
        self.template.addItem("Artist - Title", "artist_title")
        self.template.setCurrentIndex(max(0, self.template.findData(settings.filename_template)))
        form.addRow("File names:", self.template)
        self.square_thumbnail = QCheckBox("Crop embedded cover art to a square")
        self.square_thumbnail.setChecked(settings.square_thumbnail)
        form.addRow("", self.square_thumbnail)
        layout.addWidget(files)

        downloads = QGroupBox("Downloads")
        dform = QFormLayout(downloads)
        dform.setContentsMargins(8, 6, 8, 6)
        dform.setHorizontalSpacing(10)
        dform.setVerticalSpacing(5)
        self.retries = QSpinBox()
        self.retries.setRange(MIN_RETRIES, MAX_RETRIES)
        self.retries.setValue(settings.max_retries)
        self.retries.setFixedWidth(70)
        dform.addRow("Automatic retries:", self.retries)
        self.check_updates = QCheckBox("Check for yt-dlp updates at startup")
        self.check_updates.setChecked(settings.check_engine_updates)
        dform.addRow("", self.check_updates)
        layout.addWidget(downloads)

        components = QGroupBox("Components")
        grid = QGridLayout(components)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)
        js = report.js_runtime
        rows = [
            ("yt-dlp", report.ytdlp_version, "updated" if engine_source == "updated" else "bundled"),
            ("FFmpeg", report.ffmpeg.version, report.ffmpeg.source),
            (js.name.capitalize() if js.ok else "Deno", js.version, js.source),
        ]
        for row, (name, version, source) in enumerate(rows):
            grid.addWidget(QLabel(f"{name}:"), row, 0)
            grid.addWidget(QLabel(version or "not installed"), row, 1)
            dim = QLabel("downloaded update" if source == "updated" else _SOURCE_TEXT.get(source, source))
            dim.setObjectName("Dim")
            grid.addWidget(dim, row, 2)
        grid.setColumnStretch(2, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.setContentsMargins(0, 4, 0, 0)
        install = QPushButton("Install / Repair...")
        install.clicked.connect(self.install_components_requested)
        update = QPushButton("Update yt-dlp...")
        update.clicked.connect(self.update_engine_requested)
        data_folder = QPushButton("Open Data Folder")
        data_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.data_dir()))))
        buttons.addWidget(install)
        buttons.addWidget(update)
        buttons.addStretch(1)
        buttons.addWidget(data_folder)
        grid.addLayout(buttons, len(rows), 0, 1, 3)
        layout.addWidget(components)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box, 0, Qt.AlignmentFlag.AlignRight)

    def apply_to(self, settings: Settings) -> None:
        settings.filename_template = self.template.currentData()
        settings.square_thumbnail = self.square_thumbnail.isChecked()
        settings.max_retries = self.retries.value()
        settings.check_engine_updates = self.check_updates.isChecked()
