"""Detection of external tools: FFmpeg/FFprobe and a JavaScript runtime for yt-dlp."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths
from .proc import run_hidden

log = logging.getLogger(__name__)

MIN_NODE_MAJOR = 22


def exe_name(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


@dataclass(frozen=True)
class Tool:
    name: str
    path: str | None = None
    version: str | None = None
    #: "bundled" (next to the exe), "app" (installed by this app), "system" (PATH) or "missing".
    source: str = "missing"

    @property
    def ok(self) -> bool:
        return self.path is not None


@dataclass(frozen=True)
class DependencyReport:
    ffmpeg: Tool
    ffprobe: Tool
    js_runtime: Tool
    ytdlp_version: str | None = None
    ytdlp_source: str = "bundled"
    ejs_version: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def missing_components(self) -> list[str]:
        """Component ids ("ffmpeg", "deno") that the installer can provide."""
        missing = []
        if not (self.ffmpeg.ok and self.ffprobe.ok):
            missing.append("ffmpeg")
        if not self.js_runtime.ok:
            missing.append("deno")
        return missing

    @property
    def ready(self) -> bool:
        return not self.missing_components

    def summary(self) -> str:
        parts = [f"yt-dlp {self.ytdlp_version or '?'}"]
        parts.append(f"FFmpeg {self.ffmpeg.version or 'missing'}" if self.ffmpeg.ok else "FFmpeg missing")
        if self.js_runtime.ok:
            parts.append(f"{self.js_runtime.name.capitalize()} {self.js_runtime.version or ''}".strip())
        else:
            parts.append("JS runtime missing")
        return " · ".join(parts)


def _first_line(cmd: list[str]) -> str | None:
    try:
        proc = run_hidden(cmd, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Could not run %s: %s", cmd, exc)
        return None
    if proc.returncode != 0:
        return None
    text = (proc.stdout or proc.stderr or "").strip()
    return text.splitlines()[0] if text else ""


def ffmpeg_version(path: str) -> str | None:
    line = _first_line([path, "-hide_banner", "-version"])
    if line is None:
        return None
    match = re.search(r"version\s+(\S+)", line)
    version = match.group(1) if match else line
    # "n9.0-12-g1234-20261101" -> "9.0"
    short = re.match(r"n?(\d+(?:\.\d+)+)", version)
    return short.group(1) if short else version[:24]


def deno_version(path: str) -> str | None:
    line = _first_line([path, "--version"])
    if line is None:
        return None
    match = re.search(r"(\d+\.\d+\.\d+)", line)
    return match.group(1) if match else line


def node_version(path: str) -> str | None:
    line = _first_line([path, "--version"])
    if line is None:
        return None
    return line.lstrip("v").strip() or None


def _candidate_dirs(component: str) -> list[tuple[Path, str]]:
    dirs: list[tuple[Path, str]] = []
    for base in paths.bundled_tool_dirs():
        dirs.append((base / component, "bundled"))
        dirs.append((base, "bundled"))
    dirs.append((paths.components_dir() / component, "app"))
    return dirs


def find_ffmpeg() -> tuple[Tool, Tool]:
    for directory, source in _candidate_dirs("ffmpeg"):
        ffmpeg = directory / exe_name("ffmpeg")
        ffprobe = directory / exe_name("ffprobe")
        if ffmpeg.is_file() and ffprobe.is_file():
            version = ffmpeg_version(str(ffmpeg))
            if version is not None:
                return (
                    Tool("ffmpeg", str(ffmpeg), version, source),
                    Tool("ffprobe", str(ffprobe), version, source),
                )
            log.warning("Ignoring broken FFmpeg in %s", directory)
    system_ffmpeg = shutil.which("ffmpeg")
    system_ffprobe = shutil.which("ffprobe")
    if system_ffmpeg and system_ffprobe:
        version = ffmpeg_version(system_ffmpeg)
        if version is not None:
            return (
                Tool("ffmpeg", system_ffmpeg, version, "system"),
                Tool("ffprobe", system_ffprobe, version, "system"),
            )
    return Tool("ffmpeg"), Tool("ffprobe")


def find_js_runtime() -> Tool:
    """Find Deno (preferred), or a recent Node.js on PATH."""
    for directory, source in _candidate_dirs("deno"):
        deno = directory / exe_name("deno")
        if deno.is_file():
            version = deno_version(str(deno))
            if version is not None:
                return Tool("deno", str(deno), version, source)
            log.warning("Ignoring broken Deno at %s", deno)
    system_deno = shutil.which("deno")
    if system_deno:
        version = deno_version(system_deno)
        if version is not None:
            return Tool("deno", system_deno, version, "system")
    system_node = shutil.which("node")
    if system_node:
        version = node_version(system_node)
        try:
            major = int((version or "0").split(".")[0])
        except ValueError:
            major = 0
        if major >= MIN_NODE_MAJOR:
            return Tool("node", system_node, version, "system")
    return Tool("deno")


def ejs_version() -> str | None:
    try:
        import yt_dlp_ejs

        return str(yt_dlp_ejs.version)
    except Exception:
        return None


def toolset_from_report(report: DependencyReport):
    """Build the :class:`~batch_audio_downloader.core.downloader.Toolset` used by download jobs."""
    from .downloader import Toolset

    js = report.js_runtime
    return Toolset(
        ffmpeg=report.ffmpeg.path,
        ffprobe=report.ffprobe.path,
        js_runtime_name=js.name if js.ok else None,
        js_runtime_path=js.path if js.ok else None,
        # Only if the EJS scripts are not bundled, allow yt-dlp to fetch them from GitHub.
        allow_remote_ejs=report.ejs_version is None,
        cache_dir=str(paths.cache_dir()),
    )


def check_dependencies(ytdlp_version: str | None = None, ytdlp_source: str = "bundled") -> DependencyReport:
    ffmpeg, ffprobe = find_ffmpeg()
    js = find_js_runtime()
    return DependencyReport(
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        js_runtime=js,
        ytdlp_version=ytdlp_version,
        ytdlp_source=ytdlp_source,
        ejs_version=ejs_version(),
    )
