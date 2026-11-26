"""Persistent user settings stored as JSON."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

QUALITY_CHOICES = ("auto", "128", "192", "256", "320")
TEMPLATE_CHOICES = ("title", "artist_title")
THEME_CHOICES = ("dark", "light")
MIN_CONCURRENCY, MAX_CONCURRENCY = 1, 8
MIN_RETRIES, MAX_RETRIES = 0, 10


@dataclass
class Settings:
    destination: str = ""
    quality: str = "auto"
    concurrency: int = 3
    max_retries: int = 3
    skip_existing: bool = True
    convert_mp3: bool = True
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    square_thumbnail: bool = True
    filename_template: str = "title"
    check_engine_updates: bool = True
    last_update_check: float = 0.0
    last_import_dir: str = ""
    theme: str = "dark"
    show_toolbar: bool = True
    show_statusbar: bool = True
    window_geometry: str = ""
    splitter_state: str = ""
    header_state: str = ""

    def normalized(self) -> Settings:
        """Return a copy with every value coerced into its valid range."""
        defaults = Settings()
        data = {}
        for f in fields(self):
            value = getattr(self, f.name)
            default = getattr(defaults, f.name)
            if isinstance(default, bool):
                value = value if isinstance(value, bool) else default
            elif isinstance(default, int):
                value = value if isinstance(value, int) and not isinstance(value, bool) else default
            elif isinstance(default, float):
                value = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default
            elif isinstance(default, str):
                value = value if isinstance(value, str) else default
            data[f.name] = value
        data["quality"] = data["quality"] if data["quality"] in QUALITY_CHOICES else defaults.quality
        if data["filename_template"] not in TEMPLATE_CHOICES:
            data["filename_template"] = defaults.filename_template
        if data["theme"] not in THEME_CHOICES:
            data["theme"] = defaults.theme
        data["concurrency"] = min(MAX_CONCURRENCY, max(MIN_CONCURRENCY, data["concurrency"]))
        data["max_retries"] = min(MAX_RETRIES, max(MIN_RETRIES, data["max_retries"]))
        return Settings(**data)

    @classmethod
    def load(cls, path: Path) -> Settings:
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError) as exc:
            log.warning("Settings file %s is unreadable (%s); using defaults", path, exc)
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        settings = cls()
        for key, value in raw.items():
            if key in known:
                setattr(settings, key, value)
        return settings.normalized()

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self.normalized()), indent=2, ensure_ascii=False)
        # Write atomically so a crash never leaves a half-written settings file behind.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
