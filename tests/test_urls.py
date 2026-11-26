import pytest

from batch_audio_downloader.core.urls import LinkKind, parse_link, parse_links

VID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "text",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"http://youtube.com/watch?v={VID}&t=42s",
        f"https://m.youtube.com/watch?v={VID}",
        f"https://music.youtube.com/watch?v={VID}&feature=share",
        f"https://youtu.be/{VID}",
        f"https://youtu.be/{VID}?si=abcdef123",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/live/{VID}?feature=share",
        f"https://www.youtube.com/embed/{VID}",
        f"https://www.youtube-nocookie.com/embed/{VID}",
        f"www.youtube.com/watch?v={VID}",
        f"youtu.be/{VID}",
        f"  <https://www.youtube.com/watch?v={VID}>  ",
        f"https://www.youtube.com/watch?v={VID}&list=PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG&index=3",
    ],
)
def test_video_links_are_normalised(text):
    link = parse_link(text)
    assert link.kind is LinkKind.VIDEO
    assert link.video_id == VID
    assert link.url == f"https://www.youtube.com/watch?v={VID}"
    assert link.key == f"v:{VID}"


@pytest.mark.parametrize(
    "text",
    [
        "https://www.youtube.com/playlist?list=PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG",
        "https://music.youtube.com/playlist?list=OLAK5uy_kXyz1234567890",
        "https://www.youtube.com/watch?list=PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG",
    ],
)
def test_playlist_links(text):
    link = parse_link(text)
    assert link.kind is LinkKind.PLAYLIST
    assert link.url.startswith("https://www.youtube.com/playlist?list=")


@pytest.mark.parametrize(
    "text, reason_part",
    [
        ("https://vimeo.com/123456", "Not a YouTube link"),
        ("hello world", "Not a YouTube link"),
        ("https://www.youtube.com/watch?v=short", "Invalid YouTube video ID"),
        ("https://www.youtube.com/@SomeChannel", "Channel links"),
        ("https://www.youtube.com/channel/UC1234567890", "Channel links"),
        ("https://www.youtube.com/", "Not a YouTube video link"),
        ("ftp://youtube.com/watch?v=dQw4w9WgXcQ", "Not a valid link"),
        ("https://youtu.be/", "Not a YouTube video link"),
    ],
)
def test_invalid_links(text, reason_part):
    link = parse_link(text)
    assert link.kind is LinkKind.INVALID
    assert reason_part in link.reason


def test_parse_links_deduplicates_across_formats_and_keeps_order():
    text = "\n".join(
        [
            "# my favourite songs",
            f"https://www.youtube.com/watch?v={VID}",
            "",
            "https://youtu.be/aaaaaaaaaaa",
            f"https://youtu.be/{VID}?si=xyz",  # duplicate of the first link
            "not a link",
            "not a link",  # duplicate invalid line
            "﻿https://www.youtube.com/shorts/bbbbbbbbbbb",
        ]
    )
    result = parse_links(text)
    assert [link.video_id for link in result.links] == [VID, "aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert result.duplicates == 2
    assert [link.raw for link in result.invalid] == ["not a link"]
    assert result.total == 6


def test_several_links_on_one_line_and_titles_before_links():
    text = (
        "https://youtu.be/aaaaaaaaaaa https://youtu.be/bbbbbbbbbbb\n"
        "Some song title - https://www.youtube.com/watch?v=ccccccccccc\n"
    )
    result = parse_links(text)
    assert [link.video_id for link in result.links] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    assert not result.invalid


def test_hundred_links():
    ids = [f"{i:011d}" for i in range(100)]
    text = "\n".join(f"https://www.youtube.com/watch?v={vid}" for vid in ids)
    result = parse_links(text + "\n" + text)
    assert len(result.links) == 100
    assert result.duplicates == 100
