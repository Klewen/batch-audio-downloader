"""Audio helpers: bitrate choice, tag guessing and verification of produced MP3 files."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

from .errors import AppError, ErrorKind
from .proc import run_hidden

STANDARD_BITRATES = (128, 192, 256, 320)


def auto_bitrate(source_abr: float | None) -> int:
    """MP3 bitrate that preserves the quality of the source stream.

    YouTube serves Opus or AAC audio, which needs roughly 1.5-2x the bitrate when re-encoded to
    MP3 for comparable quality. Going higher only makes files bigger without adding detail.
    """
    if not source_abr or source_abr <= 0:
        return 256
    if source_abr <= 64:
        return 128
    if source_abr <= 112:
        return 192
    if source_abr <= 170:
        return 256
    return 320


def target_bitrate(quality: str, source_abr: float | None) -> int:
    if quality == "auto":
        return auto_bitrate(source_abr)
    try:
        value = int(quality)
    except (TypeError, ValueError):
        return auto_bitrate(source_abr)
    return value if value in STANDARD_BITRATES else auto_bitrate(source_abr)


# --- tag guessing -------------------------------------------------------------------------

_NOISE_WORDS = frozenset(
    [
        "official", "music", "video", "audio", "lyric", "lyrics", "hd", "hq", "4k", "1080p", "720p",
        "visualizer", "visualiser", "mv", "m/v", "clip", "videoclip", "full", "version", "explicit",
    ]
)
_BRACKET_RE = re.compile(r"\s*[\(\[\{]([^\)\]\}]*)[\)\]\}]")
_SEPARATOR_RE = re.compile(r"^(?P<artist>.+?)\s+[-–—]\s+(?P<title>.+)$")
_TOPIC_RE = re.compile(r"\s*-\s*Topic$", re.IGNORECASE)
_VEVO_RE = re.compile(r"VEVO$")


def clean_title(title: str) -> str:
    """Remove "(Official Video)", "[Lyrics]" and similar noise from a video title."""

    def replace(match: re.Match[str]) -> str:
        words = re.findall(r"[\w/]+", match.group(1).lower())
        return "" if words and all(word in _NOISE_WORDS for word in words) else match.group(0)

    cleaned = _BRACKET_RE.sub(replace, title or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -–—|")
    return cleaned or (title or "").strip()


def _first(value) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    value = str(value).strip()
    return value or None


@dataclass(frozen=True)
class TrackTags:
    artist: str | None
    title: str
    album: str | None = None


def guess_tags(info: dict) -> TrackTags:
    """Best-effort artist / title / album for the MP3 tags."""
    track = _first(info.get("track"))
    artist = _first(info.get("artist")) or _first(info.get("artists")) or _first(info.get("creator"))
    album = _first(info.get("album"))
    title = info.get("title") or ""
    if track and artist:
        return TrackTags(artist=artist, title=track, album=album)

    cleaned = clean_title(title)
    # "Artist - Song" is a convention of music uploads; for other videos the dash usually
    # separates a title from a subtitle, so only split titles in YouTube's Music category.
    is_music = any(str(c).strip().lower() == "music" for c in info.get("categories") or [])
    match = _SEPARATOR_RE.match(cleaned) if is_music and not track else None
    if match:
        return TrackTags(artist=match.group("artist").strip(), title=match.group("title").strip(), album=album)

    uploader = _first(info.get("uploader")) or _first(info.get("channel"))
    if uploader:
        uploader = _VEVO_RE.sub("", _TOPIC_RE.sub("", uploader)).strip() or uploader
    return TrackTags(artist=artist or uploader, title=track or cleaned or title, album=album)


def file_stem_for(info: dict, tags: TrackTags, template: str) -> str:
    """The (unsanitised) file name stem for a video according to the naming template."""
    title = (info.get("title") or "").strip() or info.get("id") or "audio"
    if template == "artist_title" and tags.artist and tags.title:
        return f"{tags.artist} - {tags.title}"
    return title


# --- verification -------------------------------------------------------------------------


@dataclass(frozen=True)
class ProbeResult:
    codec: str | None
    duration: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    has_cover: bool
    tags: dict = field(default_factory=dict)


def probe_file(path: Path | str, ffprobe: str) -> ProbeResult:
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        proc = run_hidden(cmd, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"Could not inspect the audio file: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        raise AppError(
            ErrorKind.CORRUPT_OUTPUT,
            "The audio file is damaged" + (f": {detail[-1]}" if detail else "."),
        )
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError as exc:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, "Could not read the audio file information.") from exc
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    cover = any(s.get("codec_type") == "video" for s in streams)

    def as_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def as_int(value):
        number = as_float(value)
        return int(number) if number is not None else None

    tags = {str(k).lower(): v for k, v in (fmt.get("tags") or {}).items()}
    return ProbeResult(
        codec=(audio or {}).get("codec_name"),
        duration=as_float(fmt.get("duration")) or as_float((audio or {}).get("duration")),
        bitrate=as_int((audio or {}).get("bit_rate")) or as_int(fmt.get("bit_rate")),
        sample_rate=as_int((audio or {}).get("sample_rate")),
        channels=as_int((audio or {}).get("channels")),
        has_cover=cover,
        tags=tags,
    )


def decoded_duration(path: Path | str, ffmpeg: str) -> float:
    """Decode the whole file once and return how many seconds of audio actually decode.

    MP3 headers written by LAME store the intended length, so a truncated file still *reports*
    its full duration. Decoding is the only reliable way to detect incomplete files.
    """
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
        "-f", "null", "-progress", "pipe:1", "-nostats", "-",
    ]
    try:
        proc = run_hidden(cmd, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"Could not decode the MP3 file: {exc}") from exc
    errors = [line for line in (proc.stderr or "").splitlines() if line.strip()]
    if proc.returncode != 0 or len(errors) > 5:
        raise AppError(
            ErrorKind.CORRUPT_OUTPUT,
            "The MP3 file does not decode cleanly" + (f": {errors[-1]}" if errors else "."),
        )
    decoded = 0.0
    for line in (proc.stdout or "").splitlines():
        key, _, value = line.partition("=")
        if key in ("out_time_us", "out_time_ms") and value.strip().lstrip("-").isdigit():
            decoded = max(decoded, int(value) / 1_000_000)
    return decoded


def verify_audio(
    path: Path | str,
    ffprobe: str,
    expected_duration: float | None = None,
    ffmpeg: str | None = None,
    codecs: tuple[str, ...] = ("mp3",),
) -> ProbeResult:
    """Raise :class:`AppError` (CORRUPT_OUTPUT) unless ``path`` is a complete, playable audio file."""
    path = Path(path)
    kind = path.suffix.lstrip(".").upper() or "audio"
    if not path.is_file() or path.stat().st_size < 1024:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"The {kind} file is missing or empty.")
    result = probe_file(path, ffprobe)
    if result.codec not in codecs:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"Unexpected audio codec in output: {result.codec or 'none'}.")
    duration = decoded_duration(path, ffmpeg) if ffmpeg else result.duration
    if not duration or duration < 0.5:
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"The {kind} file has no audio.")
    reference = expected_duration if expected_duration and expected_duration > 0 else result.duration
    if reference:
        tolerance = max(3.0, reference * 0.05)
        if abs(duration - reference) > tolerance:
            raise AppError(
                ErrorKind.CORRUPT_OUTPUT,
                f"The {kind} file is incomplete ({duration:.0f} s of {reference:.0f} s).",
            )
    return replace(result, duration=duration)


def verify_mp3(
    path: Path | str,
    ffprobe: str,
    expected_duration: float | None = None,
    ffmpeg: str | None = None,
) -> ProbeResult:
    """Raise :class:`AppError` (CORRUPT_OUTPUT) unless ``path`` is a complete, playable MP3."""
    return verify_audio(path, ffprobe, expected_duration, ffmpeg, codecs=("mp3",))


def tags_reference_video(tags: dict, video_id: str) -> bool:
    """True if the tags written by this app (purl/comment) point at ``video_id``."""
    if not video_id:
        return False
    for key in ("purl", "comment", "url", "www"):
        value = tags.get(key)
        if isinstance(value, str) and video_id in value:
            return True
    return False
