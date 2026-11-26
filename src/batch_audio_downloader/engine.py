"""Loading of the yt-dlp engine, preferring an updated copy downloaded by the app.

YouTube changes often, so yt-dlp has to be updated more often than this app is released. The
updater stores the official yt-dlp *zipimport* build (which bundles ``yt-dlp-ejs``) in the data
directory. :func:`setup_engine` must run before anything imports ``yt_dlp``.
"""

from __future__ import annotations

import logging
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import paths

log = logging.getLogger(__name__)

ENGINE_FILE = "yt-dlp"
_VERSION_RE = re.compile(r"""__version__\s*=\s*['"]([^'"]+)['"]""")


@dataclass(frozen=True)
class EngineInfo:
    version: str
    #: "bundled" (shipped with the app) or "updated" (downloaded by the in-app updater).
    source: str
    path: str | None = None


def version_tuple(version: str | None) -> tuple[int, ...]:
    if not version:
        return ()
    return tuple(int(part) for part in re.findall(r"\d+", version))


def zip_engine_version(path: Path) -> str | None:
    """Read ``yt_dlp/version.py`` from a zipimport build without importing it."""
    try:
        with zipfile.ZipFile(path) as archive:
            text = archive.read("yt_dlp/version.py").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    match = _VERSION_RE.search(text)
    return match.group(1) if match else None


def bundled_engine_version() -> str | None:
    try:
        from importlib.metadata import PackageNotFoundError, version

        return version("yt-dlp")
    except PackageNotFoundError:
        return None
    except Exception:  # pragma: no cover - metadata issues in exotic environments
        return None


def override_path() -> Path:
    return paths.engine_dir() / ENGINE_FILE


def _purge_modules() -> None:
    for name in list(sys.modules):
        if name == "yt_dlp" or name.startswith(("yt_dlp.", "yt_dlp_ejs")):
            del sys.modules[name]


_ENGINE: EngineInfo | None = None


def setup_engine() -> EngineInfo:
    """Import yt-dlp, using the updated engine when it is newer than the bundled one."""
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE

    candidate = override_path()
    bundled = bundled_engine_version()
    if candidate.is_file():
        updated = zip_engine_version(candidate)
        if updated and version_tuple(updated) > version_tuple(bundled):
            sys.path.insert(0, str(candidate))
            try:
                import yt_dlp
                import yt_dlp.version

                if yt_dlp.version.__version__ == updated:
                    _ENGINE = EngineInfo(updated, "updated", str(candidate))
                    log.info("Using updated yt-dlp %s from %s", updated, candidate)
                    return _ENGINE
                log.warning("Updated engine did not load (got %s); using bundled", yt_dlp.version.__version__)
            except Exception:
                log.exception("Updated yt-dlp engine failed to load; falling back to the bundled one")
            if str(candidate) in sys.path:
                sys.path.remove(str(candidate))
            _purge_modules()

    import yt_dlp.version

    _ENGINE = EngineInfo(yt_dlp.version.__version__, "bundled")
    return _ENGINE


def current_engine() -> EngineInfo:
    return _ENGINE or setup_engine()
