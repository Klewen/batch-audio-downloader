"""Windows-safe file naming."""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

from .errors import AppError, ErrorKind

#: Classic Win32 MAX_PATH is 260 including the terminating NUL character.
MAX_PATH = 259
#: Upper bound for a generated file name stem; keeps names readable and paths short.
DEFAULT_MAX_STEM = 150
#: Room reserved for a " (123)" de-duplication suffix.
_SUFFIX_RESERVE = 6
#: Shortest stem we are willing to produce before giving up with "path too long".
_MIN_STEM = 12

_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in "0123456789¹²³"}
    | {f"LPT{i}" for i in "0123456789¹²³"}
)
_WHITESPACE_CONTROL_RE = re.compile(r"[\t\r\n\v\f]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_COLON_SPACE_RE = re.compile(r"\s*:\s+")
_SPACES_RE = re.compile(r"\s+")
_REPLACEMENTS = str.maketrans(
    {
        "<": "(",
        ">": ")",
        ":": "-",
        '"': "'",
        "/": "-",
        "\\": "-",
        "|": "-",
        "?": "",
        "*": "",
    }
)


def utf16_len(text: str) -> int:
    """Length in UTF-16 code units, which is what NTFS and MAX_PATH count."""
    return len(text.encode("utf-16-le")) // 2


def _truncate_utf16(text: str, limit: int) -> str:
    if utf16_len(text) <= limit:
        return text
    out = []
    used = 0
    for char in text:
        size = 2 if ord(char) > 0xFFFF else 1
        if used + size > limit:
            break
        out.append(char)
        used += size
    return "".join(out)


def _strip_edges(text: str) -> str:
    # Windows silently drops trailing dots and spaces, which breaks later lookups.
    return text.strip().rstrip(". ").strip()


def sanitize_filename(name: str, max_length: int = DEFAULT_MAX_STEM, fallback: str = "audio") -> str:
    """Turn arbitrary text (e.g. a video title) into a valid Windows file name stem."""
    text = unicodedata.normalize("NFC", name or "")
    text = _WHITESPACE_CONTROL_RE.sub(" ", text)
    text = _CONTROL_RE.sub("", text)
    text = _COLON_SPACE_RE.sub(" - ", text)
    text = text.translate(_REPLACEMENTS)
    text = _SPACES_RE.sub(" ", text)
    text = _strip_edges(text)
    text = _truncate_utf16(text, max(1, max_length))
    text = _strip_edges(text)
    if not text or set(text) <= {".", " "}:
        text = fallback
    if text.split(".")[0].strip().upper() in _RESERVED_NAMES:
        text = f"_{text}"
    return text


def fit_stem(stem: str, directory: Path, extension: str, max_stem: int = DEFAULT_MAX_STEM) -> str:
    """Shorten ``stem`` so that ``directory / (stem + suffix + extension)`` fits in MAX_PATH."""
    budget = MAX_PATH - utf16_len(str(directory)) - 1 - utf16_len(extension) - _SUFFIX_RESERVE
    limit = min(max_stem, budget)
    if limit < _MIN_STEM:
        raise AppError(
            ErrorKind.PATH_TOO_LONG,
            "The destination folder path is too long for Windows. Choose a folder with a shorter path.",
        )
    return sanitize_filename(stem, max_length=limit)


def candidate_names(stem: str, extension: str, limit: int = 9999):
    """Yield ``stem.ext``, ``stem (2).ext``, ``stem (3).ext`` ..."""
    yield f"{stem}{extension}"
    for number in range(2, limit + 1):
        yield f"{stem} ({number}){extension}"


def path_key(path: Path | str) -> str:
    """Case-insensitive comparison key for paths (Windows semantics)."""
    return os.path.normcase(os.path.abspath(str(path)))
