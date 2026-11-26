import pytest

from batch_audio_downloader.core.errors import AppError, ErrorKind
from batch_audio_downloader.core.media import (
    auto_bitrate,
    clean_title,
    file_stem_for,
    guess_tags,
    probe_file,
    tags_reference_video,
    target_bitrate,
    verify_mp3,
)


@pytest.mark.parametrize(
    "abr, expected",
    [(None, 256), (0, 256), (48, 128), (64, 128), (96, 192), (128, 256), (160, 256), (192, 320), (256, 320)],
)
def test_auto_bitrate(abr, expected):
    assert auto_bitrate(abr) == expected


def test_target_bitrate_fixed_and_invalid():
    assert target_bitrate("320", 50) == 320
    assert target_bitrate("128", 160) == 128
    assert target_bitrate("auto", 130) == 256
    assert target_bitrate("999", 130) == 256


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Artist - Song (Official Video)", "Artist - Song"),
        ("Artist - Song [Official Music Video] (Lyrics)", "Artist - Song"),
        ("Artist - Song (Live at Wembley)", "Artist - Song (Live at Wembley)"),
        ("Song (Remastered 2011) [HD]", "Song (Remastered 2011)"),
    ],
)
def test_clean_title(title, expected):
    assert clean_title(title) == expected


def test_guess_tags_prefers_youtube_music_metadata():
    tags = guess_tags({"title": "whatever", "track": "Song", "artist": "Band", "album": "Album"})
    assert (tags.artist, tags.title, tags.album) == ("Band", "Song", "Album")


def test_guess_tags_splits_music_titles():
    info = {"title": "Daft Punk - Harder Better Faster (Official Video)", "categories": ["Music"], "uploader": "x"}
    tags = guess_tags(info)
    assert (tags.artist, tags.title) == ("Daft Punk", "Harder Better Faster")


def test_guess_tags_does_not_split_non_music_titles():
    info = {
        "title": "Caminandes 1: Llama Drama - Blender Animated Short",
        "categories": ["Film & Animation"],
        "uploader": "Pablo Vazquez",
    }
    tags = guess_tags(info)
    assert tags.artist == "Pablo Vazquez"
    assert tags.title == "Caminandes 1: Llama Drama - Blender Animated Short"


def test_guess_tags_cleans_topic_channels():
    tags = guess_tags({"title": "Song", "uploader": "Some Band - Topic"})
    assert tags.artist == "Some Band"


def test_file_stem_templates():
    info = {"title": "Band - Song (Official Video)", "categories": ["Music"]}
    tags = guess_tags(info)
    assert file_stem_for(info, tags, "title") == "Band - Song (Official Video)"
    assert file_stem_for(info, tags, "artist_title") == "Band - Song"


def test_tags_reference_video():
    assert tags_reference_video({"purl": "https://www.youtube.com/watch?v=abcdefghijk"}, "abcdefghijk")
    assert tags_reference_video({"comment": "https://www.youtube.com/watch?v=abcdefghijk"}, "abcdefghijk")
    assert not tags_reference_video({"comment": "other"}, "abcdefghijk")
    assert not tags_reference_video({}, "")


def test_verify_mp3_accepts_good_file(make_mp3, ffmpeg_tools):
    ffmpeg, ffprobe = ffmpeg_tools
    path = make_mp3(seconds=3, comment="https://www.youtube.com/watch?v=abcdefghijk")
    result = verify_mp3(path, ffprobe, expected_duration=3.0, ffmpeg=ffmpeg)
    assert result.codec == "mp3"
    assert result.duration == pytest.approx(3.0, abs=0.2)
    assert tags_reference_video(probe_file(path, ffprobe).tags, "abcdefghijk")


def test_verify_mp3_rejects_truncated_file(make_mp3, ffmpeg_tools):
    ffmpeg, ffprobe = ffmpeg_tools
    path = make_mp3(seconds=60)
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 4])  # simulate an interrupted conversion
    with pytest.raises(AppError) as info:
        verify_mp3(path, ffprobe, expected_duration=60.0, ffmpeg=ffmpeg)
    assert info.value.kind is ErrorKind.CORRUPT_OUTPUT


def test_verify_mp3_rejects_garbage(tmp_path, ffmpeg_tools):
    ffmpeg, ffprobe = ffmpeg_tools
    path = tmp_path / "broken.mp3"
    path.write_bytes(b"\x00" * 4096)
    with pytest.raises(AppError) as info:
        verify_mp3(path, ffprobe, ffmpeg=ffmpeg)
    assert info.value.kind is ErrorKind.CORRUPT_OUTPUT


def test_verify_mp3_rejects_missing(tmp_path, ffmpeg_tools):
    with pytest.raises(AppError):
        verify_mp3(tmp_path / "nope.mp3", ffmpeg_tools[1])
