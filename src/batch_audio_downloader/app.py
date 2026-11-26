"""Application entry point."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import APP_ID, APP_NAME, __version__, paths

log = logging.getLogger("batch_audio_downloader")


def _fix_std_streams() -> None:
    # A windowed (no console) build has no stdout/stderr; some libraries write to them anyway.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def setup_logging(verbose: bool = False) -> Path:
    log_file = paths.log_dir() / "app.log"
    handler = RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(handler)
    if not paths.is_frozen():
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        root.addHandler(console)
    return log_file


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="BatchAudioDownloader", description=APP_NAME)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--data-dir", help="Use this folder for settings, history and components")
    parser.add_argument("--verbose", action="store_true", help="Write debug information to the log file")
    # Automation hooks used by tests and the build verification (not needed for normal use).
    parser.add_argument("--links", help=argparse.SUPPRESS)
    parser.add_argument("--dest", help=argparse.SUPPRESS)
    parser.add_argument("--start", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--screenshot", help=argparse.SUPPRESS)
    parser.add_argument("--wait", type=float, default=2.0, help=argparse.SUPPRESS)
    parser.add_argument("--self-test", metavar="REPORT", help=argparse.SUPPRESS)
    parser.add_argument("--url", help=argparse.SUPPRESS)
    parser.add_argument("--out", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _set_app_user_model_id() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{APP_ID}.App")
    except Exception:  # pragma: no cover - cosmetic only
        pass


def _install_exception_hooks() -> None:
    def show(exc_type, exc, tb) -> None:
        log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None,
                    APP_NAME,
                    "An unexpected error occurred. Downloads in other rows are not affected.\n\n"
                    + "".join(traceback.format_exception_only(exc_type, exc)).strip()
                    + f"\n\nDetails were written to {paths.log_dir() / 'app.log'}",
                )
        except Exception:  # pragma: no cover
            pass

    sys.excepthook = show

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        log.error("Unhandled exception in thread %s", args.thread, exc_info=(args.exc_type, args.exc_value,
                                                                              args.exc_traceback))

    threading.excepthook = thread_hook


def _warm_up_engine() -> None:
    """Import yt-dlp's extractors in the background so the first download starts faster."""

    def work() -> None:
        try:
            from yt_dlp.extractor import gen_extractor_classes

            gen_extractor_classes()
        except Exception:  # pragma: no cover
            log.debug("Engine warm-up failed", exc_info=True)

    threading.Thread(target=work, name="engine-warmup", daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    _fix_std_streams()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.data_dir:
        os.environ[paths.ENV_HOME] = str(Path(args.data_dir).resolve())
    log_file = setup_logging(args.verbose)
    log.info("Starting %s %s (Python %s, frozen=%s)", APP_NAME, __version__, sys.version.split()[0], paths.is_frozen())

    from . import engine

    engine_info = engine.setup_engine()
    log.info("yt-dlp %s (%s)", engine_info.version, engine_info.source)

    if args.self_test:
        from .selftest import run_self_test

        return run_self_test(Path(args.self_test), engine_info, url=args.url, out_dir=args.out)

    from PySide6.QtCore import QProcess, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .core.deps import check_dependencies
    from .core.history import History
    from .core.queue import QueueManager
    from .core.settings import Settings
    from .ui.main_window import MainWindow, read_text_file, restart_command
    from .ui.theme import apply_theme

    _set_app_user_model_id()
    _install_exception_hooks()
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(paths.resource_path("icon.svg"))))
    settings = Settings.load(paths.settings_file())
    apply_theme(app, settings.theme)
    if args.dest:
        settings.destination = str(Path(args.dest).resolve())
    history = History(paths.history_file())
    report = check_dependencies(engine_info.version, engine_info.source)
    log.info("Dependencies: %s", report.summary())
    manager = QueueManager(history=history)
    window = MainWindow(settings, history, engine_info, report, manager)
    window.restore_previous_session()
    if args.links:
        window.links_edit.setPlainText(read_text_file(args.links))
    window.show()

    automated = bool(args.screenshot or args.start)
    if not automated:
        QTimer.singleShot(2000, window.check_for_engine_update)
    QTimer.singleShot(600, _warm_up_engine)

    if args.start:
        QTimer.singleShot(300, window.download_all)
    if args.screenshot:
        target = args.screenshot

        def capture() -> None:
            window.grab().save(target)
            log.info("Screenshot saved to %s", target)
            window.close()

        if args.start:
            # Capture once the queue is finished (or after --wait seconds as a safety net).
            manager.queue_finished.connect(lambda _stats: QTimer.singleShot(800, capture))
            QTimer.singleShot(int(max(args.wait, 30) * 1000), capture)
        else:
            QTimer.singleShot(int(args.wait * 1000), capture)

    code = app.exec()
    log.info("Exiting with code %s (log: %s)", code, log_file)
    if window.restart_requested:
        program, program_args = restart_command()
        QProcess.startDetached(program, program_args)
    return code
