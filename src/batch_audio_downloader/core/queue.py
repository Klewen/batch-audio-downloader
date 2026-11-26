"""The download queue: runs jobs on worker threads with a concurrency limit.

All public methods and all signals of :class:`QueueManager` live on the UI thread. Worker
threads only talk to the manager through the queued signals of a private bridge object, so the
user interface never blocks while yt-dlp or FFmpeg are working.
"""

from __future__ import annotations

import itertools
import logging
import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .downloader import (
    AudioJob,
    JobControl,
    JobResult,
    NameRegistry,
    PlaylistJob,
    PlaylistResult,
    Toolset,
    cleanup_temp_files,
    remove_temp_dir_if_empty,
)
from .errors import ClassifiedError, ErrorKind, classify
from .models import (
    FINAL_STATUSES,
    PENDING_STATUSES,
    DownloadItem,
    JobOptions,
    QueueStats,
    Status,
)
from .urls import LinkKind, ParsedLink, parse_link

log = logging.getLogger(__name__)

DEFAULT_RETRY_DELAYS = (3.0, 10.0, 30.0, 60.0)
RATE_LIMIT_DELAYS = (60.0, 180.0, 300.0)
NETWORK_POLL_MS = 5000


def is_online(timeout: float = 4.0) -> bool:
    """Cheap connectivity probe (TCP connect to YouTube)."""
    try:
        with socket.create_connection(("www.youtube.com", 443), timeout=timeout):
            return True
    except OSError:
        return False


def format_delay(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min" if not rest else f"{minutes} min {rest} s"


@dataclass
class AddResult:
    added: int = 0
    duplicates: int = 0
    invalid: int = 0
    requeued: int = 0


class _Bridge(QObject):
    """Signals emitted from worker threads and delivered on the UI thread."""

    status = Signal(int, object, str)
    info = Signal(int, str, object)
    progress = Signal(int, float, object, object)
    finished = Signal(int, object)
    failed = Signal(int, object)
    cancelled = Signal(int)
    online = Signal(bool)


class _Listener:
    def __init__(self, bridge: _Bridge, item_id: int):
        self._bridge = bridge
        self._id = item_id

    def status(self, status: Status, message: str = "") -> None:
        self._bridge.status.emit(self._id, status, message)

    def info(self, title: str, duration: float | None) -> None:
        self._bridge.info.emit(self._id, title, duration)

    def progress(self, percent: float, speed: float | None, eta: float | None) -> None:
        self._bridge.progress.emit(self._id, float(percent), speed, eta)


JobFactory = Callable[[DownloadItem, JobControl, _Listener], object]


class QueueManager(QObject):
    rows_about_to_insert = Signal(int, int)
    rows_inserted = Signal()
    rows_about_to_remove = Signal(int, int)
    rows_removed = Signal()
    item_changed = Signal(int)
    stats_changed = Signal(object)
    running_changed = Signal(bool)
    paused_changed = Signal(bool)
    #: (level, text) where level is "info", "warning" or "error".
    notice = Signal(str, str)
    #: (action, text) where action is "update_engine" or "install_components".
    action_required = Signal(str, str)
    queue_finished = Signal(object)
    item_finished = Signal(object)
    session_changed = Signal()

    def __init__(
        self,
        history=None,
        job_factory: JobFactory | None = None,
        connectivity_check: Callable[[], bool] = is_online,
        retry_delays: Iterable[float] = DEFAULT_RETRY_DELAYS,
        rate_limit_delays: Iterable[float] = RATE_LIMIT_DELAYS,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.items: list[DownloadItem] = []
        self._index: dict[int, int] = {}
        self._ids = itertools.count(1)
        self._tokens = itertools.count(1)
        self._history = history
        self._job_factory = job_factory or self._default_job_factory
        self._connectivity_check = connectivity_check
        self._retry_delays = tuple(retry_delays) or DEFAULT_RETRY_DELAYS
        self._rate_delays = tuple(rate_limit_delays) or RATE_LIMIT_DELAYS

        self.concurrency = 3
        self.max_retries = 3
        self.tools = Toolset(None, None)
        self.names = NameRegistry()

        self._resume_event = threading.Event()
        self._resume_event.set()
        self._controls: dict[int, JobControl] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._running = False
        self._paused = False
        self._shutting_down = False
        self._offline = False
        self._network_check_running = False
        self._dest_dirs: set[str] = set()
        self._requested_actions: set[str] = set()

        self._bridge = _Bridge(self)
        self._bridge.status.connect(self._on_status)
        self._bridge.info.connect(self._on_info)
        self._bridge.progress.connect(self._on_progress)
        self._bridge.finished.connect(self._on_finished)
        self._bridge.failed.connect(self._on_failed)
        self._bridge.cancelled.connect(self._on_cancelled)
        self._bridge.online.connect(self._on_online)

        self._network_timer = QTimer(self)
        self._network_timer.setInterval(NETWORK_POLL_MS)
        self._network_timer.timeout.connect(self._poll_network)

        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(60)
        self._stats_timer.timeout.connect(lambda: self.stats_changed.emit(self.stats()))

    # ------------------------------------------------------------------ properties / lookups

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def active_count(self) -> int:
        return len(self._threads)

    @property
    def is_busy(self) -> bool:
        return self._running or bool(self._threads)

    def item_by_id(self, item_id: int) -> DownloadItem | None:
        row = self._index.get(item_id)
        return self.items[row] if row is not None else None

    def row_of(self, item_id: int) -> int | None:
        return self._index.get(item_id)

    def failed_items(self) -> list[DownloadItem]:
        return [it for it in self.items if it.status in (Status.FAILED, Status.CANCELLED)]

    def has_pending(self) -> bool:
        return any(it.status in PENDING_STATUSES for it in self.items)

    def stats(self) -> QueueStats:
        stats = QueueStats()
        weight = 0.0
        for item in self.items:
            stats.total += 1
            status = item.status
            if status is Status.DONE:
                stats.completed += 1
                weight += 1.0
            elif status is Status.SKIPPED:
                stats.completed += 1
                stats.skipped += 1
                weight += 1.0
            elif status is Status.FAILED:
                stats.failed += 1
                weight += 1.0
            elif status is Status.CANCELLED:
                stats.cancelled += 1
                weight += 1.0
            elif status in PENDING_STATUSES:
                stats.pending += 1
            else:
                stats.active += 1
                if status is Status.CONVERTING:
                    weight += 0.95
                elif status in (Status.DOWNLOADING, Status.PAUSED):
                    weight += 0.9 * max(0.0, min(item.progress, 100.0)) / 100.0
        stats.progress = weight / stats.total if stats.total else 0.0
        return stats

    # ------------------------------------------------------------------ configuration

    def set_tools(self, tools: Toolset) -> None:
        self.tools = tools

    def set_concurrency(self, value: int) -> None:
        self.concurrency = max(1, int(value))
        self._schedule()

    def set_max_retries(self, value: int) -> None:
        self.max_retries = max(0, int(value))

    # ------------------------------------------------------------------ adding / removing

    def add_links(self, links: Iterable[ParsedLink], options: JobOptions) -> AddResult:
        result = AddResult()
        by_key = {it.key: it for it in self.items if it.key}
        invalid_seen = {it.url for it in self.items if it.kind is LinkKind.INVALID}
        new_items: list[DownloadItem] = []
        for link in links:
            if link.kind is LinkKind.INVALID:
                if link.raw in invalid_seen:
                    result.duplicates += 1
                    continue
                invalid_seen.add(link.raw)
                result.invalid += 1
                new_items.append(
                    DownloadItem(
                        id=next(self._ids),
                        url=link.raw,
                        kind=LinkKind.INVALID,
                        title=link.raw,
                        status=Status.FAILED,
                        message=link.reason or "Not a valid YouTube link.",
                        error_kind=ErrorKind.INVALID_URL,
                        retryable=False,
                        options=options,
                    )
                )
                continue
            existing = by_key.get(link.key)
            if existing is not None:
                if existing.status in (Status.FAILED, Status.CANCELLED) and existing.retryable:
                    self._requeue(existing, options)
                    result.requeued += 1
                else:
                    result.duplicates += 1
                continue
            item = DownloadItem(
                id=next(self._ids),
                url=link.url or link.raw,
                kind=link.kind,
                key=link.key,
                video_id=link.video_id,
                options=options,
            )
            by_key[link.key] = item
            new_items.append(item)
            result.added += 1
        self._insert(len(self.items), new_items)
        return result

    def restore_session(self, entries: list[dict], default_options: JobOptions) -> int:
        by_key = {it.key for it in self.items if it.key}
        new_items: list[DownloadItem] = []
        for entry in entries:
            link = parse_link(entry.get("url", ""))
            if not link.is_valid or link.key in by_key:
                continue
            by_key.add(link.key)
            raw_options = entry.get("options")
            options = JobOptions.from_dict(raw_options) if isinstance(raw_options, dict) else default_options
            title = entry.get("title") if isinstance(entry.get("title"), str) else ""
            new_items.append(
                DownloadItem(
                    id=next(self._ids),
                    url=link.url,
                    kind=link.kind,
                    key=link.key,
                    video_id=link.video_id,
                    title=title,
                    options=options,
                )
            )
        self._insert(len(self.items), new_items)
        return len(new_items)

    def session_entries(self) -> list[dict]:
        entries = []
        for item in self.items:
            if item.kind is LinkKind.INVALID or item.status in FINAL_STATUSES:
                continue
            entries.append(
                {
                    "url": item.url,
                    "title": item.title,
                    "options": item.options.to_dict() if item.options else None,
                }
            )
        return entries

    def remove_items(self, item_ids: Iterable[int]) -> int:
        removed = 0
        for item_id in list(item_ids):
            item = self.item_by_id(item_id)
            if item is None or item.id in self._threads:
                continue
            self._remove_row(self._index[item.id])
            removed += 1
        if removed:
            self._session_dirty()
            self._check_finished()
        return removed

    def clear_finished(self) -> int:
        ids = [it.id for it in self.items if it.status in (Status.DONE, Status.SKIPPED)]
        return self.remove_items(ids)

    def clear_all(self) -> int:
        return self.remove_items([it.id for it in self.items])

    # ------------------------------------------------------------------ control

    def start(self, options: JobOptions | None = None) -> None:
        """Start (or continue) processing. Cancelled items are queued again."""
        if self._shutting_down:
            return
        for item in self.items:
            if item.status is Status.CANCELLED and item.retryable:
                self._requeue(item, options)
            elif item.status is Status.QUEUED and options is not None:
                item.options = options
        self._set_paused(False)
        if not self._running:
            self._running = True
            self.running_changed.emit(True)
        self._requested_actions.clear()
        self._schedule()
        self._stats_dirty()

    def pause(self) -> None:
        if self._paused:
            return
        self._set_paused(True)
        for item in self.items:
            if item.status is Status.QUEUED:
                self._changed(item)

    def resume(self) -> None:
        self._set_paused(False)
        if not self._running and self.has_pending():
            self._running = True
            self.running_changed.emit(True)
        self._schedule()

    def cancel_all(self) -> None:
        for item in self.items:
            if item.status in PENDING_STATUSES:
                item.status = Status.CANCELLED
                item.message = "Cancelled"
                item.reset_progress()
                self._changed(item)
        for item_id, control in list(self._controls.items()):
            control.cancel(keep_partial=False)
            item = self.item_by_id(item_id)
            if item is not None:
                item.status = Status.CANCELLING
                item.message = "Cancelling…"
                item.speed = item.eta = None
                self._changed(item)
        self._network_timer.stop()
        self._resume_event.set()
        if self._paused:
            self._paused = False
            self.paused_changed.emit(False)
        if self._running:
            self._running = False
            self.running_changed.emit(False)
        self._session_dirty()
        self._check_finished()

    def cancel_item(self, item_id: int) -> None:
        item = self.item_by_id(item_id)
        if item is None:
            return
        control = self._controls.get(item_id)
        if control is not None:
            control.cancel(keep_partial=False)
            item.status = Status.CANCELLING
            item.message = "Cancelling…"
        elif item.status in PENDING_STATUSES:
            item.status = Status.CANCELLED
            item.message = "Cancelled"
            item.reset_progress()
        self._changed(item)
        self._session_dirty()
        self._check_finished()

    def retry(self, item_id: int) -> bool:
        item = self.item_by_id(item_id)
        if item is None or not item.can_retry:
            return False
        self._requeue(item, None)
        self._ensure_running()
        return True

    def retry_failed(self) -> int:
        count = 0
        for item in self.items:
            if item.can_retry:
                self._requeue(item, None)
                count += 1
        if count:
            self._ensure_running()
        return count

    def shutdown(self, timeout: float = 5.0) -> None:
        """Stop all work, keeping partial downloads so they can resume next time."""
        self._shutting_down = True
        self._network_timer.stop()
        self._stats_timer.stop()
        for control in self._controls.values():
            control.cancel(keep_partial=True)
        self._resume_event.set()
        deadline = time.monotonic() + timeout
        for thread in list(self._threads.values()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(remaining)

    # ------------------------------------------------------------------ internals: rows

    def _reindex(self) -> None:
        self._index = {item.id: row for row, item in enumerate(self.items)}

    def _insert(self, position: int, new_items: list[DownloadItem]) -> None:
        if not new_items:
            return
        self.rows_about_to_insert.emit(position, position + len(new_items) - 1)
        self.items[position:position] = new_items
        self._reindex()
        self.rows_inserted.emit()
        self._stats_dirty()
        self._session_dirty()

    def _remove_row(self, row: int) -> None:
        self.rows_about_to_remove.emit(row, row)
        del self.items[row]
        self._reindex()
        self.rows_removed.emit()
        self._stats_dirty()

    def _changed(self, item: DownloadItem) -> None:
        row = self._index.get(item.id)
        if row is not None:
            self.item_changed.emit(row)
        self._stats_dirty()

    def _stats_dirty(self) -> None:
        if not self._stats_timer.isActive():
            self._stats_timer.start()

    def _session_dirty(self) -> None:
        self.session_changed.emit()

    # ------------------------------------------------------------------ internals: scheduling

    def _set_paused(self, paused: bool) -> None:
        if paused:
            self._resume_event.clear()
        else:
            self._resume_event.set()
        if paused != self._paused:
            self._paused = paused
            self.paused_changed.emit(paused)

    def _ensure_running(self) -> None:
        if not self._running:
            self._running = True
            self.running_changed.emit(True)
        self._schedule()

    def _requeue(self, item: DownloadItem, options: JobOptions | None) -> None:
        item.status = Status.QUEUED
        item.message = ""
        item.attempts = 0
        item.error_kind = None
        item.last_error = None
        item.offline_wait = False
        item.retry_token = 0
        item.reset_progress()
        if options is not None:
            item.options = options
        self._changed(item)

    def _schedule(self) -> None:
        if self._shutting_down:
            return
        if self._running and not self._paused:
            while len(self._threads) < self.concurrency:
                item = next((it for it in self.items if it.status is Status.QUEUED), None)
                if item is None:
                    break
                self._start_job(item)
        self._check_finished()

    def _check_finished(self) -> None:
        if self._threads:
            return
        if self._running and not self.has_pending():
            self._running = False
            self.running_changed.emit(False)
            self._cleanup_temp_dirs()
            self.queue_finished.emit(self.stats())
        elif not self._running:
            self._cleanup_temp_dirs()

    def _cleanup_temp_dirs(self) -> None:
        for dest in list(self._dest_dirs):
            remove_temp_dir_if_empty(dest)

    def _default_job_factory(self, item: DownloadItem, control: JobControl, listener: _Listener):
        if item.kind is LinkKind.PLAYLIST:
            return PlaylistJob(item.url, self.tools, control, listener)
        return AudioJob(
            url=item.url,
            video_id=item.video_id,
            options=item.options,
            tools=self.tools,
            control=control,
            listener=listener,
            names=self.names,
            history=self._history,
        )

    def _start_job(self, item: DownloadItem) -> None:
        control = JobControl(self._resume_event)
        listener = _Listener(self._bridge, item.id)
        item.attempts += 1
        try:
            job = self._job_factory(item, control, listener)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Could not create job for %s", item.url)
            self._fail_final(item, classify(exc))
            return
        item.status = Status.RESOLVING if item.kind is LinkKind.PLAYLIST else Status.FETCHING
        item.message = "" if item.attempts == 1 else f"Attempt {item.attempts} of {self.max_retries + 1}"
        item.reset_progress()
        if item.options is not None:
            self._dest_dirs.add(item.options.dest_dir)
        thread = threading.Thread(
            target=self._thread_main, args=(item.id, job), name=f"download-{item.id}", daemon=True
        )
        self._controls[item.id] = control
        self._threads[item.id] = thread
        self._changed(item)
        thread.start()

    def _thread_main(self, item_id: int, job) -> None:
        """Runs on the worker thread."""
        try:
            result = job.run()
        except BaseException as exc:
            error = classify(exc)
            if error.kind is ErrorKind.CANCELLED:
                self._bridge.cancelled.emit(item_id)
            else:
                if error.kind is ErrorKind.UNKNOWN:
                    log.warning("Download %s failed with an unexpected error", item_id, exc_info=exc)
                else:
                    log.info("Download %s failed: %s (%s)", item_id, error.kind.value, error.detail)
                self._bridge.failed.emit(item_id, error)
        else:
            self._bridge.finished.emit(item_id, result)

    def _job_done(self, item_id: int) -> JobControl | None:
        self._threads.pop(item_id, None)
        return self._controls.pop(item_id, None)

    # ------------------------------------------------------------------ slots (UI thread)

    @Slot(int, object, str)
    def _on_status(self, item_id: int, status: Status, message: str) -> None:
        item = self.item_by_id(item_id)
        if item is None or item_id not in self._threads or item.status is Status.CANCELLING:
            return
        item.status = status
        item.message = message
        if status in (Status.CONVERTING, Status.PAUSED, Status.FETCHING):
            item.speed = item.eta = None
        self._changed(item)

    @Slot(int, str, object)
    def _on_info(self, item_id: int, title: str, duration) -> None:
        item = self.item_by_id(item_id)
        if item is None:
            return
        item.title = title
        item.duration = duration
        self._changed(item)
        self._session_dirty()

    @Slot(int, float, object, object)
    def _on_progress(self, item_id: int, percent: float, speed, eta) -> None:
        item = self.item_by_id(item_id)
        if item is None or item_id not in self._threads or item.status is Status.CANCELLING:
            return
        item.progress = percent
        if item.status is not Status.PAUSED:
            item.speed = speed
            item.eta = eta
        self._changed(item)

    @Slot(int, object)
    def _on_finished(self, item_id: int, result) -> None:
        self._job_done(item_id)
        item = self.item_by_id(item_id)
        if item is None:
            self._schedule()
            return
        if isinstance(result, PlaylistResult):
            self._expand_playlist(item, result)
        elif isinstance(result, JobResult):
            item.status = result.status
            item.progress = 100.0
            item.speed = item.eta = None
            item.output_path = result.path
            item.title = result.title or item.title
            item.bitrate = result.bitrate
            item.duration = result.duration or item.duration
            item.message = result.message
            item.error_kind = None
            self._record(item, result=result)
            self._changed(item)
            self.item_finished.emit(item)
        self._session_dirty()
        self._schedule()

    @Slot(int)
    def _on_cancelled(self, item_id: int) -> None:
        self._job_done(item_id)
        if self._shutting_down:
            return
        item = self.item_by_id(item_id)
        if item is not None:
            self._mark_cancelled(item)
        self._session_dirty()
        self._schedule()

    def _mark_cancelled(self, item: DownloadItem) -> None:
        item.status = Status.CANCELLED
        item.message = "Cancelled"
        item.reset_progress()
        if item.options is not None:
            cleanup_temp_files(item.options.dest_dir, item.video_id)
        self._changed(item)

    @Slot(int, object)
    def _on_failed(self, item_id: int, error: ClassifiedError) -> None:
        control = self._job_done(item_id)
        if self._shutting_down:
            return
        item = self.item_by_id(item_id)
        if item is None:
            self._schedule()
            return
        if control is not None and control.cancelled:
            self._mark_cancelled(item)
            self._schedule()
            return

        item.speed = item.eta = None
        item.error_kind = error.kind
        item.last_error = error
        item.retryable = error.kind is not ErrorKind.INVALID_URL

        if error.suggest_update:
            self._request_action(
                "update_engine",
                "YouTube may have changed. Updating the download engine (yt-dlp) usually fixes failed downloads.",
            )
        if error.kind in (ErrorKind.FFMPEG_MISSING, ErrorKind.JS_RUNTIME_MISSING):
            self._request_action("install_components", error.message)

        if error.blocks_queue:
            self._fail_final(item, error)
            self._set_paused(True)
            self.notice.emit("error", f"Downloads paused: {error.message} Fix the problem, then press Resume.")
        elif error.kind is ErrorKind.NETWORK:
            item.status = Status.WAITING_NETWORK
            item.message = "Connection problem - waiting for the network…"
            self._changed(item)
            self._start_network_watch()
        elif error.retryable and item.attempts <= self.max_retries:
            delays = self._rate_delays if error.kind is ErrorKind.RATE_LIMITED else self._retry_delays
            delay = delays[min(item.attempts - 1, len(delays) - 1)]
            token = next(self._tokens)
            item.retry_token = token
            item.status = Status.RETRYING
            item.message = f"{error.message} Retrying in {format_delay(delay)}."
            self._changed(item)
            QTimer.singleShot(int(delay * 1000), self, lambda: self._retry_due(item_id, token))
        else:
            self._fail_final(item, error)
        self._session_dirty()
        self._schedule()

    def _retry_due(self, item_id: int, token: int) -> None:
        item = self.item_by_id(item_id)
        if item is None or item.status is not Status.RETRYING or item.retry_token != token:
            return
        item.status = Status.QUEUED
        self._changed(item)
        self._schedule()

    def _fail_final(self, item: DownloadItem, error: ClassifiedError) -> None:
        item.status = Status.FAILED
        item.message = error.message
        item.error_kind = error.kind
        item.last_error = error
        item.retryable = error.kind is not ErrorKind.INVALID_URL
        item.speed = item.eta = None
        if item.options is not None:
            cleanup_temp_files(item.options.dest_dir, item.video_id)
        self._record(item, error=error)
        self._changed(item)
        self.item_finished.emit(item)

    def _request_action(self, action: str, text: str) -> None:
        if action in self._requested_actions:
            return
        self._requested_actions.add(action)
        self.action_required.emit(action, text)

    def _expand_playlist(self, item: DownloadItem, result: PlaylistResult) -> None:
        row = self._index.get(item.id)
        if row is None:
            return
        existing = {it.key for it in self.items if it.key}
        children: list[DownloadItem] = []
        duplicates = 0
        for entry in result.entries:
            key = f"v:{entry.video_id}"
            if key in existing:
                duplicates += 1
                continue
            existing.add(key)
            children.append(
                DownloadItem(
                    id=next(self._ids),
                    url=entry.url,
                    kind=LinkKind.VIDEO,
                    key=key,
                    video_id=entry.video_id,
                    title=entry.title,
                    options=item.options,
                )
            )
        self._remove_row(row)
        self._insert(row, children)
        text = f"Playlist “{result.title}”: added {len(children)} videos"
        if duplicates:
            text += f" ({duplicates} already in the queue)"
        self.notice.emit("info", text + ".")

    def _record(self, item: DownloadItem, result: JobResult | None = None, error: ClassifiedError | None = None):
        if self._history is None or item.kind is not LinkKind.VIDEO:
            return
        status = {Status.DONE: "done", Status.SKIPPED: "skipped"}.get(item.status, "failed")
        try:
            self._history.add(
                url=item.url,
                status=status,
                video_id=item.video_id,
                title=item.title or None,
                file_path=item.output_path if result else None,
                error=error.message if error else None,
                bitrate=item.bitrate if result else None,
                file_size=result.size if result else None,
                duration=item.duration,
            )
        except Exception:  # pragma: no cover - history must never break downloads
            log.exception("Could not write history entry")

    # ------------------------------------------------------------------ network watching

    def _start_network_watch(self) -> None:
        if not self._network_timer.isActive():
            self._network_timer.start()
        self._poll_network()

    def _poll_network(self) -> None:
        if self._network_check_running:
            return
        self._network_check_running = True
        check = self._connectivity_check
        bridge = self._bridge

        def worker() -> None:
            try:
                online = bool(check())
            except Exception:
                online = False
            bridge.online.emit(online)

        threading.Thread(target=worker, name="network-check", daemon=True).start()

    @Slot(bool)
    def _on_online(self, online: bool) -> None:
        self._network_check_running = False
        if self._shutting_down:
            return
        waiting = [it for it in self.items if it.status is Status.WAITING_NETWORK]
        if not waiting:
            self._network_timer.stop()
            return
        if not online:
            if not self._offline:
                self._offline = True
                self.notice.emit(
                    "warning", "No internet connection. Downloads continue automatically when it is back."
                )
            for item in waiting:
                item.offline_wait = True
            return
        if self._offline:
            self._offline = False
            self.notice.emit("info", "Internet connection restored. Continuing downloads.")
        for item in waiting:
            if item.offline_wait:
                # The failure was caused by the outage: do not count it as an attempt.
                item.attempts = max(0, item.attempts - 1)
                item.offline_wait = False
            if item.attempts <= self.max_retries:
                item.status = Status.QUEUED
                item.message = ""
                self._changed(item)
            else:
                error = item.last_error if isinstance(item.last_error, ClassifiedError) else classify(
                    ConnectionError("network error")
                )
                self._fail_final(item, error)
        self._network_timer.stop()
        self._schedule()
