"""Persist unfinished queue items so they survive closing (or crashing) the app."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

SESSION_VERSION = 1


def save_session(path: Path, entries: list[dict]) -> None:
    path = Path(path)
    if not entries:
        clear_session(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": SESSION_VERSION, "items": entries}, ensure_ascii=False, indent=1)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".session-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("Could not save session: %s", exc)
        try:
            os.unlink(tmp)
        except OSError:
            pass


def load_session(path: Path) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        log.warning("Ignoring unreadable session file: %s", exc)
        return []
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("url"), str)]


def clear_session(path: Path) -> None:
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("Could not remove session file: %s", exc)
