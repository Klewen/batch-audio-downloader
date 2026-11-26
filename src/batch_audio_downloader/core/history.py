"""Download history stored in SQLite."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id    TEXT,
    url         TEXT NOT NULL,
    title       TEXT,
    file_path   TEXT,
    status      TEXT NOT NULL,
    error       TEXT,
    bitrate     INTEGER,
    file_size   INTEGER,
    duration    REAL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_video ON downloads(video_id);
CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at);
"""


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    video_id: str | None
    url: str
    title: str | None
    file_path: str | None
    status: str
    error: str | None
    bitrate: int | None
    file_size: int | None
    duration: float | None
    created_at: str

    @property
    def created_local(self) -> datetime:
        return datetime.fromisoformat(self.created_at).astimezone()


class History:
    """Thread-safe access to the history database (one short-lived connection per call)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def add(
        self,
        *,
        url: str,
        status: str,
        video_id: str | None = None,
        title: str | None = None,
        file_path: str | None = None,
        error: str | None = None,
        bitrate: int | None = None,
        file_size: int | None = None,
        duration: float | None = None,
    ) -> int:
        created = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock, closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                "INSERT INTO downloads (video_id, url, title, file_path, status, error, bitrate, file_size,"
                " duration, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (video_id, url, title, file_path, status, error, bitrate, file_size, duration, created),
            )
            return int(cursor.lastrowid)

    def entries(self, limit: int = 1000, search: str = "") -> list[HistoryEntry]:
        query = "SELECT * FROM downloads"
        params: list = []
        if search:
            query += " WHERE title LIKE ? OR url LIKE ? OR file_path LIKE ?"
            like = f"%{search}%"
            params = [like, like, like]
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()
        return [HistoryEntry(**dict(row)) for row in rows]

    def find_completed(self, video_id: str, dest_dir: Path | str | None = None) -> HistoryEntry | None:
        """Latest successful download of ``video_id`` whose file still exists (optionally in ``dest_dir``)."""
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM downloads WHERE video_id = ? AND status IN ('done', 'skipped')"
                " AND file_path IS NOT NULL ORDER BY id DESC",
                (video_id,),
            ).fetchall()
        for row in rows:
            entry = HistoryEntry(**dict(row))
            path = Path(entry.file_path)
            if not path.is_file():
                continue
            if dest_dir is not None:
                try:
                    if not path.parent.samefile(dest_dir):
                        continue
                except OSError:
                    continue
            return entry
        return None

    def delete(self, entry_ids: list[int]) -> None:
        if not entry_ids:
            return
        marks = ",".join("?" for _ in entry_ids)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(f"DELETE FROM downloads WHERE id IN ({marks})", entry_ids)

    def clear(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM downloads")

    def count(self) -> int:
        with self._lock, closing(self._connect()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0])
