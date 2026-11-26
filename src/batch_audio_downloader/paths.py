"""Filesystem locations used by the application."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_ID

#: Environment variable that overrides the data directory (used by tests and portable setups).
ENV_HOME = "BATCH_AUDIO_DOWNLOADER_HOME"


def is_frozen() -> bool:
    """True when running from a PyInstaller build."""
    return bool(getattr(sys, "frozen", False))


def data_dir() -> Path:
    """Per-user directory for settings, history, logs and downloaded components."""
    override = os.environ.get(ENV_HOME)
    if override:
        base = Path(override)
    else:
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        base = Path(root) / APP_ID if root else Path.home() / f".{APP_ID.lower()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _subdir(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def components_dir() -> Path:
    """Where FFmpeg and Deno are installed by the in-app component installer."""
    return _subdir("components")


def engine_dir() -> Path:
    """Where an updated yt-dlp engine (zipimport build) is stored."""
    return _subdir("engine")


def cache_dir() -> Path:
    return _subdir("cache")


def log_dir() -> Path:
    return _subdir("logs")


def settings_file() -> Path:
    return data_dir() / "settings.json"


def history_file() -> Path:
    return data_dir() / "history.db"


def session_file() -> Path:
    return data_dir() / "session.json"


def app_base_dir() -> Path:
    """Directory of the executable (frozen) or of the package (source checkout)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_tool_dirs() -> list[Path]:
    """Directories that may contain tools shipped next to the executable (installer build)."""
    if not is_frozen():
        return []
    base = app_base_dir()
    return [base / "tools", base]


def resource_path(name: str) -> Path:
    """Path of a file in the package ``resources`` directory (works when frozen too)."""
    return Path(__file__).resolve().parent / "resources" / name


def notices_file() -> Path:
    """THIRD_PARTY_NOTICES.md (bundled into resources for builds, repository root in a checkout)."""
    bundled = resource_path("THIRD_PARTY_NOTICES.md")
    if bundled.exists():
        return bundled
    return Path(__file__).resolve().parents[2] / "THIRD_PARTY_NOTICES.md"


def default_download_dir() -> Path:
    """The user's Music folder (respecting folder redirection), falling back to Downloads/home."""
    music = _known_folder("{4BD8D571-6D19-48D3-BE97-422220080E43}")
    candidates = [music, Path.home() / "Music", Path.home() / "Downloads", Path.home()]
    for candidate in candidates:
        if candidate and candidate.is_dir():
            return candidate
    return Path.home()


def _known_folder(guid: str) -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8),
            ]

        raw = uuid.UUID(guid).bytes_le
        folder_id = GUID.from_buffer_copy(raw)
        path_ptr = ctypes.c_wchar_p()
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr)
        )
        if result != 0:
            return None
        try:
            return Path(path_ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(path_ptr)
    except Exception:  # pragma: no cover - best effort only
        return None
