"""Settings, history and session persistence."""

import json

from batch_audio_downloader.core.history import History
from batch_audio_downloader.core.session import clear_session, load_session, save_session
from batch_audio_downloader.core.settings import Settings


def test_settings_defaults_when_missing(tmp_path):
    settings = Settings.load(tmp_path / "settings.json")
    assert settings.concurrency == 3
    assert settings.quality == "auto"


def test_settings_roundtrip(tmp_path):
    path = tmp_path / "settings.json"
    settings = Settings(destination="D:/Music", quality="320", concurrency=5, max_retries=1)
    settings.save(path)
    loaded = Settings.load(path)
    assert loaded.destination == "D:/Music"
    assert loaded.quality == "320"
    assert loaded.concurrency == 5
    assert loaded.max_retries == 1


def test_settings_invalid_values_are_corrected(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"quality": "999", "concurrency": 99, "max_retries": -4, "skip_existing": "yes", "x": 1}),
        encoding="utf-8",
    )
    loaded = Settings.load(path)
    assert loaded.quality == "auto"
    assert loaded.concurrency == 8
    assert loaded.max_retries == 0
    assert loaded.skip_existing is True


def test_settings_corrupt_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert Settings.load(path).concurrency == 3


def test_history_find_completed_only_for_existing_files_in_folder(tmp_path):
    history = History(tmp_path / "history.db")
    music = tmp_path / "music"
    other = tmp_path / "other"
    music.mkdir()
    other.mkdir()
    song = music / "song.mp3"
    song.write_bytes(b"x")
    history.add(url="u1", status="done", video_id="vid", file_path=str(song), title="Song")
    history.add(url="u2", status="failed", video_id="vid2", error="nope")
    assert history.find_completed("vid", music).file_path == str(song)
    assert history.find_completed("vid", other) is None
    assert history.find_completed("vid2", music) is None
    song.unlink()
    assert history.find_completed("vid", music) is None


def test_history_list_search_delete_clear(tmp_path):
    history = History(tmp_path / "history.db")
    for i in range(5):
        history.add(url=f"https://youtu.be/{i}", status="done", title=f"Track {i}")
    entries = history.entries()
    assert len(entries) == 5
    assert entries[0].title == "Track 4"  # newest first
    assert [e.title for e in history.entries(search="Track 2")] == ["Track 2"]
    history.delete([entries[0].id])
    assert history.count() == 4
    history.clear()
    assert history.count() == 0


def test_session_roundtrip(tmp_path):
    path = tmp_path / "session.json"
    save_session(path, [{"url": "https://youtu.be/aaaaaaaaaaa", "title": "A"}])
    assert load_session(path) == [{"url": "https://youtu.be/aaaaaaaaaaa", "title": "A"}]
    save_session(path, [])
    assert not path.exists()
    path.write_text("garbage", encoding="utf-8")
    assert load_session(path) == []
    clear_session(path)
    assert load_session(path) == []
