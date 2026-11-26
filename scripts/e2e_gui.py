"""End-to-end check of the real application window with real downloads.

Drives the actual MainWindow (visible on screen) through the main user journeys and writes
screenshots to docs/screenshots plus a JSON report. Only Creative Commons (CC BY) licensed videos
are downloaded.

    python scripts/e2e_gui.py --data-dir .devdata/e2e --out .devdata/e2e-music
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screenshots"

CC_LINKS = [
    "https://www.youtube.com/watch?v=JOhiWY7XmoY",  # Caminandes 1: Llama Drama (CC BY)
    "https://youtu.be/SkVqJ1SGeL0",  # Caminandes 3: Llamigos (CC BY, Blender)
    "https://www.youtube.com/watch?v=aqz-KE-bpKQ",  # Big Buck Bunny (CC BY, Blender)
    "https://www.youtube.com/watch?v=RJnKaAtBPhA",  # The Daily Dweebs (CC BY 4.0, Blender Studio)
    "https://www.youtube.com/watch?v=PVGeM40dABA",  # Coffee Run (CC BY 4.0, Blender Studio)
]
EXTRA_LINES = [
    "https://youtu.be/JOhiWY7XmoY?si=duplicate",  # duplicate of the first link
    "https://www.youtube.com/watch?v=xxxxxxxxxxx",  # unavailable video
    "https://example.com/not-youtube",  # invalid link
]
LONG_CC_VIDEO = "https://www.youtube.com/watch?v=JP5Ztxs1v2U"  # The Daily Dweebs @ Blender Conference (CC BY)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(ROOT / ".devdata" / "e2e"))
    parser.add_argument("--out", default=str(ROOT / ".devdata" / "e2e-music"))
    parser.add_argument("--fresh", action="store_true", help="delete data and output folders first")
    parser.add_argument("--ratelimit", default="350000", help="bytes/s, so pausing is observable")
    args = parser.parse_args()

    import faulthandler

    faulthandler.dump_traceback_later(240, repeat=True)
    data_dir, out_dir = Path(args.data_dir), Path(args.out)
    if args.fresh:
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(out_dir, ignore_errors=True)
    os.environ["BATCH_AUDIO_DOWNLOADER_HOME"] = str(data_dir.resolve())
    os.environ["BATCH_AUDIO_DOWNLOADER_RATELIMIT"] = args.ratelimit
    SHOTS.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / "src"))

    from batch_audio_downloader import engine, paths
    from batch_audio_downloader.app import setup_logging

    setup_logging(verbose=False)
    engine_info = engine.setup_engine()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from batch_audio_downloader.core.deps import check_dependencies
    from batch_audio_downloader.core.history import History
    from batch_audio_downloader.core.media import probe_file, verify_mp3
    from batch_audio_downloader.core.models import Status
    from batch_audio_downloader.core.queue import QueueManager
    from batch_audio_downloader.core.settings import Settings
    from batch_audio_downloader.ui import theme as theme_module
    from batch_audio_downloader.ui.history_dialog import HistoryDialog
    from batch_audio_downloader.ui.main_window import MainWindow
    from batch_audio_downloader.ui.settings_dialog import SettingsDialog
    from batch_audio_downloader.ui.task_dialog import TaskDialog
    from batch_audio_downloader.ui.theme import apply_theme

    app = QApplication(sys.argv[:1])
    apply_theme(app)
    report: dict = {"steps": {}}

    def step(name: str, ok: bool, **details) -> None:
        report["steps"][name] = {"ok": bool(ok), **details}
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {json.dumps(details, ensure_ascii=False)[:300]}", flush=True)

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_until(condition, timeout: float, what: str) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.05)
        print(f"   timeout waiting for: {what}", flush=True)
        return False

    def shot(window_or_widget, name: str) -> None:
        pump(0.4)
        window_or_widget.grab().save(str(SHOTS / name))

    def new_window(history: History) -> MainWindow:
        settings = Settings.load(paths.settings_file())
        settings.destination = str(out_dir.resolve())
        settings.concurrency = 3
        deps = check_dependencies(engine_info.version, engine_info.source)
        manager = QueueManager(history=history)
        win = MainWindow(settings, history, engine_info, deps, manager)
        win.restore_previous_session()
        win.resize(1180, 760)
        win.show()
        pump(0.5)
        return win

    history = History(paths.history_file())
    window = new_window(history)
    m = window.manager

    # 1. Components ----------------------------------------------------------------------------
    if not window.report.ready or "ffmpeg" in window.report.missing_components:
        shot(window, "01-first-run.png")
        state = {"started": False, "shot": False}
        timer = QTimer()

        def drive() -> None:
            dialog = QApplication.activeModalWidget()
            state["ticks"] = state.get("ticks", 0) + 1
            if state["ticks"] % 50 == 1:
                detail = ""
                if isinstance(dialog, TaskDialog):
                    running = dialog._thread is not None
                    detail = f" stage={dialog._stage.text()!r} running={running} ok={dialog.succeeded}"
                print(f"   driver tick {state['ticks']}: modal={type(dialog).__name__}{detail}", flush=True)
            if not isinstance(dialog, TaskDialog):
                return
            if dialog._thread is None and state["started"] and not dialog.succeeded \
                    and dialog._stage.text() not in ("", "Starting…"):
                print("   install failed:", dialog._stage.text(), flush=True)
                timer.stop()
                dialog._close.click()
                return
            if not state["started"]:
                dialog._start.click()
                state["started"] = True
            elif dialog._thread is not None and not state["shot"] and dialog._bar.maximum() == 1000 \
                    and dialog._bar.value() > 250:
                dialog.grab().save(str(SHOTS / "02-install-components.png"))
                state["shot"] = True
            elif dialog._thread is None and dialog.succeeded:
                timer.stop()
                dialog._close.click()

        timer.timeout.connect(drive)
        timer.start(150)
        started = time.monotonic()
        ready = window.install_components()
        step("install_components_via_dialog", ready, seconds=round(time.monotonic() - started, 1),
             summary=window.report.summary())
    else:
        step("install_components_via_dialog", True, skipped="components already present")
    deps = window.report
    if not deps.ready:
        print("Components missing - cannot continue", flush=True)
        return 1

    # 2. Queue links ----------------------------------------------------------------------------
    window.links_edit.setPlainText("\n".join(["# CC BY test links", *CC_LINKS, *EXTRA_LINES]))
    pump(0.4)
    counter = window.counter_label.text()
    step("link_counter", "6 links" in counter and "1 duplicate" in counter and "1 invalid" in counter,
         counter=counter)
    shot(window, "03-links-pasted.png")
    window.download_btn.click()
    pump(0.3)
    queued = window.model.rowCount()
    step("download_all_queues_links", queued == 7, rows=queued, status=window.status_label.text())

    started_ok = wait_until(lambda: sum(it.status is Status.DOWNLOADING and it.progress > 8 for it in m.items) >= 2,
                            120, "two active downloads")
    step("parallel_downloads_running", started_ok and m.active_count <= 3, active_threads=m.active_count)
    shot(window, "04-downloading.png")

    # 3. Pause / resume ---------------------------------------------------------------------------
    window.act_pause.trigger()
    paused_ok = wait_until(lambda: all(it.status is not Status.DOWNLOADING for it in m.items), 30, "pause")
    pump(1.0)
    snapshot = {it.id: it.progress for it in m.items}
    threads_before = m.active_count
    pump(4.0)
    unchanged = all(abs(snapshot[it.id] - it.progress) < 0.01 for it in m.items if it.status is Status.PAUSED)
    paused_rows = sum(it.status is Status.PAUSED for it in m.items)
    step("pause_stops_progress", paused_ok and unchanged and paused_rows >= 1, paused_rows=paused_rows,
         threads=threads_before, resume_enabled=window.act_resume.isEnabled())
    shot(window, "05-paused.png")
    window.act_resume.trigger()
    resumed = wait_until(lambda: any(it.status is Status.DOWNLOADING for it in m.items) or not m.is_busy, 30,
                         "resume")
    step("resume_continues", resumed)

    finished = wait_until(lambda: not m.is_busy, 600, "queue to finish")
    stats = m.stats()
    rows = [(it.display_title[:40], it.status.value, it.message[:60]) for it in m.items]
    step("queue_finished", finished and stats.completed == 5 and stats.failed == 2, completed=stats.completed,
         failed=stats.failed, rows=rows)
    shot(window, "06-finished.png")

    # 4. Verify files ----------------------------------------------------------------------------
    files = []
    all_ok = True
    for path in sorted(out_dir.glob("*.mp3")):
        try:
            probe = verify_mp3(path, deps.ffprobe.path, None, deps.ffmpeg.path)
            tags = probe_file(path, deps.ffprobe.path).tags
            files.append({"file": path.name, "seconds": round(probe.duration, 1), "kbps": round(probe.bitrate / 1000),
                          "cover": probe.has_cover, "artist": tags.get("artist"), "title": tags.get("title")})
        except Exception as exc:
            all_ok = False
            files.append({"file": path.name, "error": str(exc)})
    leftovers = [p.name for p in out_dir.iterdir() if p.name.startswith(".")]
    step("mp3_files_valid_and_playable", all_ok and len(files) == 5 and not leftovers, files=files,
         leftovers=leftovers)

    # 5. Already downloaded detection --------------------------------------------------------------
    window.manager.clear_finished()
    window.links_edit.setPlainText("\n".join(CC_LINKS[:3]))
    window.download_btn.click()
    wait_until(lambda: not m.is_busy, 120, "skip run")
    skipped = [it.status for it in m.items if it.video_id in ("JOhiWY7XmoY", "SkVqJ1SGeL0", "aqz-KE-bpKQ")]
    step("previously_downloaded_are_skipped", skipped == [Status.SKIPPED] * 3,
         messages=[it.message for it in m.items if it.status is Status.SKIPPED],
         mp3_count=len(list(out_dir.glob("*.mp3"))))

    # 6. Retry button on a failed row ----------------------------------------------------------------
    failed_row = next(i for i, it in enumerate(m.items) if it.status is Status.FAILED and it.can_retry)
    window._retry_row(failed_row)
    wait_until(lambda: not m.is_busy, 120, "retry")
    step("retry_failed_row", m.items[failed_row].status is Status.FAILED and m.items[failed_row].attempts >= 1,
         message=m.items[failed_row].message)

    # 7. Cancel --------------------------------------------------------------------------------------
    window.links_edit.setPlainText(LONG_CC_VIDEO)
    window.download_btn.click()
    wait_until(lambda: any(it.status is Status.DOWNLOADING and it.progress > 2 for it in m.items), 120, "long dl")
    original_question = QMessageBox.question
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)  # "Yes, cancel"
    try:
        window.act_cancel.trigger()
    finally:
        QMessageBox.question = original_question
    cancelled = wait_until(lambda: not m.is_busy, 30, "cancel")
    long_item = next(it for it in m.items if it.video_id == "JP5Ztxs1v2U")
    temp_dir = out_dir / ".batch-audio-downloader-temp"
    temp_left = sorted(p.name for p in temp_dir.glob("JP5Ztxs1v2U*")) if temp_dir.exists() else []
    step("cancel_stops_and_cleans_up", cancelled and long_item.status is Status.CANCELLED and not temp_left,
         status=long_item.status.value, temp_files=temp_left)
    shot(window, "07-cancelled.png")

    # 8. Quit during download, then restore the session and resume -------------------------------------
    window.download_btn.click()  # cancelled items are queued again
    wait_until(lambda: any(it.status is Status.DOWNLOADING and it.progress > 3 for it in m.items), 120,
               "download before quit")
    progress_at_quit = next(it.progress for it in m.items if it.video_id == "JP5Ztxs1v2U")

    original_exec = QMessageBox.exec

    def exec_and_quit(box) -> int:
        # Click "Quit" from inside the box's own event loop, like a user would.
        quit_button = next((b for b in box.buttons() if b.text() == "Quit"), None)
        if quit_button is not None:
            QTimer.singleShot(300, quit_button.click)
        return original_exec(box)

    QMessageBox.exec = exec_and_quit
    try:
        window.close()
    finally:
        QMessageBox.exec = original_exec
    pump(1.0)
    session = json.loads(paths.session_file().read_text(encoding="utf-8")) if paths.session_file().exists() else {}
    partial = sorted(p.name for p in temp_dir.glob("JP5Ztxs1v2U*")) if temp_dir.exists() else []
    step("quit_saves_session_and_keeps_partial", bool(session.get("items")) and any(".part" in n for n in partial),
         session_items=len(session.get("items", [])), partial=partial, progress_at_quit=round(progress_at_quit, 1))

    window = new_window(history)
    m = window.manager
    restored = m.stats().pending
    banner = window.banner._label.text()
    shot(window, "08-session-restored.png")
    window.download_btn.click()
    resumed_ok = wait_until(lambda: any(it.status is Status.DOWNLOADING and it.progress > 0 for it in m.items), 120,
                            "resumed download")
    first_progress = next((it.progress for it in m.items if it.video_id == "JP5Ztxs1v2U"), 0)
    step("restored_download_resumes_from_partial", restored == 1 and resumed_ok and first_progress >= progress_at_quit
         - 1, restored=restored, banner=banner, progress_after_resume=round(first_progress, 1))
    os.environ["BATCH_AUDIO_DOWNLOADER_RATELIMIT"] = ""
    # Let it finish at full speed (rate limit only applies to new jobs; cancel and restart quickly).
    finished = wait_until(lambda: not m.is_busy, 900, "long download")
    long_item = next(it for it in m.items if it.video_id == "JP5Ztxs1v2U")
    long_ok = long_item.status is Status.DONE
    if long_ok:
        probe = verify_mp3(long_item.output_path, deps.ffprobe.path, 1115, deps.ffmpeg.path)
        step("resumed_file_complete", abs(probe.duration - 1115) < 5, seconds=round(probe.duration, 1))
    else:
        step("resumed_file_complete", False, status=long_item.status.value, message=long_item.message)

    # 9. Dialog screenshots ----------------------------------------------------------------------------
    settings_dialog = SettingsDialog(window.settings, window.report, engine_info.source, window)
    settings_dialog.show()
    shot(settings_dialog, "09-settings.png")
    settings_dialog.close()
    history_dialog = HistoryDialog(history, window)
    history_dialog.resize(1100, 520)
    history_dialog.show()
    shot(history_dialog, "10-history.png")
    step("history_lists_downloads", history.count() >= 6, entries=history.count())
    history_dialog.close()

    # 10. Classic light theme --------------------------------------------------------------------------
    window._set_theme("light")
    shot(window, "11-light-theme.png")
    step("light_theme", theme_module.current().name == "light")
    window._set_theme("dark")

    window._closing = True
    window.close()
    m.shutdown(timeout=3)
    report["ok"] = all(s["ok"] for s in report["steps"].values())
    (data_dir / "e2e-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("OVERALL:", "PASS" if report["ok"] else "FAIL", flush=True)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
