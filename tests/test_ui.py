"""Main window behaviour (offscreen Qt, fake download jobs)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from batch_audio_downloader.core.deps import DependencyReport, Tool
from batch_audio_downloader.core.downloader import JobResult
from batch_audio_downloader.core.errors import AppError, ErrorKind
from batch_audio_downloader.core.history import History
from batch_audio_downloader.core.models import Status
from batch_audio_downloader.core.queue import QueueManager
from batch_audio_downloader.core.settings import Settings
from batch_audio_downloader.engine import EngineInfo
from batch_audio_downloader.ui.main_window import MainWindow
from batch_audio_downloader.ui.queue_model import COL_MESSAGE, COL_STATUS, COL_TITLE
from batch_audio_downloader.ui.theme import apply_theme

READY = DependencyReport(
    ffmpeg=Tool("ffmpeg", "C:/ffmpeg.exe", "9.0", "app"),
    ffprobe=Tool("ffprobe", "C:/ffprobe.exe", "9.0", "app"),
    js_runtime=Tool("deno", "C:/deno.exe", "2.9.8", "app"),
    ytdlp_version="2026.11.23",
    ejs_version="0.8.0",
)
MISSING = DependencyReport(ffmpeg=Tool("ffmpeg"), ffprobe=Tool("ffprobe"), js_runtime=Tool("deno"),
                           ytdlp_version="2026.11.23")


class QuickJob:
    def __init__(self, item, control):
        self.item, self.control = item, control

    def run(self):
        time.sleep(0.05)
        self.control.check()
        if self.item.video_id.endswith("bad"):
            raise AppError(ErrorKind.UNAVAILABLE, "Video unavailable")
        return JobResult(Status.DONE, None, f"Song {self.item.video_id}", bitrate=256)


@pytest.fixture
def window(qtbot, qapp, tmp_path):
    apply_theme(qapp)
    manager = QueueManager(job_factory=lambda item, control, listener: QuickJob(item, control),
                           connectivity_check=lambda: True, retry_delays=(0.01,))
    settings = Settings(destination=str(tmp_path / "music"))
    win = MainWindow(settings, History(tmp_path / "h.db"), EngineInfo("2026.11.23", "bundled"), READY, manager,
                     settings_path=tmp_path / "settings.json")
    qtbot.addWidget(win)
    win.show()
    yield win
    win._closing = True
    manager.shutdown(timeout=2)


def test_window_opens_with_defaults(window):
    assert window.windowTitle() == "Batch Audio Downloader"
    assert window.download_btn.text() == "Download All"
    assert window.quality_combo.currentData() == "auto"
    assert window.parallel_spin.value() == 3
    assert not window.banner.isVisible()
    assert not window.act_pause.isEnabled() and not window.act_cancel.isEnabled()
    menus = [action.text() for action in window.menuBar().actions()]
    assert menus == ["&File", "&Edit", "&Tools", "&View", "&Help"]
    labels = [a.iconText() for a in window.toolbar.actions() if not a.isSeparator()]
    assert labels == ["Paste", "Import", "Clear", "Choose Folder", "Download", "Pause", "Resume", "Cancel",
                      "History", "Settings"]


def test_link_counter(qtbot, window):
    window.links_edit.setPlainText(
        "https://youtu.be/aaaaaaaaaaa\nhttps://www.youtube.com/watch?v=aaaaaaaaaaa\nhttps://youtu.be/bbbbbbbbbbb\nxyz"
    )
    qtbot.waitUntil(lambda: "2 links" in window.counter_label.text(), timeout=2000)
    assert "1 duplicate" in window.counter_label.text()
    assert "1 invalid" in window.counter_label.text()


def test_download_all_queues_and_completes(qtbot, window):
    window.links_edit.setPlainText(
        "https://youtu.be/aaaaaaaaaaa\nhttps://youtu.be/bbbbbbbbbbb\nhttps://youtu.be/ccccccccbad\nnope"
    )
    window.download_btn.click()
    assert window.links_edit.toPlainText() == ""
    assert "Added 3 links" in window.status_label.text()
    qtbot.waitUntil(lambda: not window.manager.is_busy, timeout=10_000)
    model = window.model
    assert model.rowCount() == 4
    statuses = [model.index(row, COL_STATUS).data() for row in range(4)]
    assert statuses == ["Done", "Done", "Failed", "Failed"]
    assert model.index(2, COL_MESSAGE).data() == "Video unavailable"
    assert model.index(0, COL_TITLE).data() == "Song aaaaaaaaaaa"
    # Counters are refreshed through a short coalescing timer: wait for the final values together.
    expected = {"completed": "Completed: 2", "failed": "Failed: 2", "total": "Total: 4"}
    qtbot.waitUntil(
        lambda: all(window.segments[key].text() == text for key, text in expected.items())
        and window.overall_label.text() == "Overall: 100%",
        timeout=5000,
    )
    assert window.act_retry_failed.isEnabled()
    assert window.act_export_failed.isEnabled()
    assert "Finished: 2 completed, 2 failed" in window.status_label.text()


def test_export_failed_links(qtbot, window, tmp_path, monkeypatch):
    window.links_edit.setPlainText("https://youtu.be/ccccccccbad\nhttps://youtu.be/aaaaaaaaaaa")
    window.download_btn.click()
    qtbot.waitUntil(lambda: not window.manager.is_busy, timeout=10_000)
    target = tmp_path / "failed.txt"
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getSaveFileName", lambda *a, **k: (str(target), ""))
    window._export_failed()
    text = target.read_text(encoding="utf-8")
    assert "https://www.youtube.com/watch?v=ccccccccbad" in text
    assert "aaaaaaaaaaa" not in text
    from batch_audio_downloader.core.urls import parse_links

    assert [link.video_id for link in parse_links(text).links] == ["ccccccccbad"]  # re-importable


def test_import_txt_file(qtbot, window, tmp_path):
    links_file = tmp_path / "links.txt"
    links_file.write_text("# list\r\nhttps://youtu.be/aaaaaaaaaaa\r\nhttps://youtu.be/bbbbbbbbbbb\r\n",
                          encoding="utf-8-sig")
    window._import_files([str(links_file)])
    assert "Imported 2 links" in window.status_label.text()
    assert "https://youtu.be/bbbbbbbbbbb" in window.links_edit.toPlainText()


def test_unwritable_destination_is_reported(qtbot, window, tmp_path, monkeypatch):
    blocker = tmp_path / "file.txt"
    blocker.write_text("x")
    window.dest_edit.setText(str(blocker / "sub"))
    window.links_edit.setPlainText("https://youtu.be/aaaaaaaaaaa")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[2]))
    window.download_btn.click()
    assert warnings and "folder" in warnings[0].lower()
    assert window.model.rowCount() == 0


def test_missing_components_banner(qtbot, window):
    window._apply_report(MISSING)
    assert window.banner.isVisible()
    assert "required" in window.banner._label.text()
    window._apply_report(READY)
    assert not window.banner.isVisible()


def test_screenshot(qtbot, window, tmp_path):
    window.resize(1200, 800)
    window.links_edit.setPlainText("https://youtu.be/aaaaaaaaaaa")
    path = Path(tmp_path / "window.png")
    assert window.grab().save(str(path))
    assert path.stat().st_size > 10_000


def test_options_form_controls_job_options(window):
    window.convert_check.setChecked(False)
    assert not window.quality_combo.isEnabled()
    options = window.job_options()
    assert options.convert_mp3 is False and options.extension == ".m4a"
    window.metadata_check.setChecked(False)
    window.skip_check.setChecked(False)
    options = window.job_options()
    assert not options.embed_metadata and not options.embed_thumbnail and not options.skip_existing
    assert window.settings.convert_mp3 is False
    window.convert_check.setChecked(True)
    assert window.quality_combo.isEnabled()


def test_theme_switch_and_columns(qtbot, window, tmp_path):
    from batch_audio_downloader.ui import theme

    window._set_theme("light")
    assert theme.current().name == "light"
    assert window.settings.theme == "light"
    assert window.grab().save(str(tmp_path / "light.png"))
    window._set_theme("dark")
    assert theme.current().name == "dark"
    output_action = next(a for a in window.columns_menu.actions() if a.text() == "Output")
    output_action.setChecked(False)
    from batch_audio_downloader.ui.queue_model import COL_OUTPUT

    assert window.table.isColumnHidden(COL_OUTPUT)
    window._reset_layout()
    assert not window.table.isColumnHidden(COL_OUTPUT)
