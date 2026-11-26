"""Parsing, validation and normalisation of YouTube links."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from urllib.parse import parse_qs, urlsplit

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,80}$")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
)
SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})

#: Path prefixes of the form ``/<prefix>/<video id>``.
_PATH_ID_PREFIXES = ("shorts", "live", "embed", "v", "e")


class LinkKind(str, Enum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    INVALID = "invalid"


@dataclass(frozen=True)
class ParsedLink:
    raw: str
    kind: LinkKind
    url: str | None = None
    video_id: str | None = None
    playlist_id: str | None = None
    reason: str = ""

    @property
    def key(self) -> str | None:
        """Identity used for duplicate detection."""
        if self.kind is LinkKind.VIDEO:
            return f"v:{self.video_id}"
        if self.kind is LinkKind.PLAYLIST:
            return f"p:{self.playlist_id}"
        return None

    @property
    def is_valid(self) -> bool:
        return self.kind is not LinkKind.INVALID


@dataclass
class ParseResult:
    links: list[ParsedLink] = field(default_factory=list)
    invalid: list[ParsedLink] = field(default_factory=list)
    duplicates: int = 0

    @property
    def total(self) -> int:
        """Number of link entries found in the text (valid, duplicate and invalid)."""
        return len(self.links) + len(self.invalid) + self.duplicates


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def playlist_url(playlist_id: str) -> str:
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def _invalid(raw: str, reason: str) -> ParsedLink:
    return ParsedLink(raw=raw, kind=LinkKind.INVALID, reason=reason)


def parse_link(text: str) -> ParsedLink:
    """Classify a single link and return its canonical form."""
    raw = text.strip()
    candidate = raw.strip("<>\"'()[]")
    if not candidate:
        return _invalid(raw, "Empty link")
    if not _SCHEME_RE.match(candidate):
        candidate = "https://" + candidate
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower()
    except ValueError:
        return _invalid(raw, "Not a valid link")
    if parts.scheme.lower() not in ("http", "https"):
        return _invalid(raw, "Not a valid link")

    query = parse_qs(parts.query)
    path_segments = [segment for segment in parts.path.split("/") if segment]

    video_id: str | None = None
    playlist_id = (query.get("list") or [None])[0]

    if host in SHORT_HOSTS:
        video_id = path_segments[0] if path_segments else None
    elif host in YOUTUBE_HOSTS:
        if path_segments[:1] == ["watch"]:
            video_id = (query.get("v") or [None])[0]
        elif len(path_segments) >= 2 and path_segments[0] in _PATH_ID_PREFIXES:
            if path_segments[1] == "videoseries":
                video_id = None
            else:
                video_id = path_segments[1]
        elif path_segments[:1] == ["playlist"]:
            video_id = None
        elif path_segments and (path_segments[0].startswith("@") or path_segments[0] in ("channel", "c", "user")):
            return _invalid(raw, "Channel links are not supported - add video or playlist links")
        elif not playlist_id:
            return _invalid(raw, "Not a YouTube video link")
    else:
        return _invalid(raw, "Not a YouTube link")

    if video_id is not None:
        if _VIDEO_ID_RE.match(video_id):
            return ParsedLink(raw=raw, kind=LinkKind.VIDEO, url=video_url(video_id), video_id=video_id)
        return _invalid(raw, "Invalid YouTube video ID")

    if playlist_id:
        if _PLAYLIST_ID_RE.match(playlist_id):
            return ParsedLink(
                raw=raw, kind=LinkKind.PLAYLIST, url=playlist_url(playlist_id), playlist_id=playlist_id
            )
        return _invalid(raw, "Invalid YouTube playlist ID")

    return _invalid(raw, "Not a YouTube video link")


def _looks_like_url(token: str) -> bool:
    lowered = token.lower().strip("<>\"'()[]")
    return "://" in lowered or lowered.startswith(
        ("www.", "youtube.", "youtu.be", "m.youtube.", "music.youtube.", "youtube-nocookie.")
    )


def iter_link_tokens(text: str):
    """Yield candidate link strings from free text.

    Each non-empty line is one entry. Lines starting with ``#`` are comments. When a line
    contains URL-like tokens (for example ``Song name https://youtu.be/...``) only those
    tokens are used, so several links on one line are supported too.
    """
    for line in text.splitlines():
        line = line.strip().lstrip("﻿")
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        urlish = [token for token in tokens if _looks_like_url(token)]
        if urlish:
            yield from urlish
        else:
            yield line


def parse_links(text: str) -> ParseResult:
    """Parse many links, removing duplicates while keeping the original order."""
    result = ParseResult()
    seen: set[str] = set()
    seen_invalid: set[str] = set()
    for token in iter_link_tokens(text):
        link = parse_link(token)
        if link.kind is LinkKind.INVALID:
            if link.raw in seen_invalid:
                result.duplicates += 1
                continue
            seen_invalid.add(link.raw)
            result.invalid.append(link)
            continue
        key = link.key
        if key in seen:
            result.duplicates += 1
            continue
        seen.add(key)
        result.links.append(link)
    return result
