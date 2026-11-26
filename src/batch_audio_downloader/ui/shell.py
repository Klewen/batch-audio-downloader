"""Small Windows shell helpers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices


def open_folder(path: str | Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal_in_explorer(path: str | Path) -> None:
    """Open Explorer with ``path`` selected (falls back to opening its folder)."""
    path = Path(path)
    if os.name == "nt" and path.exists():
        try:
            subprocess.Popen(["explorer.exe", f"/select,{path}"])
            return
        except OSError:
            pass
    open_folder(path.parent if path.is_file() else path)
