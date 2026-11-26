"""Real downloads of Creative Commons (CC BY) videos. Run with ``pytest --run-network``."""

from __future__ import annotations

import pytest

from batch_audio_downloader.core.downloader import AudioJob, JobControl, NameRegistry, NullListener, Toolset
from batch_audio_downloader.core.history import History
from batch_audio_downloader.core.media import probe_file, verify_mp3
from batch_audio_downloader.core.models import JobOptions, Status
from batch_audio_downloader.core.queue import QueueManager
from batch_audio_downloader.core.urls import parse_links

pytestmark = pytest.mark.network

CAMINANDES_1 = "https://www.youtube.com/watch?v=JOhiWY7XmoY"  # CC BY, 90 s
CAMINANDES_3 = "https://youtu.be/SkVqJ1SGeL0"  # CC BY, 150 s


@pytest.fixture
def tools(ffmpeg_tools, deno_path, tmp_path):
    ffmpeg, ffprobe = ffmpeg_tools
    return Toolset(ffmpeg=ffmpeg, ffprobe=ffprobe, js_runtime_name="deno", js_runtime_path=deno_path,
                   cache_dir=str(tmp_path / "cache"))


def test_real_download_produces_tagged_playable_mp3(tools, tmp_path):
    job = AudioJob(CAMINANDES_1, "JOhiWY7XmoY", JobOptions(dest_dir=str(tmp_path), quality="192"), tools,
                   JobControl(), NullListener(), NameRegistry())
    result = job.run()
    assert result.status is Status.DONE
    probe = verify_mp3(result.path, tools.ffprobe, 90, tools.ffmpeg)
    assert probe.codec == "mp3"
    assert abs(probe.duration - 90) < 3
    assert 180 <= result.bitrate <= 200
    assert probe.has_cover
    tags = probe_file(result.path, tools.ffprobe).tags
    assert "JOhiWY7XmoY" in tags.get("purl", "")
    assert tags.get("artist") == "Pablo Vazquez"
    assert not any(p.name.startswith(".batch") and any(p.iterdir()) for p in tmp_path.iterdir() if p.is_dir())


def test_queue_downloads_and_detects_duplicates(qtbot, tools, tmp_path):
    history = History(tmp_path / "history.db")
    manager = QueueManager(history=history)
    manager.set_tools(tools)
    options = JobOptions(dest_dir=str(tmp_path / "music"))
    text = f"{CAMINANDES_1}\n{CAMINANDES_3}\nhttps://youtu.be/JOhiWY7XmoY"
    result = manager.add_links(parse_links(text).links, options)
    assert result.added == 2
    with qtbot.waitSignal(manager.queue_finished, timeout=240_000):
        manager.start()
    assert [item.status for item in manager.items] == [Status.DONE, Status.DONE]
    files = sorted(p.name for p in (tmp_path / "music").glob("*.mp3"))
    assert len(files) == 2

    # A second session: the same links are recognised as already downloaded.
    second = QueueManager(history=history)
    second.set_tools(tools)
    second.add_links(parse_links(text).links, options)
    with qtbot.waitSignal(second.queue_finished, timeout=120_000):
        second.start()
    assert [item.status for item in second.items] == [Status.SKIPPED, Status.SKIPPED]
    assert sorted(p.name for p in (tmp_path / "music").glob("*.mp3")) == files

    # Without history the file tags still identify the existing download.
    third = QueueManager(history=None)
    third.set_tools(tools)
    third.add_links(parse_links(CAMINANDES_1).links, options)
    with qtbot.waitSignal(third.queue_finished, timeout=120_000):
        third.start()
    assert third.items[0].status is Status.SKIPPED
    assert "Already in folder" in third.items[0].message
    manager.shutdown(timeout=2)
    second.shutdown(timeout=2)
    third.shutdown(timeout=2)


def test_unavailable_video_fails_cleanly(qtbot, tools, tmp_path):
    manager = QueueManager()
    manager.set_tools(tools)
    manager.set_max_retries(0)
    manager.add_links(parse_links("https://www.youtube.com/watch?v=xxxxxxxxxxx").links,
                      JobOptions(dest_dir=str(tmp_path)))
    with qtbot.waitSignal(manager.queue_finished, timeout=120_000):
        manager.start()
    item = manager.items[0]
    assert item.status is Status.FAILED
    assert item.message
    manager.shutdown(timeout=2)


def test_keep_original_audio_without_conversion(tools, tmp_path):
    options = JobOptions(dest_dir=str(tmp_path), convert_mp3=False)
    job = AudioJob(CAMINANDES_1, "JOhiWY7XmoY", options, tools, JobControl(), NullListener(), NameRegistry())
    result = job.run()
    assert result.status is Status.DONE
    assert result.path.endswith(".m4a")
    probe = probe_file(result.path, tools.ffprobe)
    assert probe.codec == "aac"
    assert abs(probe.duration - 90) < 3
    assert probe.has_cover
    assert "JOhiWY7XmoY" in probe.tags.get("comment", "")


def test_relative_destination_leaves_no_nested_temp_folders(tools, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    job = AudioJob(CAMINANDES_1, "JOhiWY7XmoY", JobOptions(dest_dir="music"), tools, JobControl(), NullListener(),
                   NameRegistry())
    result = job.run()
    assert result.status is Status.DONE
    temp = tmp_path / "music" / ".batch-audio-downloader-temp"
    assert not temp.exists() or not any(temp.iterdir())
