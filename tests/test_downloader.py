"""Offline tests of the download job (no network access)."""

from pathlib import Path

import pytest

from batch_audio_downloader.core.downloader import (
    AudioJob,
    JobControl,
    NameRegistry,
    NullListener,
    Toolset,
    check_disk_space,
    check_writable,
    cleanup_temp_files,
    ensure_temp_dir,
    estimate_required_space,
    remove_temp_dir_if_empty,
    temp_dir_for,
)
from batch_audio_downloader.core.errors import AppError, ErrorKind, UserCancelled
from batch_audio_downloader.core.history import History
from batch_audio_downloader.core.models import JobOptions, Status

TOOLS = Toolset(ffmpeg="ffmpeg.exe", ffprobe="ffprobe.exe", js_runtime_name="deno")


def make_job(tmp_path, tools=TOOLS, history=None, control=None, **options):
    return AudioJob(
        url="https://www.youtube.com/watch?v=abcdefghijk",
        video_id="abcdefghijk",
        options=JobOptions(dest_dir=str(tmp_path / "music"), **options),
        tools=tools,
        control=control or JobControl(),
        listener=NullListener(),
        names=NameRegistry(),
        history=history,
    )


def test_missing_tools_are_reported_before_any_network_access(tmp_path):
    with pytest.raises(AppError) as info:
        make_job(tmp_path, tools=Toolset(ffmpeg=None, ffprobe=None, js_runtime_name="deno")).run()
    assert info.value.kind is ErrorKind.FFMPEG_MISSING
    with pytest.raises(AppError) as info:
        make_job(tmp_path, tools=Toolset(ffmpeg="f", ffprobe="p", js_runtime_name=None)).run()
    assert info.value.kind is ErrorKind.JS_RUNTIME_MISSING


def test_already_downloaded_video_is_skipped(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    song = music / "Song.mp3"
    song.write_bytes(b"x" * 2048)
    history = History(tmp_path / "history.db")
    history.add(url="u", status="done", video_id="abcdefghijk", title="Song", file_path=str(song))
    result = make_job(tmp_path, history=history).run()
    assert result.status is Status.SKIPPED
    assert result.path == str(song)
    assert "Already downloaded" in result.message


def test_skip_can_be_disabled(tmp_path, monkeypatch):
    music = tmp_path / "music"
    music.mkdir()
    song = music / "Song.mp3"
    song.write_bytes(b"x")
    history = History(tmp_path / "history.db")
    history.add(url="u", status="done", video_id="abcdefghijk", title="Song", file_path=str(song))
    control = JobControl()
    control.cancel()  # stop right after the skip check
    job = make_job(tmp_path, history=history, control=control, skip_existing=False)
    with pytest.raises(UserCancelled):
        job.run()


def test_cancelled_job_stops_immediately(tmp_path):
    control = JobControl()
    control.cancel()
    with pytest.raises(UserCancelled):
        make_job(tmp_path, control=control).run()


def test_check_writable(tmp_path):
    check_writable(tmp_path / "new" / "folder")
    assert (tmp_path / "new" / "folder").is_dir()
    blocker = tmp_path / "file.txt"
    blocker.write_text("x")
    with pytest.raises(AppError) as info:
        check_writable(blocker / "sub")
    assert info.value.kind is ErrorKind.PERMISSION
    with pytest.raises(AppError):
        check_writable("")


def test_disk_space_check(tmp_path):
    check_disk_space(tmp_path, 1024)
    with pytest.raises(AppError) as info:
        check_disk_space(tmp_path, 10**18)
    assert info.value.kind is ErrorKind.DISK_FULL
    assert "free" in info.value.message


def test_space_estimate_grows_with_duration():
    short = estimate_required_space(60, 160, 256)
    long = estimate_required_space(3600, 160, 256)
    assert long > short > 0
    assert estimate_required_space(None, None, 256) > 0


def test_temp_file_cleanup_keeps_partial_downloads_when_asked(tmp_path):
    temp = ensure_temp_dir(tmp_path)
    for name in ("abcdefghijk.webm.part", "abcdefghijk.webm.ytdl", "abcdefghijk.mp3", "abcdefghijk.jpg",
                 "otherid0000.webm.part"):
        (temp / name).write_bytes(b"x")
    cleanup_temp_files(tmp_path, "abcdefghijk", keep_partial=True)
    assert sorted(p.name for p in temp.iterdir()) == [
        "abcdefghijk.webm.part", "abcdefghijk.webm.ytdl", "otherid0000.webm.part"]
    cleanup_temp_files(tmp_path, "abcdefghijk")
    assert sorted(p.name for p in temp.iterdir()) == ["otherid0000.webm.part"]
    remove_temp_dir_if_empty(tmp_path)
    assert temp.exists()
    cleanup_temp_files(tmp_path, "otherid0000")
    remove_temp_dir_if_empty(tmp_path)
    assert not temp_dir_for(tmp_path).exists()


def test_job_control_pause_and_cancel():
    import threading

    resume = threading.Event()
    control = JobControl(resume)
    events = []
    done = threading.Event()

    def worker():
        try:
            control.wait_while_paused(lambda: events.append("paused"), lambda: events.append("resumed"))
        except UserCancelled:
            events.append("cancelled")
        done.set()

    thread = threading.Thread(target=worker)
    thread.start()
    assert not done.wait(0.3)
    control.cancel()
    assert done.wait(2)
    assert events == ["paused", "cancelled"]


def test_path_of_resource_files_exist():
    from batch_audio_downloader import paths

    for name in ("icon.svg", "chevron-down.svg", "check.svg"):
        assert paths.resource_path(name).is_file(), name
    assert Path(paths.notices_file()).name == "THIRD_PARTY_NOTICES.md"
