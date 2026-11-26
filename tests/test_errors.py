import errno
import urllib.error

import pytest
from yt_dlp.utils import DownloadError, ExtractorError

from batch_audio_downloader.core.errors import (
    AppError,
    ErrorKind,
    UserCancelled,
    classify,
    clean_message,
)


def ytdlp_error(message: str) -> DownloadError:
    cause = ExtractorError(message, expected=True)
    return DownloadError(f"ERROR: [youtube] dQw4w9WgXcQ: {message}", (type(cause), cause, None))


@pytest.mark.parametrize(
    "message, kind, retryable",
    [
        ("Video unavailable. This video has been removed by the uploader", ErrorKind.UNAVAILABLE, False),
        ("Private video. Sign in if you've been granted access to this video", ErrorKind.PRIVATE, False),
        ("Sign in to confirm your age. This video may be inappropriate for some users.",
         ErrorKind.AGE_RESTRICTED, False),
        ("Join this channel to get access to members-only content like this video", ErrorKind.MEMBERS_ONLY, False),
        ("This video is DRM protected", ErrorKind.DRM, False),
        ("This live event will begin in 3 hours.", ErrorKind.LIVE, False),
        ("Sign in to confirm you’re not a bot. Use --cookies-from-browser", ErrorKind.RATE_LIMITED, True),
        ("HTTP Error 429: Too Many Requests", ErrorKind.RATE_LIMITED, True),
        ("unable to download video data: HTTP Error 403: Forbidden", ErrorKind.HTTP_FORBIDDEN, True),
        ("Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", ErrorKind.NETWORK, True),
        ("HTTP Error 503: Service Unavailable", ErrorKind.NETWORK, True),
        ("nsig extraction failed: Some formats may be missing", ErrorKind.ENGINE_OUTDATED, False),
        ("Requested format is not available. Use --list-formats", ErrorKind.ENGINE_OUTDATED, False),
        ("ffprobe and ffmpeg not found. Please install or provide the path", ErrorKind.FFMPEG_MISSING, False),
        ("No supported JavaScript runtime could be found", ErrorKind.JS_RUNTIME_MISSING, False),
        ("Postprocessing: Conversion failed!", ErrorKind.FFMPEG_FAILED, True),
        ("Something completely unexpected", ErrorKind.UNKNOWN, True),
    ],
)
def test_classify_ytdlp_messages(message, kind, retryable):
    result = classify(ytdlp_error(message))
    assert result.kind is kind
    assert result.retryable is retryable
    assert result.message


def test_update_suggestions():
    assert classify(ytdlp_error("HTTP Error 403: Forbidden")).suggest_update
    assert classify(ytdlp_error("Signature extraction failed")).suggest_update
    assert not classify(ytdlp_error("Video unavailable")).suggest_update


def test_os_errors():
    disk = classify(OSError(errno.ENOSPC, "No space left on device"))
    assert disk.kind is ErrorKind.DISK_FULL and disk.blocks_queue and not disk.retryable
    perm = classify(PermissionError(errno.EACCES, "Permission denied"))
    assert perm.kind is ErrorKind.PERMISSION and perm.blocks_queue


def test_wrapped_os_error_inside_ytdlp_error():
    cause = OSError(errno.ENOSPC, "No space left on device")
    wrapped = DownloadError("ERROR: unable to write data: [Errno 28] No space left on device", (OSError, cause, None))
    assert classify(wrapped).kind is ErrorKind.DISK_FULL


def test_network_exception_types():
    assert classify(TimeoutError("timed out")).kind is ErrorKind.NETWORK
    assert classify(urllib.error.URLError("boom")).kind is ErrorKind.NETWORK
    assert classify(ConnectionResetError()).kind is ErrorKind.NETWORK


def test_app_errors_and_cancel():
    error = classify(AppError(ErrorKind.PATH_TOO_LONG, "Too long!"))
    assert error.kind is ErrorKind.PATH_TOO_LONG and error.message == "Too long!"
    assert classify(UserCancelled()).kind is ErrorKind.CANCELLED


def test_clean_message():
    assert clean_message("ERROR: [youtube] dQw4w9WgXcQ: Video unavailable") == "Video unavailable"
    assert clean_message("\x1b[0;31mERROR:\x1b[0m Unable to extract; please report this issue on ...") == (
        "Unable to extract"
    )
    assert clean_message("Postprocessing: Conversion failed!") == "Postprocessing: Conversion failed!"
