"""Headless self test used to verify a build (``BatchAudioDownloader.exe --self-test report.json``)."""

from __future__ import annotations

import json
import platform
import sys
import tempfile
import time
import traceback
from dataclasses import asdict
from pathlib import Path

from . import __version__, paths
from .engine import EngineInfo


class _RecordingListener:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.max_progress = 0.0

    def status(self, status, message: str = "") -> None:
        self.events.append(f"{status.value}: {message}" if message else status.value)

    def info(self, title: str, duration) -> None:
        self.events.append(f"info: {title} ({duration}s)")

    def progress(self, percent: float, speed, eta) -> None:
        self.max_progress = max(self.max_progress, percent)


def run_self_test(report_path: Path, engine: EngineInfo, url: str | None = None, out_dir: str | None = None) -> int:
    report: dict = {
        "app_version": __version__,
        "frozen": paths.is_frozen(),
        "python": sys.version,
        "platform": platform.platform(),
        "executable": sys.executable,
        "engine": asdict(engine),
        "checks": {},
    }
    ok = True

    def check(name: str, func) -> None:
        nonlocal ok
        try:
            report["checks"][name] = {"ok": True, "value": func()}
        except Exception as exc:
            ok = False
            report["checks"][name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def qt_version() -> str:
        import PySide6
        from PySide6 import QtWidgets  # noqa: F401

        return PySide6.__version__

    def youtube_extractor() -> str:
        from yt_dlp.extractor.youtube import YoutubeIE

        return YoutubeIE.IE_NAME

    def ejs() -> str:
        from .core.deps import ejs_version

        version = ejs_version()
        if not version:
            raise RuntimeError("yt-dlp-ejs is not available")
        return version

    def no_gpl_mutagen() -> str:
        try:
            import mutagen  # noqa: F401
        except ImportError:
            return "not bundled"
        if paths.is_frozen():
            raise RuntimeError("mutagen (GPL) is bundled")
        return "present (source checkout only)"

    check("qt", qt_version)
    check("youtube_extractor", youtube_extractor)
    check("yt_dlp_ejs", ejs)
    check("mutagen_excluded", no_gpl_mutagen)

    from .core.deps import check_dependencies, toolset_from_report

    deps = check_dependencies(engine.version, engine.source)
    report["dependencies"] = {
        "ffmpeg": asdict(deps.ffmpeg),
        "ffprobe": asdict(deps.ffprobe),
        "js_runtime": asdict(deps.js_runtime),
        "ejs": deps.ejs_version,
    }

    if url:
        def download() -> dict:
            from .core.downloader import AudioJob, JobControl, NameRegistry
            from .core.media import probe_file
            from .core.models import JobOptions

            target = Path(out_dir).resolve() if out_dir else Path(tempfile.mkdtemp(prefix="bad-selftest-"))
            listener = _RecordingListener()
            from .core.urls import parse_link

            link = parse_link(url)
            job = AudioJob(
                url=link.url or url,
                video_id=link.video_id,
                options=JobOptions(dest_dir=str(target), skip_existing=False),
                tools=toolset_from_report(deps),
                control=JobControl(),
                listener=listener,
                names=NameRegistry(),
            )
            started = time.monotonic()
            result = job.run()
            probe = probe_file(result.path, deps.ffprobe.path)
            return {
                "status": result.status.value,
                "path": result.path,
                "size": result.size,
                "bitrate": result.bitrate,
                "duration": result.duration,
                "seconds": round(time.monotonic() - started, 1),
                "codec": probe.codec,
                "has_cover": probe.has_cover,
                "tags": {k: v for k, v in probe.tags.items() if k in ("title", "artist", "album", "date", "purl")},
                "events": listener.events,
                "max_progress": listener.max_progress,
            }

        check("download", download)

    report["ok"] = ok
    try:
        Path(report_path).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        traceback.print_exc()
        return 2
    return 0 if ok else 1
