"""QueueManager behaviour with scripted fake jobs (no network, no FFmpeg)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import pytest

from batch_audio_downloader.core.downloader import JobResult, PlaylistEntry, PlaylistResult
from batch_audio_downloader.core.errors import AppError, ErrorKind
from batch_audio_downloader.core.history import History
from batch_audio_downloader.core.models import JobOptions, Status
from batch_audio_downloader.core.queue import QueueManager
from batch_audio_downloader.core.urls import LinkKind, parse_link, parse_links


def vid(n: int) -> str:
    return f"vid{n:08d}"


def links(*numbers: int):
    return [parse_link(f"https://youtu.be/{vid(n)}") for n in numbers]


@dataclass
class Script:
    """Behaviour of fake jobs, keyed by video id."""

    steps: int = 5
    step_delay: float = 0.02
    failures: dict = field(default_factory=dict)  # video id -> list of exceptions (popped per attempt)
    active: int = 0
    max_active: int = 0
    started: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


class FakeJob:
    def __init__(self, item, control, listener, script: Script):
        self.item, self.control, self.listener, self.script = item, control, listener, script

    def run(self):
        s = self.script
        with s.lock:
            s.active += 1
            s.max_active = max(s.max_active, s.active)
            s.started.append(self.item.video_id)
        try:
            self.listener.info(f"Title of {self.item.video_id}", 60.0)
            self.listener.status(Status.DOWNLOADING)
            for step in range(s.steps):
                self.control.check()
                self.control.wait_while_paused(
                    lambda: self.listener.status(Status.PAUSED, "Paused"),
                    lambda: self.listener.status(Status.DOWNLOADING),
                )
                time.sleep(s.step_delay)
                self.listener.progress((step + 1) * 100 / s.steps, 1000.0, 1.0)
            pending = s.failures.get(self.item.video_id)
            if pending:
                raise pending.pop(0)
            return JobResult(Status.DONE, f"C:/fake/{self.item.video_id}.mp3", f"Title of {self.item.video_id}",
                             bitrate=256, size=1234, duration=60.0)
        finally:
            with s.lock:
                s.active -= 1


@pytest.fixture
def script():
    return Script()


@pytest.fixture
def manager(qtbot, script, tmp_path):
    def factory(item, control, listener):
        if item.kind is LinkKind.PLAYLIST:
            return FakePlaylistJob()
        return FakeJob(item, control, listener, script)

    m = QueueManager(
        history=History(tmp_path / "history.db"),
        job_factory=factory,
        connectivity_check=lambda: True,
        retry_delays=(0.01,),
        rate_limit_delays=(0.01,),
    )
    yield m
    m.shutdown(timeout=2)


class FakePlaylistJob:
    def run(self):
        return PlaylistResult("My playlist", [PlaylistEntry(f"https://www.youtube.com/watch?v={vid(n)}", vid(n),
                                                           f"Entry {n}") for n in (1, 2, 50, 51)])


OPTIONS = JobOptions(dest_dir="C:/fake")


def wait_finished(qtbot, manager, timeout=10_000):
    qtbot.waitUntil(lambda: not manager.is_busy and not manager.has_pending(), timeout=timeout)


def statuses(manager):
    return [item.status for item in manager.items]


def test_runs_all_items_with_concurrency_limit(qtbot, manager, script):
    manager.set_concurrency(3)
    result = manager.add_links(links(*range(10)), OPTIONS)
    assert result.added == 10
    with qtbot.waitSignal(manager.queue_finished, timeout=10_000) as finished:
        manager.start()
    assert statuses(manager) == [Status.DONE] * 10
    assert script.max_active == 3
    stats = finished.args[0]
    assert (stats.completed, stats.failed, stats.pending, stats.active) == (10, 0, 0, 0)
    assert stats.progress == pytest.approx(1.0)
    assert manager.items[0].title == f"Title of {vid(0)}"


def test_one_failure_does_not_stop_the_others(qtbot, manager, script):
    script.failures[vid(2)] = [AppError(ErrorKind.UNAVAILABLE, "Video unavailable")]
    manager.add_links(links(1, 2, 3), OPTIONS)
    manager.start()
    wait_finished(qtbot, manager)
    assert statuses(manager) == [Status.DONE, Status.FAILED, Status.DONE]
    failed = manager.items[1]
    assert failed.message == "Video unavailable"
    assert failed.attempts == 1  # not retried automatically
    assert failed.can_retry  # but the user may retry


def test_transient_errors_are_retried(qtbot, manager, script):
    manager.set_max_retries(3)
    script.failures[vid(1)] = [AppError(ErrorKind.FFMPEG_FAILED, "Conversion failed"),
                               AppError(ErrorKind.CORRUPT_OUTPUT, "Incomplete")]
    manager.add_links(links(1), OPTIONS)
    manager.start()
    wait_finished(qtbot, manager)
    item = manager.items[0]
    assert item.status is Status.DONE
    assert item.attempts == 3


def test_retries_are_limited(qtbot, manager, script):
    manager.set_max_retries(2)
    script.failures[vid(1)] = [AppError(ErrorKind.FFMPEG_FAILED, "Conversion failed") for _ in range(10)]
    manager.add_links(links(1), OPTIONS)
    manager.start()
    wait_finished(qtbot, manager)
    item = manager.items[0]
    assert item.status is Status.FAILED
    assert item.attempts == 3


def test_network_loss_waits_without_using_up_retries(qtbot, script, tmp_path):
    online = {"value": False}
    checks = []

    def connectivity():
        checks.append(online["value"])
        return online["value"]

    m = QueueManager(
        job_factory=lambda item, control, listener: FakeJob(item, control, listener, script),
        connectivity_check=connectivity,
        retry_delays=(0.01,),
    )
    m.set_max_retries(1)
    m._network_timer.setInterval(50)
    # 1st failure happens during the outage, 2nd one while online (that one uses the single retry).
    script.failures[vid(1)] = [ConnectionResetError("Connection reset by peer") for _ in range(2)]
    notices = []
    m.notice.connect(lambda level, text: notices.append((level, text)))
    m.add_links(links(1), OPTIONS)
    m.start()
    qtbot.waitUntil(lambda: m.items[0].status is Status.WAITING_NETWORK and len(checks) >= 2, timeout=5000)
    assert any("No internet connection" in text for _, text in notices)
    qtbot.wait(300)
    assert m.items[0].status is Status.WAITING_NETWORK  # keeps waiting while offline
    online["value"] = True
    wait_finished(qtbot, m, timeout=15_000)
    # Without the refund the outage failure would have used up the only retry and the item would fail.
    assert m.items[0].status is Status.DONE
    assert m.items[0].attempts == 2
    assert any("restored" in text for _, text in notices)
    m.shutdown(timeout=2)


def test_pause_and_resume(qtbot, manager, script):
    script.steps = 40
    script.step_delay = 0.03
    manager.set_concurrency(2)
    manager.add_links(links(1, 2, 3, 4), OPTIONS)
    manager.start()
    qtbot.waitUntil(lambda: manager.items[0].progress > 5, timeout=5000)
    manager.pause()
    assert manager.is_paused
    qtbot.waitUntil(lambda: sum(it.status is Status.PAUSED for it in manager.items) == 2, timeout=5000)
    snapshot = [it.progress for it in manager.items]
    started = len(script.started)
    qtbot.wait(400)
    assert [it.progress for it in manager.items] == snapshot  # nothing moves while paused
    assert len(script.started) == started  # and nothing new starts
    assert manager.items[3].status is Status.QUEUED
    manager.resume()
    wait_finished(qtbot, manager, timeout=20_000)
    assert statuses(manager) == [Status.DONE] * 4


def test_cancel_all_and_start_again(qtbot, manager, script):
    script.steps = 50
    script.step_delay = 0.03
    manager.set_concurrency(2)
    manager.add_links(links(1, 2, 3, 4, 5), OPTIONS)
    manager.start()
    qtbot.waitUntil(lambda: manager.active_count == 2 and manager.items[0].progress > 0, timeout=5000)
    manager.cancel_all()
    qtbot.waitUntil(lambda: manager.active_count == 0, timeout=5000)
    assert statuses(manager) == [Status.CANCELLED] * 5
    assert not manager.is_running
    # "Download All" again starts the cancelled items from scratch.
    script.steps = 3
    manager.start()
    wait_finished(qtbot, manager)
    assert statuses(manager) == [Status.DONE] * 5


def test_cancel_while_paused(qtbot, manager, script):
    script.steps = 50
    manager.add_links(links(1), OPTIONS)
    manager.start()
    qtbot.waitUntil(lambda: manager.items[0].progress > 0, timeout=5000)
    manager.pause()
    qtbot.waitUntil(lambda: manager.items[0].status is Status.PAUSED, timeout=5000)
    manager.cancel_all()
    qtbot.waitUntil(lambda: manager.active_count == 0, timeout=5000)
    assert manager.items[0].status is Status.CANCELLED
    assert not manager.is_paused


def test_duplicates_and_requeue_of_failed_items(qtbot, manager, script):
    first = manager.add_links(links(1, 2), OPTIONS)
    assert (first.added, first.duplicates) == (2, 0)
    again = manager.add_links(parse_links(f"https://www.youtube.com/watch?v={vid(1)}\nhttps://youtu.be/{vid(3)}").links,
                              OPTIONS)
    assert (again.added, again.duplicates) == (1, 1)
    script.failures[vid(2)] = [AppError(ErrorKind.UNAVAILABLE, "gone")]
    manager.start()
    wait_finished(qtbot, manager)
    assert manager.items[1].status is Status.FAILED
    retry = manager.add_links(links(2), OPTIONS)
    assert retry.requeued == 1
    manager.start()
    wait_finished(qtbot, manager)
    assert manager.items[1].status is Status.DONE


def test_invalid_links_become_failed_rows(qtbot, manager):
    parsed = parse_links("https://vimeo.com/1\nhttps://youtu.be/vid00000001\nnot a link")
    result = manager.add_links([*parsed.links, *parsed.invalid], OPTIONS)
    assert (result.added, result.invalid) == (1, 2)
    invalid = [it for it in manager.items if it.kind is LinkKind.INVALID]
    assert all(it.status is Status.FAILED and not it.can_retry for it in invalid)
    assert {it.url for it in manager.failed_items()} == {"https://vimeo.com/1", "not a link"}


def test_blocking_error_pauses_queue(qtbot, manager, script):
    manager.set_concurrency(1)
    script.failures[vid(1)] = [AppError(ErrorKind.DISK_FULL, "Not enough free disk space on C:")]
    notices = []
    manager.notice.connect(lambda level, text: notices.append((level, text)))
    manager.add_links(links(1, 2, 3), OPTIONS)
    manager.start()
    qtbot.waitUntil(lambda: manager.items[0].status is Status.FAILED and manager.active_count == 0, timeout=5000)
    qtbot.wait(200)
    assert manager.is_paused
    assert statuses(manager)[1:] == [Status.QUEUED, Status.QUEUED]
    assert notices and notices[-1][0] == "error"
    manager.resume()
    wait_finished(qtbot, manager)
    assert statuses(manager) == [Status.FAILED, Status.DONE, Status.DONE]


def test_missing_ffmpeg_requests_installation(qtbot, manager, script):
    script.failures[vid(1)] = [AppError(ErrorKind.FFMPEG_MISSING, "FFmpeg is not installed.")]
    with qtbot.waitSignal(manager.action_required, timeout=5000) as signal:
        manager.add_links(links(1), OPTIONS)
        manager.start()
    assert signal.args[0] == "install_components"


def test_manual_retry(qtbot, manager, script):
    script.failures[vid(1)] = [AppError(ErrorKind.UNAVAILABLE, "gone")]
    manager.add_links(links(1), OPTIONS)
    manager.start()
    wait_finished(qtbot, manager)
    assert manager.items[0].status is Status.FAILED
    assert manager.retry(manager.items[0].id)
    wait_finished(qtbot, manager)
    assert manager.items[0].status is Status.DONE


def test_retry_failed_and_clear_finished(qtbot, manager, script):
    script.failures[vid(1)] = [AppError(ErrorKind.UNAVAILABLE, "gone")]
    script.failures[vid(2)] = [AppError(ErrorKind.PRIVATE, "private")]
    manager.add_links(links(1, 2, 3), OPTIONS)
    manager.start()
    wait_finished(qtbot, manager)
    assert manager.retry_failed() == 2
    wait_finished(qtbot, manager)
    assert manager.clear_finished() == 3
    assert manager.items == []


def test_playlist_expansion_skips_duplicates(qtbot, manager):
    manager.add_links(links(1), OPTIONS)
    playlist = parse_link("https://www.youtube.com/playlist?list=PLtest1234")
    manager.add_links([playlist], OPTIONS)
    notices = []
    manager.notice.connect(lambda level, text: notices.append(text))
    manager.start()
    wait_finished(qtbot, manager)
    ids = [item.video_id for item in manager.items]
    assert ids == [vid(1), vid(2), vid(50), vid(51)]
    assert statuses(manager) == [Status.DONE] * 4
    assert any("added 3 videos (1 already in the queue)" in text for text in notices)


def test_history_and_session(qtbot, manager, script, tmp_path):
    manager.add_links(links(1, 2), OPTIONS)
    entries = manager.session_entries()
    assert [e["url"] for e in entries] == [f"https://www.youtube.com/watch?v={vid(n)}" for n in (1, 2)]
    manager.start()
    wait_finished(qtbot, manager)
    assert manager.session_entries() == []
    history = manager._history.entries()
    assert {e.video_id for e in history} == {vid(1), vid(2)}
    assert all(e.status == "done" for e in history)

    restored = QueueManager(job_factory=lambda *a: None)
    count = restored.restore_session([*entries, {"url": "garbage"}], OPTIONS)
    assert count == 2
    assert all(item.status is Status.QUEUED for item in restored.items)


def test_concurrency_change_while_running(qtbot, manager, script):
    script.steps = 10
    manager.set_concurrency(1)
    manager.add_links(links(*range(6)), OPTIONS)
    manager.start()
    qtbot.waitUntil(lambda: manager.active_count == 1, timeout=5000)
    manager.set_concurrency(4)
    qtbot.waitUntil(lambda: manager.active_count >= 3, timeout=5000)
    wait_finished(qtbot, manager)
    assert script.max_active == 4
