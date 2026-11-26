"""Error types and translation of low-level failures into user-friendly messages."""

from __future__ import annotations

import errno
import re
import socket
import urllib.error
from dataclasses import dataclass
from enum import Enum


class ErrorKind(str, Enum):
    INVALID_URL = "invalid_url"
    UNAVAILABLE = "unavailable"
    PRIVATE = "private"
    AGE_RESTRICTED = "age_restricted"
    MEMBERS_ONLY = "members_only"
    DRM = "drm"
    LIVE = "live"
    RATE_LIMITED = "rate_limited"
    NETWORK = "network"
    HTTP_FORBIDDEN = "http_forbidden"
    ENGINE_OUTDATED = "engine_outdated"
    JS_RUNTIME_MISSING = "js_runtime_missing"
    FFMPEG_MISSING = "ffmpeg_missing"
    FFMPEG_FAILED = "ffmpeg_failed"
    CORRUPT_OUTPUT = "corrupt_output"
    DISK_FULL = "disk_full"
    PERMISSION = "permission"
    PATH_TOO_LONG = "path_too_long"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class UserCancelled(Exception):
    """Raised inside a download job when the user cancelled it."""


class AppError(Exception):
    """An error raised by the application itself with an already friendly message."""

    def __init__(self, kind: ErrorKind, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class ClassifiedError:
    kind: ErrorKind
    message: str
    detail: str = ""
    retryable: bool = False
    #: Stop starting new downloads (every following item would fail the same way).
    blocks_queue: bool = False
    #: Updating yt-dlp is likely to fix this.
    suggest_update: bool = False


# kind -> (retryable, blocks_queue, suggest_update)
_TRAITS: dict[ErrorKind, tuple[bool, bool, bool]] = {
    ErrorKind.INVALID_URL: (False, False, False),
    ErrorKind.UNAVAILABLE: (False, False, False),
    ErrorKind.PRIVATE: (False, False, False),
    ErrorKind.AGE_RESTRICTED: (False, False, False),
    ErrorKind.MEMBERS_ONLY: (False, False, False),
    ErrorKind.DRM: (False, False, False),
    ErrorKind.LIVE: (False, False, False),
    ErrorKind.RATE_LIMITED: (True, False, False),
    ErrorKind.NETWORK: (True, False, False),
    ErrorKind.HTTP_FORBIDDEN: (True, False, True),
    ErrorKind.ENGINE_OUTDATED: (False, False, True),
    ErrorKind.JS_RUNTIME_MISSING: (False, True, False),
    ErrorKind.FFMPEG_MISSING: (False, True, False),
    ErrorKind.FFMPEG_FAILED: (True, False, False),
    ErrorKind.CORRUPT_OUTPUT: (True, False, False),
    ErrorKind.DISK_FULL: (False, True, False),
    ErrorKind.PERMISSION: (False, True, False),
    ErrorKind.PATH_TOO_LONG: (False, False, False),
    ErrorKind.CANCELLED: (False, False, False),
    ErrorKind.UNKNOWN: (True, False, False),
}

_FRIENDLY: dict[ErrorKind, str] = {
    ErrorKind.INVALID_URL: "Not a valid YouTube video link.",
    ErrorKind.UNAVAILABLE: "Video unavailable (removed, blocked or not accessible).",
    ErrorKind.PRIVATE: "This video is private.",
    ErrorKind.AGE_RESTRICTED: "Age-restricted video. It requires signing in, which is not supported.",
    ErrorKind.MEMBERS_ONLY: "Members-only or paid content. It is not supported.",
    ErrorKind.DRM: "This video is DRM-protected and cannot be downloaded.",
    ErrorKind.LIVE: "Live streams and upcoming premieres cannot be downloaded.",
    ErrorKind.RATE_LIMITED: "YouTube is limiting requests. Waiting before trying again.",
    ErrorKind.NETWORK: "Network error. Check your internet connection.",
    ErrorKind.HTTP_FORBIDDEN: "YouTube refused the download (HTTP 403). Updating yt-dlp usually fixes this.",
    ErrorKind.ENGINE_OUTDATED: "YouTube changed something. Update the download engine (yt-dlp).",
    ErrorKind.JS_RUNTIME_MISSING: "The JavaScript runtime (Deno) is missing. Install components first.",
    ErrorKind.FFMPEG_MISSING: "FFmpeg is missing. Install components first.",
    ErrorKind.FFMPEG_FAILED: "MP3 conversion failed.",
    ErrorKind.CORRUPT_OUTPUT: "The converted file is incomplete or damaged.",
    ErrorKind.DISK_FULL: "Not enough free disk space.",
    ErrorKind.PERMISSION: "No permission to write to the destination folder.",
    ErrorKind.PATH_TOO_LONG: "The destination path is too long for Windows.",
    ErrorKind.CANCELLED: "Cancelled.",
    ErrorKind.UNKNOWN: "Download failed.",
}

# Ordered (pattern, kind) pairs matched against the lower-cased error text.
_PATTERNS: list[tuple[re.Pattern[str], ErrorKind]] = [
    (re.compile(p), kind)
    for p, kind in [
        (r"\bdrm\b", ErrorKind.DRM),
        (r"no supported javascript runtime|javascript runtime|js runtime|jsc provider|"
         r"challenge solver|ejs script", ErrorKind.JS_RUNTIME_MISSING),
        (r"ffprobe and ffmpeg not found|ffmpeg not found|ffprobe not found|ffmpeg is not installed|"
         r"postprocessing: ffmpeg not found", ErrorKind.FFMPEG_MISSING),
        (r"not a bot|confirm you.re not a bot|http error 429|too many requests|rate.limit",
         ErrorKind.RATE_LIMITED),
        (r"private video|video is private", ErrorKind.PRIVATE),
        (r"confirm your age|age.restricted|inappropriate for some users|age verification",
         ErrorKind.AGE_RESTRICTED),
        (r"members.only|join this channel|channel.s members|requires payment|purchase|"
         r"premium members|paid content", ErrorKind.MEMBERS_ONLY),
        (r"live event will begin|premieres in|premiere will begin|is_upcoming|this live event|"
         r"live stream|livestream|is live", ErrorKind.LIVE),
        (r"video unavailable|has been removed|no longer available|been terminated|"
         r"not available in your country|blocked it in your country|copyright|does not exist|"
         r"incomplete youtube id|this video is unavailable|unavailable video|video not found|"
         r"404: not found|http error 404|playlist does not exist|unable to recognize playlist",
         ErrorKind.UNAVAILABLE),
        (r"unsupported url|is not a valid url|not a valid url", ErrorKind.INVALID_URL),
        (r"no space left|not enough space|disk full|errno 28|winerror 112", ErrorKind.DISK_FULL),
        (r"permission denied|access is denied|errno 13|winerror 5\b|read-only file system",
         ErrorKind.PERMISSION),
        (r"http error 403|403: forbidden", ErrorKind.HTTP_FORBIDDEN),
        (r"signature extraction failed|nsig extraction failed|unable to extract|"
         r"please report this issue|challenge solving failed|n challenge|requested format is not available|"
         r"only images are available|failed to parse json|unable to decode|player response",
         ErrorKind.ENGINE_OUTDATED),
        (r"timed out|timeout|getaddrinfo failed|name resolution|failed to resolve|connection reset|"
         r"connection aborted|connection refused|network is unreachable|no route to host|"
         r"unable to download webpage|unable to download api page|unable to download video data|"
         r"http error 5\d\d|remote end closed|incompleteread|incomplete read|ssl|eof occurred|"
         r"winerror 100\d\d|winerror 110\d\d|connection error|transporterror|"
         r"content too short|did not get any data", ErrorKind.NETWORK),
        (r"postprocessing|conversion failed|ffmpeg exited|error opening input|invalid data found|"
         r"audio conversion failed", ErrorKind.FFMPEG_FAILED),
    ]
]

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PREFIX_RE = re.compile(r"^(?:error:\s*)?(?:\[[^\]]+\]\s*(?:[A-Za-z0-9_-]{11}:\s*)?)?", re.IGNORECASE)
_REPORT_RE = re.compile(r"\s*(?:please report this issue|;\s*please report|confirm you are on the latest).*$",
                        re.IGNORECASE | re.DOTALL)


def clean_message(text: str) -> str:
    """Strip yt-dlp prefixes, colour codes and boilerplate from an error message."""
    text = _ANSI_RE.sub("", str(text or "")).strip()
    text = text.splitlines()[0] if text else ""
    text = _PREFIX_RE.sub("", text, count=1)
    text = _REPORT_RE.sub("", text).strip()
    return text[:300]


def _iter_chain(exc: BaseException):
    seen = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        exc_info = getattr(current, "exc_info", None)
        nested = exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) > 1 else None
        current = nested or current.__cause__ or current.__context__


def _make(kind: ErrorKind, detail: str, message: str | None = None) -> ClassifiedError:
    retryable, blocks, update = _TRAITS[kind]
    return ClassifiedError(
        kind=kind,
        message=message or _FRIENDLY[kind],
        detail=detail,
        retryable=retryable,
        blocks_queue=blocks,
        suggest_update=update,
    )


def classify_text(text: str) -> ErrorKind:
    lowered = (text or "").lower()
    for pattern, kind in _PATTERNS:
        if pattern.search(lowered):
            return kind
    return ErrorKind.UNKNOWN


def classify(exc: BaseException) -> ClassifiedError:
    """Map any exception raised while downloading to a :class:`ClassifiedError`."""
    chain = list(_iter_chain(exc))
    detail = clean_message(str(exc)) or exc.__class__.__name__

    for item in chain:
        if isinstance(item, UserCancelled):
            return _make(ErrorKind.CANCELLED, detail)
        if isinstance(item, AppError):
            return _make(item.kind, item.message, item.message)

    for item in chain:
        if isinstance(item, OSError):
            code = getattr(item, "errno", None)
            winerror = getattr(item, "winerror", None)
            if code == errno.ENOSPC or winerror in (39, 112):
                return _make(ErrorKind.DISK_FULL, detail)
            if code in (errno.EACCES, errno.EPERM, errno.EROFS) or winerror in (5, 32):
                return _make(ErrorKind.PERMISSION, detail)
            if code == errno.ENAMETOOLONG or winerror in (206,):
                return _make(ErrorKind.PATH_TOO_LONG, detail)

    full_text = " | ".join(str(item) for item in chain)
    kind = classify_text(full_text)
    if kind is ErrorKind.UNKNOWN:
        for item in chain:
            if isinstance(item, (socket.timeout, TimeoutError, ConnectionError, urllib.error.URLError)):
                kind = ErrorKind.NETWORK
                break
            name = type(item).__name__
            if name in ("TransportError", "IncompleteRead", "ProxyError", "SSLError"):
                kind = ErrorKind.NETWORK
                break
            if name == "PostProcessingError":
                kind = ErrorKind.FFMPEG_FAILED
                break

    if kind is ErrorKind.UNKNOWN:
        return _make(kind, detail, _shorten(detail or _FRIENDLY[kind]))
    if kind is ErrorKind.UNAVAILABLE and detail:
        # yt-dlp's own wording is specific here ("removed by the uploader", "not available in your country").
        return _make(kind, detail, _shorten(detail))
    if kind is ErrorKind.FFMPEG_FAILED and detail:
        return _make(kind, detail, _shorten(f"{_FRIENDLY[kind]} {detail}"))
    return _make(kind, detail)


def _shorten(text: str, limit: int = 220) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
