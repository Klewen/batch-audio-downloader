from pathlib import Path

import pytest

from batch_audio_downloader.core.downloader import NameRegistry
from batch_audio_downloader.core.errors import AppError, ErrorKind
from batch_audio_downloader.core.filenames import (
    MAX_PATH,
    candidate_names,
    fit_stem,
    sanitize_filename,
    utf16_len,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ('AC/DC - Back In Black "Live" <2024>', "AC-DC - Back In Black 'Live' (2024)"),
        ("Title: Subtitle", "Title - Subtitle"),
        ("What? Why*", "What Why"),
        ("a|b\\c", "a-b-c"),
        ("ends with dots...", "ends with dots"),
        ("  spaced   out  ", "spaced out"),
        ("tab\tand\nnewline", "tab and newline"),
        ("ctrl\x00\x1fchars", "ctrlchars"),
        ("", "audio"),
        ("...", "audio"),
        ("CON", "_CON"),
        ("com1", "_com1"),
        ("LPT9.mp3", "_LPT9.mp3"),
        ("Café – Ünïcödé 🎵", "Café – Ünïcödé 🎵"),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_long_names_are_truncated_in_utf16_units():
    name = "🎵" * 200  # each emoji is two UTF-16 code units
    result = sanitize_filename(name, max_length=101)
    assert utf16_len(result) <= 101
    assert result == "🎵" * 50


def test_fit_stem_respects_max_path(tmp_path):
    deep = tmp_path / ("d" * 90)
    stem = fit_stem("x" * 300, deep, ".mp3")
    assert utf16_len(str(deep / f"{stem} (99).mp3")) <= MAX_PATH


def test_fit_stem_rejects_too_long_folder():
    folder = Path("C:/") / ("a" * 250)
    with pytest.raises(AppError) as info:
        fit_stem("song", folder, ".mp3")
    assert info.value.kind is ErrorKind.PATH_TOO_LONG


def test_candidate_names():
    names = list(candidate_names("Song", ".mp3", limit=3))
    assert names == ["Song.mp3", "Song (2).mp3", "Song (3).mp3"]


def test_name_registry_handles_same_titles_and_existing_files(tmp_path):
    (tmp_path / "Song.mp3").write_bytes(b"existing")
    registry = NameRegistry()
    first, existing = registry.reserve(tmp_path, "Song", ".mp3")
    second, _ = registry.reserve(tmp_path, "Song", ".mp3")
    third, _ = registry.reserve(tmp_path, "song", ".mp3")  # case-insensitive on Windows
    assert existing is None
    assert first.name == "Song (2).mp3"
    assert second.name == "Song (3).mp3"
    assert third.name.lower() == "song (4).mp3"
    registry.release(second)
    again, _ = registry.reserve(tmp_path, "Song", ".mp3")
    assert again.name == "Song (3).mp3"


def test_name_registry_recognises_the_same_video(tmp_path):
    (tmp_path / "Song.mp3").write_bytes(b"existing")
    registry = NameRegistry()
    path, existing = registry.reserve(tmp_path, "Song", ".mp3", is_same_video=lambda p: p.name == "Song.mp3")
    assert existing == tmp_path / "Song.mp3"
    assert path == existing


def test_commit_never_overwrites(tmp_path):
    registry = NameRegistry()
    reserved, _ = registry.reserve(tmp_path, "Song", ".mp3")
    (tmp_path / "Song.mp3").write_bytes(b"someone else")  # appears while downloading
    source = tmp_path / "temp.mp3"
    source.write_bytes(b"ours")
    final = registry.commit(source, reserved)
    assert final.name == "Song (2).mp3"
    assert (tmp_path / "Song.mp3").read_bytes() == b"someone else"
    assert final.read_bytes() == b"ours"
