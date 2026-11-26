"""The main application window: a classic desktop-utility layout.

    menu bar / toolbar
    [ Links (group box) ][ Download options (form) ]
    [ queue table (most of the window)               ]
    status bar segments
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QShortcut,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableView,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, PROJECT_URL, __version__, paths
from ..core.deps import DependencyReport, check_dependencies, toolset_from_report
from ..core.downloader import check_writable
from ..core.errors import AppError
from ..core.history import History
from ..core.installer import install_deno, install_ffmpeg, latest_engine_version, update_engine
from ..core.models import ACTIVE_STATUSES, PENDING_STATUSES, DownloadItem, JobOptions, QueueStats, Status
from ..core.queue import QueueManager
from ..core.session import load_session, save_session
from ..core.settings import MAX_CONCURRENCY, MIN_CONCURRENCY, Settings
from ..core.urls import parse_links
from ..engine import EngineInfo, version_tuple
from . import icons, theme
from .delegates import MiddleElideDelegate, ProgressDelegate, RetryButtonDelegate
from .history_dialog import HistoryDialog
from .queue_model import COL_ACTION, COL_OUTPUT, COL_PROGRESS, COL_TITLE, DEFAULT_WIDTHS, HEADERS, QueueModel
from .settings_dialog import SettingsDialog
from .shell import open_folder, reveal_in_explorer
from .task_dialog import TaskDialog

log = logging.getLogger(__name__)

QUALITY_OPTIONS = [
    ("Auto (match source)", "auto"),
    ("128 kbps", "128"),
    ("192 kbps", "192"),
    ("256 kbps", "256"),
    ("320 kbps", "320"),
]
MAX_IMPORT_BYTES = 20 * 1024 * 1024
UPDATE_CHECK_INTERVAL = 24 * 3600
ROW_HEIGHT = 22


def read_text_file(path: str | Path) -> str:
    """Read a links file, tolerating common Windows encodings."""
    data = Path(path).read_bytes()[:MAX_IMPORT_BYTES]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    for encoding in ("utf-8-sig", "cp1254", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


def restart_command() -> tuple[str, list[str]]:
    if getattr(sys, "frozen", False):
        return sys.executable, []
    return sys.executable, ["-m", "batch_audio_downloader"]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class LinksEdit(QPlainTextEdit):
    """Text box for links; accepts dropped .txt files and links dragged from a browser."""

    files_dropped = Signal(list)

    def canInsertFromMimeData(self, source) -> bool:
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        if source.hasUrls():
            local = [url.toLocalFile() for url in source.urls() if url.isLocalFile()]
            text_files = [p for p in local if p.lower().endswith((".txt", ".csv", ".list", ".m3u"))]
            if text_files:
                self.files_dropped.emit(text_files)
                return
            web = [url.toString() for url in source.urls() if not url.isLocalFile()]
            if web:
                self.append_links("\n".join(web))
                return
        super().insertFromMimeData(source)

    def append_links(self, text: str) -> None:
        text = text.strip("\r\n")
        if not text:
            return
        current = self.toPlainText()
        if current and not current.endswith("\n"):
            text = "\n" + text
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text + "\n")
        self.setTextCursor(cursor)
        self.ensureCursorVisible()


class QueueTable(QTableView):
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        model = self.model()
        if model is not None and model.rowCount() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(theme.current().text_disabled))
            painter.drawText(
                self.viewport().rect(),
                int(Qt.AlignmentFlag.AlignCenter),
                "No downloads. Paste links above and press Download All (F5).",
            )
            painter.end()


class InfoBar(QFrame):
    """A slim notification strip (missing components, restored session, errors)."""

    action_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("InfoBar")
        self.kind = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 2, 2)
        layout.setSpacing(6)
        self._label = QLabel()
        self._label.setWordWrap(True)
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._label, 1)
        self._action = QPushButton()
        self._action.clicked.connect(lambda: self.action_clicked.emit(self._action_id))
        layout.addWidget(self._action)
        close = QToolButton()
        close.setText("✕")
        close.setToolTip("Close")
        close.setAutoRaise(True)
        close.clicked.connect(self.dismiss)
        layout.addWidget(close)
        self._action_id = ""
        self.hide()

    def show_message(self, level: str, text: str, action_label: str = "", action_id: str = "", kind: str = "") -> None:
        self.kind = kind
        prefix = {"error": "Error: ", "warning": ""}.get(level, "")
        self._label.setText(prefix + text)
        self._action_id = action_id
        self._action.setText(action_label)
        self._action.setVisible(bool(action_label))
        self.show()

    def dismiss(self) -> None:
        self.kind = ""
        self.hide()


class _UpdateSignals(QObject):
    available = Signal(str)
    up_to_date = Signal(str)
    failed = Signal(str)


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        history: History,
        engine: EngineInfo,
        report: DependencyReport,
        manager: QueueManager,
        settings_path: Path | None = None,
    ):
        super().__init__()
        self.settings = settings
        self.settings_path = settings_path or paths.settings_file()
        self.history = history
        self.engine = engine
        self.report = report
        self.manager = manager
        self.restart_requested = False
        self._closing = False
        self._last_stats = QueueStats()
        self._iconed_actions: list[tuple[QAction, str]] = []

        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self.setMinimumSize(760, 480)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_central()
        self._build_statusbar()
        self._connect_signals()
        self._load_settings_into_ui()
        self._apply_report(report)
        self._update_counter()
        self._update_stats(manager.stats())

    # ------------------------------------------------------------------ construction

    def _action(self, text: str, slot=None, shortcut=None, icon_name: str | None = None, tip: str = "",
                checkable: bool = False) -> QAction:
        action = QAction(text, self)
        if icon_name:
            action.setIcon(icons.icon(icon_name))
            self._iconed_actions.append((action, icon_name))
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setStatusTip(tip)
            action.setToolTip(tip if not shortcut else f"{tip} ({QKeySequence(shortcut).toString()})")
        action.setCheckable(checkable)
        if slot is not None:
            action.triggered.connect(slot)
        return action

    def _build_actions(self) -> None:
        a = self._action
        # File
        self.act_import = a("&Import Links...", self._import_dialog, "Ctrl+O", "import",
                            "Add links from a text file (one link per line)")
        self.act_export_failed = a("&Export Failed Links...", self._export_failed, "Ctrl+E", "export",
                                   "Save the links that failed to a text file")
        self.act_choose_folder = a("&Choose Output Folder...", self._browse, "Ctrl+Shift+O", "folder",
                                   "Choose where MP3 files are saved")
        self.act_open_folder = a("&Open Output Folder", self._open_destination, None, "open",
                                 "Open the output folder in Explorer")
        self.act_exit = a("E&xit", self.close, "Ctrl+Q")
        # Edit
        self.act_paste = a("&Paste Links", self._paste, "Ctrl+Shift+V", "paste", "Paste links from the clipboard")
        self.act_clear_links = a("C&lear Links", self._clear_links, None, "clear", "Clear the links box")
        self.act_copy_links = a("&Copy Links", self._copy_selected_links, None, None,
                                "Copy the links of the selected rows")
        self.act_remove = a("&Remove Selected", self._remove_selected, None, None,
                            "Remove the selected rows from the queue")
        self.act_select_all = a("Select &All", lambda: self.table.selectAll(), None)
        self.act_retry_selected = a("Re&try Selected", self._retry_selected, None, "retry",
                                    "Retry the selected failed or cancelled rows")
        self.act_clear_finished = a("Clear &Finished", self._clear_finished, None, None,
                                    "Remove completed and skipped rows from the queue")
        # Tools
        self.act_download = a("&Download All", self.download_all, "F5", "download",
                              "Add the links to the queue and start downloading")
        self.act_pause = a("&Pause", self.manager.pause, "F6", "pause", "Pause all downloads")
        self.act_resume = a("&Resume", self.manager.resume, "F7", "resume", "Resume paused downloads")
        self.act_cancel = a("&Cancel All", self._cancel_all, None, "cancel", "Cancel all active and queued downloads")
        self.act_retry_failed = a("Retry &Failed", self._retry_failed, "Ctrl+R", "retry",
                                  "Retry all failed and cancelled downloads")
        self.act_history = a("&History...", self._show_history, "Ctrl+H", "history", "Show the download history")
        self.act_settings = a("&Settings...", self._show_settings, "Ctrl+,", "settings", "Change settings")
        self.act_install = a("&Install / Repair Components...", lambda: self.install_components(repair=True), None,
                             None, "Download FFmpeg and Deno")
        self.act_update = a("&Update yt-dlp...", self.update_engine, None, None, "Update the download engine")
        # View
        self.act_show_toolbar = a("&Toolbar", self._toggle_toolbar, None, checkable=True)
        self.act_show_statusbar = a("&Status Bar", self._toggle_statusbar, None, checkable=True)
        self.act_theme_dark = a("&Dark", lambda: self._set_theme("dark"), None, checkable=True)
        self.act_theme_light = a("&Light", lambda: self._set_theme("light"), None, checkable=True)
        group = QActionGroup(self)
        group.setExclusive(True)
        group.addAction(self.act_theme_dark)
        group.addAction(self.act_theme_light)
        self.act_reset_layout = a("&Reset Layout", self._reset_layout)
        # Help
        self.act_docs = a("&User Guide", lambda: QDesktopServices.openUrl(QUrl(f"{PROJECT_URL}#readme")), "F1")
        self.act_logs = a("Open &Log Folder", lambda: open_folder(paths.log_dir()))
        self.act_check_update = a("Check for yt-dlp &Updates", lambda: self.check_for_engine_update(force=True,
                                                                                                    report=True))
        self.act_licenses = a("Third-Party &Licenses...", self._show_licenses)
        self.act_about = a(f"&About {APP_NAME}", self._show_about)

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addActions([self.act_import, self.act_export_failed])
        file_menu.addSeparator()
        file_menu.addActions([self.act_choose_folder, self.act_open_folder])
        file_menu.addSeparator()
        file_menu.addAction(self.act_exit)

        edit_menu = bar.addMenu("&Edit")
        edit_menu.addActions([self.act_paste, self.act_clear_links])
        edit_menu.addSeparator()
        edit_menu.addActions([self.act_copy_links, self.act_select_all, self.act_remove, self.act_retry_selected])
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_clear_finished)

        tools_menu = bar.addMenu("&Tools")
        tools_menu.addActions([self.act_download, self.act_pause, self.act_resume, self.act_cancel])
        tools_menu.addSeparator()
        tools_menu.addActions([self.act_retry_failed, self.act_history])
        tools_menu.addSeparator()
        tools_menu.addActions([self.act_install, self.act_update])
        tools_menu.addSeparator()
        tools_menu.addAction(self.act_settings)

        view_menu = bar.addMenu("&View")
        view_menu.addActions([self.act_show_toolbar, self.act_show_statusbar])
        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("T&heme")
        theme_menu.addActions([self.act_theme_dark, self.act_theme_light])
        self.columns_menu = view_menu.addMenu("&Columns")
        view_menu.addSeparator()
        view_menu.addAction(self.act_reset_layout)

        help_menu = bar.addMenu("&Help")
        help_menu.addActions([self.act_docs, self.act_logs, self.act_check_update])
        help_menu.addSeparator()
        help_menu.addActions([self.act_licenses, self.act_about])

    def _build_toolbar(self) -> None:
        bar = QToolBar("Main toolbar", self)
        bar.setObjectName("MainToolbar")
        bar.setMovable(False)
        bar.setIconSize(QSize(16, 16))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bar.toggleViewAction().setVisible(False)
        labels = {
            self.act_paste: "Paste",
            self.act_import: "Import",
            self.act_clear_links: "Clear",
            self.act_choose_folder: "Choose Folder",
            self.act_download: "Download",
            self.act_pause: "Pause",
            self.act_resume: "Resume",
            self.act_cancel: "Cancel",
            self.act_history: "History",
            self.act_settings: "Settings",
        }
        groups = [
            [self.act_paste, self.act_import, self.act_clear_links],
            [self.act_choose_folder],
            [self.act_download, self.act_pause, self.act_resume, self.act_cancel],
            [self.act_history, self.act_settings],
        ]
        for index, group in enumerate(groups):
            if index:
                bar.addSeparator()
            for action in group:
                action.setIconText(labels[action])  # short label on the toolbar, full text in menus
                bar.addAction(action)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)
        self.toolbar = bar

    def _build_central(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(4, 4, 4, 2)
        root.setSpacing(4)

        self.banner = InfoBar()
        root.addWidget(self.banner)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)

        top = QWidget()
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(4)

        links_group = QGroupBox("Links")
        links_layout = QVBoxLayout(links_group)
        links_layout.setContentsMargins(5, 3, 5, 4)
        links_layout.setSpacing(2)
        self.links_edit = LinksEdit()
        self.links_edit.setObjectName("LinksEdit")
        self.links_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.links_edit.setPlaceholderText(
            "One YouTube link per line (videos, Shorts, Music, playlists). Lines starting with # are ignored."
        )
        self.links_edit.setMinimumHeight(60)
        links_layout.addWidget(self.links_edit, 1)
        self.counter_label = QLabel()
        self.counter_label.setObjectName("Dim")
        links_layout.addWidget(self.counter_label)
        top_layout.addWidget(links_group, 1)

        options = QGroupBox("Download Options")
        options.setMinimumWidth(330)
        options.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        form = QFormLayout(options)
        form.setContentsMargins(6, 3, 6, 5)
        form.setHorizontalSpacing(6)
        form.setVerticalSpacing(3)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(3)
        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("Choose a folder")
        self.dest_edit.setMinimumWidth(170)
        self.browse_btn = QPushButton("Browse...")
        folder_row.addWidget(self.dest_edit, 1)
        folder_row.addWidget(self.browse_btn)
        form.addRow("Output folder:", folder_row)
        self.quality_combo = QComboBox()
        for label, value in QUALITY_OPTIONS:
            self.quality_combo.addItem(label, value)
        self.quality_combo.setToolTip(
            "Auto picks the MP3 bitrate that preserves the source quality (usually 256 kbps)."
        )
        form.addRow("Quality:", self.quality_combo)
        self.parallel_spin = QSpinBox()
        self.parallel_spin.setRange(MIN_CONCURRENCY, MAX_CONCURRENCY)
        self.parallel_spin.setFixedWidth(56)
        self.parallel_spin.setToolTip("How many links are downloaded at the same time")
        form.addRow("Concurrent downloads:", self.parallel_spin)
        self.skip_check = QCheckBox("Skip existing files")
        self.skip_check.setToolTip("Skip videos that were already downloaded to the output folder")
        self.metadata_check = QCheckBox("Embed metadata (tags, cover art)")
        self.convert_check = QCheckBox("Convert to MP3")
        self.convert_check.setToolTip("When unchecked, the original audio is saved as .m4a without re-encoding")
        for checkbox in (self.skip_check, self.metadata_check, self.convert_check):
            form.addRow("", checkbox)
        self.download_btn = QPushButton("Download All")
        self.download_btn.setDefault(True)
        self.download_btn.setToolTip("Add the links to the queue and start downloading (F5)")
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.download_btn)
        form.addRow(button_row)
        top_layout.addWidget(options, 0)
        self.splitter.addWidget(top)

        self.model = QueueModel(self.manager, self)
        self.table = QueueTable()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(self.table))
        self.retry_delegate = RetryButtonDelegate(self.table)
        self.table.setItemDelegateForColumn(COL_ACTION, self.retry_delegate)
        self.table.setItemDelegateForColumn(COL_OUTPUT, MiddleElideDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setMouseTracking(True)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        vheader = self.table.verticalHeader()
        vheader.hide()
        vheader.setMinimumSectionSize(ROW_HEIGHT)
        vheader.setDefaultSectionSize(ROW_HEIGHT)
        vheader.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.setSectionResizeMode(COL_TITLE, QHeaderView.ResizeMode.Stretch)
        for column, width in DEFAULT_WIDTHS.items():
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(column, width)
        header.setSectionResizeMode(COL_ACTION, QHeaderView.ResizeMode.Fixed)
        self._default_header_state = header.saveState()
        self.splitter.addWidget(self.table)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([210, 470])
        root.addWidget(self.splitter, 1)

        for column, title in enumerate(HEADERS):
            if column in (COL_TITLE, COL_ACTION):
                continue
            action = QAction(title if title != "#" else "# (row number)", self, checkable=True)
            action.setChecked(True)
            action.toggled.connect(lambda visible, c=column: self.table.setColumnHidden(c, not visible))
            self.columns_menu.addAction(action)

        QShortcut(QKeySequence("Ctrl+Return"), self.links_edit, activated=self.download_all)
        for action in (self.act_copy_links, self.act_remove, self.act_select_all):
            self.table.addAction(action)
        self.act_copy_links.setShortcut(QKeySequence.StandardKey.Copy)
        self.act_remove.setShortcut(QKeySequence.StandardKey.Delete)
        self.act_select_all.setShortcut(QKeySequence.StandardKey.SelectAll)
        for action in (self.act_copy_links, self.act_remove, self.act_select_all):
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)

    def _segment(self, tip: str = "") -> QLabel:
        label = QLabel()
        label.setObjectName("Segment")
        label.setToolTip(tip)
        self.statusBar().addPermanentWidget(label)
        return label

    def _build_statusbar(self) -> None:
        status = QStatusBar()
        status.setSizeGripEnabled(True)
        self.setStatusBar(status)
        self.status_label = QLabel("Ready")
        self.status_label.setMinimumWidth(120)
        status.addWidget(self.status_label, 1)
        self.segments = {
            "total": self._segment("All rows in the queue"),
            "queued": self._segment("Waiting to start (including retries)"),
            "downloading": self._segment("Fetching, downloading or converting"),
            "completed": self._segment("Saved successfully"),
            "failed": self._segment("Failed or cancelled"),
            "skipped": self._segment("Already downloaded before"),
        }
        self.overall_bar = QProgressBar()
        self.overall_bar.setRange(0, 1000)
        self.overall_bar.setTextVisible(False)
        self.overall_bar.setFixedSize(100, 14)
        status.addPermanentWidget(self.overall_bar)
        self.overall_label = self._segment("Overall progress")
        self.engine_label = self._segment("Download engine")
        self.ffmpeg_label = self._segment("Audio converter")

        self._counter_timer = QTimer(self)
        self._counter_timer.setSingleShot(True)
        self._counter_timer.setInterval(150)
        self._settings_timer = QTimer(self)
        self._settings_timer.setSingleShot(True)
        self._settings_timer.setInterval(600)
        self._session_timer = QTimer(self)
        self._session_timer.setSingleShot(True)
        self._session_timer.setInterval(1500)
        self._update_signals = _UpdateSignals(self)

    def _connect_signals(self) -> None:
        self.links_edit.textChanged.connect(self._counter_timer.start)
        self._counter_timer.timeout.connect(self._update_counter)
        self.links_edit.files_dropped.connect(self._import_files)
        self.browse_btn.clicked.connect(self._browse)
        self.dest_edit.editingFinished.connect(self._destination_edited)
        self.quality_combo.currentIndexChanged.connect(self._options_changed)
        self.parallel_spin.valueChanged.connect(self._parallel_changed)
        for checkbox in (self.skip_check, self.metadata_check, self.convert_check):
            checkbox.toggled.connect(self._options_changed)
        self.download_btn.clicked.connect(self.download_all)
        self.banner.action_clicked.connect(self._banner_action)
        self.retry_delegate.clicked.connect(self._retry_row)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.horizontalHeader().customContextMenuRequested.connect(
            lambda pos: self.columns_menu.exec(self.table.horizontalHeader().mapToGlobal(pos))
        )
        self.table.doubleClicked.connect(self._row_double_clicked)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_controls())

        m = self.manager
        m.stats_changed.connect(self._update_stats)
        m.running_changed.connect(lambda _running: self._update_controls())
        m.paused_changed.connect(self._paused_changed)
        m.notice.connect(self._on_notice)
        m.action_required.connect(self._on_action_required)
        m.queue_finished.connect(self._on_queue_finished)
        m.session_changed.connect(self._session_timer.start)
        m.rows_inserted.connect(self._update_controls)
        m.rows_removed.connect(self._update_controls)

        self._settings_timer.timeout.connect(self._save_settings_now)
        self._session_timer.timeout.connect(self._save_session_now)
        self._update_signals.available.connect(self._engine_update_available)
        self._update_signals.up_to_date.connect(lambda v: self._set_status(f"yt-dlp {v} is up to date."))
        self._update_signals.failed.connect(lambda e: self._set_status(f"Update check failed: {e}"))

    def _load_settings_into_ui(self) -> None:
        s = self.settings
        if not s.destination:
            s.destination = str(paths.default_download_dir())
        widgets = (self.quality_combo, self.parallel_spin, self.skip_check, self.metadata_check, self.convert_check)
        for widget in widgets:
            widget.blockSignals(True)
        self.dest_edit.setText(s.destination)
        self.dest_edit.setToolTip(s.destination)
        self.quality_combo.setCurrentIndex(max(0, self.quality_combo.findData(s.quality)))
        self.parallel_spin.setValue(s.concurrency)
        self.skip_check.setChecked(s.skip_existing)
        self.metadata_check.setChecked(s.embed_metadata and s.embed_thumbnail)
        self.convert_check.setChecked(s.convert_mp3)
        for widget in widgets:
            widget.blockSignals(False)
        self.quality_combo.setEnabled(s.convert_mp3)
        self.manager.set_concurrency(s.concurrency)
        self.manager.set_max_retries(s.max_retries)
        self.act_theme_dark.setChecked(theme.current().name == "dark")
        self.act_theme_light.setChecked(theme.current().name == "light")
        self.act_show_toolbar.setChecked(s.show_toolbar)
        self.act_show_statusbar.setChecked(s.show_statusbar)
        self.toolbar.setVisible(s.show_toolbar)
        self.statusBar().setVisible(s.show_statusbar)
        if s.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(s.window_geometry.encode("ascii")))
        if s.splitter_state:
            self.splitter.restoreState(QByteArray.fromBase64(s.splitter_state.encode("ascii")))
        if s.header_state:
            self.table.horizontalHeader().restoreState(QByteArray.fromBase64(s.header_state.encode("ascii")))
        self._sync_column_actions()

    def _sync_column_actions(self) -> None:
        columns = [c for c in range(len(HEADERS)) if c not in (COL_TITLE, COL_ACTION)]
        for action, column in zip(self.columns_menu.actions(), columns, strict=False):
            action.blockSignals(True)
            action.setChecked(not self.table.isColumnHidden(column))
            action.blockSignals(False)

    # ------------------------------------------------------------------ helpers

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _schedule_settings_save(self) -> None:
        self._settings_timer.start()

    def _save_settings_now(self) -> None:
        try:
            self.settings.save(self.settings_path)
        except OSError as exc:
            log.warning("Could not save settings: %s", exc)

    def _save_session_now(self) -> None:
        save_session(paths.session_file(), self.manager.session_entries())

    def job_options(self, dest: str | None = None) -> JobOptions:
        s = self.settings
        metadata = self.metadata_check.isChecked()
        return JobOptions(
            dest_dir=dest if dest is not None else self.dest_edit.text().strip(),
            quality=self.quality_combo.currentData() or "auto",
            filename_template=s.filename_template,
            embed_metadata=metadata,
            embed_thumbnail=metadata,
            square_thumbnail=s.square_thumbnail,
            skip_existing=self.skip_check.isChecked(),
            convert_mp3=self.convert_check.isChecked(),
        )

    def _apply_report(self, report: DependencyReport) -> None:
        self.report = report
        self.manager.set_tools(toolset_from_report(report))
        suffix = " (updated)" if self.engine.source == "updated" else ""
        self.engine_label.setText(f"yt-dlp {report.ytdlp_version or '?'}{suffix}")
        self.ffmpeg_label.setText(f"FFmpeg {report.ffmpeg.version}" if report.ffmpeg.ok else "FFmpeg: missing")
        js = report.js_runtime
        self.ffmpeg_label.setToolTip(
            f"FFmpeg: {report.ffmpeg.path or 'not installed'}\n"
            f"JavaScript runtime: {(js.name + ' ' + (js.version or '')) if js.ok else 'not installed'}"
        )
        if not report.ready:
            names = {"ffmpeg": "FFmpeg", "deno": "Deno (JavaScript runtime)"}
            missing = " and ".join(names[c] for c in report.missing_components)
            single = len(report.missing_components) == 1
            self.banner.show_message(
                "warning",
                f"{missing} {'is' if single else 'are'} required to download and convert audio.",
                "Install Components...",
                "install_components",
                kind="deps",
            )
        elif self.banner.kind == "deps":
            self.banner.dismiss()

    def _refresh_dependencies(self) -> None:
        self._apply_report(check_dependencies(self.engine.version, self.engine.source))

    def _restamp_queued(self) -> None:
        """Apply the current options to rows that have not started yet."""
        for item in self.manager.items:
            if item.status is Status.QUEUED and item.options is not None:
                item.options = self.job_options(item.options.dest_dir)

    # ------------------------------------------------------------------ link input

    def _update_counter(self) -> None:
        parsed = parse_links(self.links_edit.toPlainText())
        if parsed.total == 0:
            self.counter_label.setText("0 links")
            return
        parts = [_plural(len(parsed.links), "link")]
        if parsed.duplicates:
            parts.append(_plural(parsed.duplicates, "duplicate"))
        if parsed.invalid:
            parts.append(f"{len(parsed.invalid)} invalid")
        self.counter_label.setText(", ".join(parts))

    def _paste(self) -> None:
        text = QGuiApplication.clipboard().text()
        if not text.strip():
            self._set_status("The clipboard does not contain any text.")
            return
        self.links_edit.append_links(text)
        found = len(parse_links(text).links)
        self._set_status(f"Pasted {_plural(found, 'link')} from the clipboard.")

    def _clear_links(self) -> None:
        self.links_edit.clear()
        self.links_edit.setFocus()

    def _import_dialog(self) -> None:
        start = self.settings.last_import_dir or str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(
            self, "Import links", start, "Text files (*.txt *.csv *.list);;All files (*)"
        )
        if files:
            self._import_files(files)

    def _import_files(self, files: list[str]) -> None:
        texts = []
        for name in files:
            try:
                texts.append(read_text_file(name))
            except OSError as exc:
                QMessageBox.warning(self, "Import links", f"Could not read {name}:\n{exc.strerror or exc}")
        if not texts:
            return
        combined = "\n".join(texts)
        parsed = parse_links(combined)
        self.links_edit.append_links("\n".join(line for line in combined.splitlines() if line.strip()))
        self.settings.last_import_dir = str(Path(files[-1]).parent)
        self._schedule_settings_save()
        source = Path(files[0]).name if len(files) == 1 else _plural(len(files), "file")
        self._set_status(f"Imported {_plural(len(parsed.links), 'link')} from {source}.")

    # ------------------------------------------------------------------ options

    def _browse(self) -> bool:
        start = self.dest_edit.text().strip() or str(paths.default_download_dir())
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", start)
        if not folder:
            return False
        self.dest_edit.setText(str(Path(folder)))
        self.dest_edit.setToolTip(str(Path(folder)))
        self._destination_edited()
        return True

    def _open_destination(self) -> None:
        dest = self.dest_edit.text().strip()
        if dest and Path(dest).is_dir():
            open_folder(dest)
        else:
            self._set_status("The output folder does not exist yet.")

    def _destination_edited(self) -> None:
        self.settings.destination = self.dest_edit.text().strip()
        self._schedule_settings_save()

    def _options_changed(self, *_args) -> None:
        s = self.settings
        s.quality = self.quality_combo.currentData() or "auto"
        s.skip_existing = self.skip_check.isChecked()
        s.embed_metadata = s.embed_thumbnail = self.metadata_check.isChecked()
        s.convert_mp3 = self.convert_check.isChecked()
        self.quality_combo.setEnabled(s.convert_mp3)
        self._restamp_queued()
        self._schedule_settings_save()

    def _parallel_changed(self, value: int) -> None:
        self.settings.concurrency = value
        self.manager.set_concurrency(value)
        self._schedule_settings_save()

    # ------------------------------------------------------------------ view

    def _toggle_toolbar(self, visible: bool) -> None:
        self.toolbar.setVisible(visible)
        self.settings.show_toolbar = visible
        self._schedule_settings_save()

    def _toggle_statusbar(self, visible: bool) -> None:
        self.statusBar().setVisible(visible)
        self.settings.show_statusbar = visible
        self._schedule_settings_save()

    def _set_theme(self, name: str) -> None:
        app = QApplication.instance()
        if app is None or theme.current().name == name:
            return
        theme.apply_theme(app, name)
        for action, icon_name in self._iconed_actions:
            action.setIcon(icons.icon(icon_name))
        self.model.refresh()
        self.table.viewport().update()
        self.settings.theme = name
        self._schedule_settings_save()

    def _reset_layout(self) -> None:
        self.table.horizontalHeader().restoreState(self._default_header_state)
        for column in range(len(HEADERS)):
            self.table.setColumnHidden(column, False)
        self._sync_column_actions()
        self.splitter.setSizes([210, max(300, self.splitter.height() - 210)])

    # ------------------------------------------------------------------ queue actions

    def download_all(self) -> None:
        if self._closing:
            return
        m = self.manager
        parsed = parse_links(self.links_edit.toPlainText())
        restartable = any(it.status in (Status.QUEUED, Status.CANCELLED) for it in m.items)
        if parsed.total == 0 and not restartable:
            self._set_status("Paste some YouTube links first.")
            self.links_edit.setFocus()
            return
        dest = self.dest_edit.text().strip()
        if not dest:
            if not self._browse():
                return
            dest = self.dest_edit.text().strip()
        dest = os.path.abspath(os.path.expanduser(dest))
        self.dest_edit.setText(dest)
        try:
            check_writable(dest)
        except AppError as exc:
            QMessageBox.warning(self, "Output folder", exc.message)
            return
        if not self.report.ready and not self._offer_component_install():
            return

        options = self.job_options(dest)
        if parsed.total:
            result = m.add_links([*parsed.links, *parsed.invalid], options)
            self.links_edit.clear()
            parts = [f"Added {_plural(result.added, 'link')} to the queue"]
            if result.requeued:
                parts.append(f"{result.requeued} queued again")
            duplicates = result.duplicates + parsed.duplicates
            if duplicates:
                parts.append(f"{_plural(duplicates, 'duplicate')} skipped")
            if result.invalid:
                parts.append(f"{result.invalid} invalid")
            self._set_status(", ".join(parts) + ".")
        else:
            self._set_status("Continuing the queue.")
        m.start(options)
        self.settings.destination = dest
        self._schedule_settings_save()
        self._update_controls()

    def _cancel_all(self) -> None:
        stats = self.manager.stats()
        if stats.active + stats.pending == 0:
            return
        answer = QMessageBox.question(
            self,
            "Cancel downloads",
            f"Cancel {_plural(stats.active + stats.pending, 'download')}? Partially downloaded files are deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.manager.cancel_all()
            self._set_status("Downloads cancelled. Press Download All to start them again.")

    def _retry_failed(self) -> None:
        count = self.manager.retry_failed()
        self._set_status(f"Retrying {_plural(count, 'download')}." if count else "Nothing to retry.")

    def _retry_row(self, row: int) -> None:
        item = self.model.item_at(row)
        if item is not None and self.manager.retry(item.id):
            self._set_status(f"Retrying {item.display_title}.")

    def _clear_finished(self) -> None:
        removed = self.manager.clear_finished()
        self._set_status(f"Removed {_plural(removed, 'finished row')}." if removed else "No finished rows.")

    def _export_failed(self) -> None:
        failed = self.manager.failed_items()
        if not failed:
            self._set_status("There are no failed links to export.")
            return
        base = Path(self.dest_edit.text().strip() or Path.home())
        if not base.is_dir():
            base = Path.home()
        default = base / f"failed-links-{datetime.now():%Y%m%d-%H%M}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "Export failed links", str(default), "Text files (*.txt)")
        if not path:
            return
        lines = [
            f"# {APP_NAME} - failed links ({datetime.now():%Y-%m-%d %H:%M})",
            "# Lines starting with # are ignored when this file is imported again.",
            "",
        ]
        for item in failed:
            title = item.title if item.title and item.title != item.url else ""
            note = " - ".join(part for part in (title, item.message) if part)
            if note:
                lines.append(f"# {note}")
            lines.append(item.url)
        try:
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export failed links", f"Could not write the file:\n{exc.strerror or exc}")
            return
        self._set_status(f"Exported {_plural(len(failed), 'failed link')} to {path}.")

    def _selected_items(self) -> list[DownloadItem]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [item for item in (self.model.item_at(row) for row in rows) if item is not None]

    def _copy_selected_links(self) -> None:
        items = self._selected_items()
        if items:
            QGuiApplication.clipboard().setText("\n".join(it.url for it in items))
            self._set_status(f"Copied {_plural(len(items), 'link')}.")

    def _remove_selected(self) -> None:
        removed = self.manager.remove_items([it.id for it in self._selected_items()])
        if removed:
            self._set_status(f"Removed {_plural(removed, 'row')}.")

    def _retry_selected(self) -> None:
        count = sum(1 for it in self._selected_items() if self.manager.retry(it.id))
        self._set_status(f"Retrying {_plural(count, 'download')}." if count else "Nothing to retry.")

    def _context_menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if index.isValid() and not self.table.selectionModel().isRowSelected(index.row()):
            self.table.selectRow(index.row())
        items = self._selected_items()
        if not items:
            return
        menu = QMenu(self)
        retry = menu.addAction(icons.icon("retry"), "Retry")
        retry.setEnabled(any(it.can_retry for it in items))
        cancel = menu.addAction(icons.icon("cancel"), "Cancel")
        cancel.setEnabled(any(it.status in ACTIVE_STATUSES or it.status in PENDING_STATUSES for it in items))
        remove = menu.addAction("Remove from List")
        remove.setEnabled(any(it.status not in ACTIVE_STATUSES for it in items))
        menu.addSeparator()
        reveal = menu.addAction(icons.icon("open"), "Show in Folder")
        reveal.setEnabled(len(items) == 1 and bool(items[0].output_path) and Path(items[0].output_path).exists())
        copy_links = menu.addAction("Copy Link" if len(items) == 1 else "Copy Links")
        copy_error = menu.addAction("Copy Message")
        copy_error.setEnabled(any(it.message for it in items))
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is retry:
            for item in items:
                self.manager.retry(item.id)
        elif chosen is cancel:
            for item in items:
                self.manager.cancel_item(item.id)
        elif chosen is remove:
            self.manager.remove_items([it.id for it in items])
        elif chosen is reveal:
            reveal_in_explorer(items[0].output_path)
        elif chosen is copy_links:
            QGuiApplication.clipboard().setText("\n".join(it.url for it in items))
        elif chosen is copy_error:
            QGuiApplication.clipboard().setText("\n".join(f"{it.url}: {it.message}" for it in items if it.message))

    def _row_double_clicked(self, index) -> None:
        item = self.model.item_at(index.row())
        if item is not None and item.output_path and Path(item.output_path).exists():
            reveal_in_explorer(item.output_path)

    # ------------------------------------------------------------------ manager feedback

    def _update_stats(self, stats: QueueStats) -> None:
        self._last_stats = stats
        seg = self.segments
        seg["total"].setText(f"Total: {stats.total}")
        seg["queued"].setText(f"Queued: {stats.pending}")
        seg["downloading"].setText(f"Downloading: {stats.active}")
        seg["completed"].setText(f"Completed: {stats.completed - stats.skipped}")
        failed = stats.failed + stats.cancelled
        seg["failed"].setText(f"Failed: {failed}")
        seg["failed"].setToolTip(f"{stats.failed} failed, {stats.cancelled} cancelled" if stats.cancelled
                                 else "Failed downloads")
        seg["skipped"].setText(f"Skipped: {stats.skipped}")
        percent = int(stats.progress * 100)
        self.overall_bar.setValue(int(stats.progress * 1000))
        self.overall_label.setText(f"Overall: {percent}%")
        working = stats.active + stats.pending > 0 and self.manager.is_running
        self.setWindowTitle(f"[{percent}%] {APP_NAME}" if working else APP_NAME)
        self._update_controls()

    def _update_controls(self) -> None:
        m = self.manager
        stats = m.stats()
        waiting = stats.active + stats.pending
        self.act_pause.setEnabled(m.is_running and not m.is_paused and waiting > 0)
        self.act_resume.setEnabled(m.is_paused)
        self.act_cancel.setEnabled(waiting > 0)
        self.act_retry_failed.setEnabled(any(it.can_retry for it in m.items))
        self.act_export_failed.setEnabled(stats.failed + stats.cancelled > 0)
        self.act_clear_finished.setEnabled(stats.completed > 0)
        has_selection = self.table.selectionModel().hasSelection() if self.table.selectionModel() else False
        self.act_copy_links.setEnabled(has_selection)
        self.act_remove.setEnabled(has_selection)
        self.act_retry_selected.setEnabled(has_selection)

    def _paused_changed(self, paused: bool) -> None:
        self._set_status("Paused. Press Resume (F7) to continue." if paused else "Resumed.")
        self._update_controls()

    def _on_notice(self, level: str, text: str) -> None:
        self._set_status(text)
        if level in ("warning", "error"):
            self.banner.show_message(level, text, kind="notice")
        elif self.banner.kind == "notice":
            self.banner.dismiss()

    def _on_action_required(self, action: str, text: str) -> None:
        if action == "update_engine":
            self.banner.show_message("warning", text, "Update yt-dlp...", "update_engine", kind="engine")
        elif action == "install_components":
            self.banner.show_message("error", text, "Install Components...", "install_components", kind="deps")

    def _on_queue_finished(self, stats: QueueStats) -> None:
        parts = [f"{stats.completed - stats.skipped} completed"]
        if stats.skipped:
            parts.append(f"{stats.skipped} skipped")
        if stats.failed:
            parts.append(f"{stats.failed} failed")
        if stats.cancelled:
            parts.append(f"{stats.cancelled} cancelled")
        self._set_status("Finished: " + ", ".join(parts) + ".")
        QApplication.alert(self, 0)

    def _banner_action(self, action: str) -> None:
        if action == "install_components":
            self.install_components()
        elif action == "update_engine":
            self.update_engine()

    # ------------------------------------------------------------------ dialogs

    def _offer_component_install(self) -> bool:
        names = {"ffmpeg": "FFmpeg (about 80 MB)", "deno": "Deno (about 45 MB)"}
        missing = " and ".join(names[c] for c in self.report.missing_components) or "FFmpeg and Deno"
        answer = QMessageBox.question(
            self,
            "Components needed",
            f"{missing} {'are' if ' and ' in missing else 'is'} needed to download and convert audio.\n\n"
            "Download and install now from the official GitHub releases?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        return self.install_components()

    def install_components(self, repair: bool = False) -> bool:
        todo = ["ffmpeg", "deno"] if repair else (self.report.missing_components or ["ffmpeg", "deno"])
        items = []
        if "ffmpeg" in todo:
            items.append("<li><b>FFmpeg</b> &ndash; audio conversion (LGPL build, about 80 MB)</li>")
        if "deno" in todo:
            items.append("<li><b>Deno</b> &ndash; JavaScript runtime needed for YouTube (MIT, about 45 MB)</li>")
        description = (
            "The following free components are downloaded from their official GitHub releases, verified "
            f"with their published SHA-256 checksums and installed for the current user:<ul>{''.join(items)}</ul>"
        )

        def task(progress, cancel) -> str:
            if "ffmpeg" in todo:
                install_ffmpeg(progress=progress, cancel=cancel)
            if "deno" in todo:
                install_deno(progress=progress, cancel=cancel)
            return "Components installed."

        dialog = TaskDialog("Install Components", description, "Install", task, self,
                            details=f"Location: {paths.components_dir()}")
        dialog.exec()
        self._refresh_dependencies()
        if self.report.ready and self.manager.is_paused and self.manager.has_pending():
            self._set_status("Components installed. Press Resume to continue the queue.")
        return self.report.ready

    def update_engine(self) -> None:
        current = self.engine.version
        state = {"updated": False}

        def task(progress, cancel) -> str:
            progress("Checking the latest yt-dlp version", 0, 0)
            latest = latest_engine_version()
            if latest and version_tuple(latest) <= version_tuple(current):
                return f"yt-dlp {current} is already the latest version."
            version = update_engine(progress, cancel)
            state["updated"] = True
            return f"yt-dlp {version} downloaded. Restart the application to use it."

        dialog = TaskDialog(
            "Update yt-dlp",
            "YouTube changes regularly; a newer yt-dlp (the download engine) often fixes failing downloads. "
            "The official build is downloaded from github.com/yt-dlp/yt-dlp and verified with its checksum.",
            "Update",
            task,
            self,
        )
        dialog.exec()
        if dialog.succeeded and state["updated"]:
            if self.banner.kind == "engine":
                self.banner.dismiss()
            answer = QMessageBox.question(
                self, "Restart required", "The new yt-dlp version is used after restarting. Restart now?"
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.restart_requested = True
                self.close()
                if not self._closing:
                    self.restart_requested = False

    def _show_history(self) -> None:
        HistoryDialog(self.history, self).exec()

    def _show_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self.report, self.engine.source, self)
        dialog.install_components_requested.connect(lambda: self.install_components(repair=True))
        dialog.update_engine_requested.connect(self.update_engine)
        if dialog.exec():
            dialog.apply_to(self.settings)
            self.manager.set_max_retries(self.settings.max_retries)
            self._restamp_queued()
            self._save_settings_now()

    def _show_licenses(self) -> None:
        notices = paths.notices_file()
        text = notices.read_text(encoding="utf-8") if notices.exists() else "See THIRD_PARTY_NOTICES.md."
        box = QMessageBox(self)
        box.setWindowTitle("Third-Party Licenses")
        box.setText(f"{APP_NAME} is free software under the MIT License.")
        box.setInformativeText("Third-party components and their licenses are listed in the details.")
        box.setDetailedText(text)
        box.exec()

    def _show_about(self) -> None:
        report = self.report
        js = report.js_runtime
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>"
            "Batch download YouTube audio as MP3.<br><br>"
            f"yt-dlp {report.ytdlp_version or '?'} ({self.engine.source})<br>"
            f"FFmpeg {report.ffmpeg.version or 'not installed'}<br>"
            f"{js.name.capitalize() if js.ok else 'JavaScript runtime'} {js.version or 'not installed'}<br><br>"
            f"MIT License &middot; <a href='{PROJECT_URL}'>{PROJECT_URL}</a><br><br>"
            "Only download content you have the right to download. "
            "DRM-protected, private and paid content is not supported.",
        )

    # ------------------------------------------------------------------ startup / shutdown

    def restore_previous_session(self) -> int:
        entries = load_session(paths.session_file())
        if not entries:
            return 0
        count = self.manager.restore_session(entries, self.job_options())
        if count:
            self.banner.show_message(
                "info",
                f"{_plural(count, 'unfinished download')} from the last session "
                f"{'was' if count == 1 else 'were'} restored to the queue. Press Download All to continue.",
                kind="session",
            )
            self._set_status(f"Restored {_plural(count, 'unfinished download')}.")
        return count

    def check_for_engine_update(self, force: bool = False, report: bool = False) -> None:
        s = self.settings
        if not force and (not s.check_engine_updates or time.time() - s.last_update_check < UPDATE_CHECK_INTERVAL):
            return
        s.last_update_check = time.time()
        self._schedule_settings_save()
        current = self.engine.version
        signals = self._update_signals
        if report:
            self._set_status("Checking for yt-dlp updates...")

        def worker() -> None:
            try:
                latest = latest_engine_version()
            except Exception as exc:
                log.info("Update check failed: %s", exc)
                if report:
                    signals.failed.emit(str(exc))
                return
            if latest and version_tuple(latest) > version_tuple(current):
                signals.available.emit(latest)
            elif report:
                signals.up_to_date.emit(current)

        threading.Thread(target=worker, name="update-check", daemon=True).start()

    def _engine_update_available(self, latest: str) -> None:
        if self.banner.isVisible() and self.banner.kind in ("deps", "notice"):
            return
        self.banner.show_message(
            "info",
            f"yt-dlp {latest} is available (installed: {self.engine.version}).",
            "Update yt-dlp...",
            "update_engine",
            kind="engine",
        )

    def closeEvent(self, event) -> None:
        if self._closing:
            event.accept()
            return
        stats = self.manager.stats()
        if self.manager.is_busy and stats.active + stats.pending > 0:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Downloads in progress")
            box.setText(f"{_plural(stats.active + stats.pending, 'download')} not finished yet.")
            box.setInformativeText(
                "Quit anyway? Unfinished downloads are restored the next time you open the app, "
                "and partial downloads continue where they stopped."
            )
            quit_button = box.addButton("Quit", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Keep Downloading", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not quit_button:
                event.ignore()
                return
        self._closing = True
        self._session_timer.stop()
        self._save_session_now()
        self.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.settings.splitter_state = bytes(self.splitter.saveState().toBase64()).decode("ascii")
        self.settings.header_state = bytes(self.table.horizontalHeader().saveState().toBase64()).decode("ascii")
        self.settings.destination = self.dest_edit.text().strip()
        self._save_settings_now()
        self.hide()
        self.manager.shutdown(timeout=6.0)
        event.accept()
