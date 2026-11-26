"""Offline tests of the component installer helpers."""

import pytest

from batch_audio_downloader.core.installer import (
    InstallError,
    _checksum_for,
    _exact_checksum,
    pick_ffmpeg_asset,
)
from batch_audio_downloader.engine import version_tuple

HASH_A = "a" * 64
HASH_B = "b" * 64


def release(*names):
    return {"assets": [{"name": name, "browser_download_url": f"https://example/{name}"} for name in names]}


def test_ffmpeg_asset_rolling_release_names():
    rel = release(
        "ffmpeg-master-latest-win64-lgpl-shared.zip",
        "ffmpeg-n8.1-latest-win64-lgpl-shared-8.1.zip",
        "ffmpeg-n9.0-latest-win64-lgpl-shared-9.0.zip",
        "ffmpeg-n9.0-latest-win64-gpl-shared-9.0.zip",
    )
    assert pick_ffmpeg_asset(rel)["name"] == "ffmpeg-n9.0-latest-win64-lgpl-shared-9.0.zip"


def test_ffmpeg_asset_dated_autobuild_names():
    rel = release(
        "ffmpeg-N-129308-g17de9f8597-win64-lgpl-shared.zip",
        "ffmpeg-n8.1.3-41-ga8029b6528-win64-lgpl-shared-8.1.zip",
        "ffmpeg-n9.0.2-982-g836df4e858-win64-lgpl-shared-9.0.zip",
        "ffmpeg-n9.0.2-982-g836df4e858-win64-gpl-shared-9.0.zip",
    )
    assert pick_ffmpeg_asset(rel)["name"] == "ffmpeg-n9.0.2-982-g836df4e858-win64-lgpl-shared-9.0.zip"


def test_ffmpeg_asset_falls_back_to_master_and_never_gpl():
    assert pick_ffmpeg_asset(release("ffmpeg-N-1-gabc-win64-lgpl-shared.zip"))["name"].startswith("ffmpeg-N-1")
    with pytest.raises(InstallError):
        pick_ffmpeg_asset(release("ffmpeg-n9.0-latest-win64-gpl-shared-9.0.zip", "checksums.sha256"))


def test_checksum_formats():
    sums = f"{HASH_A}  ffmpeg-n9.0-latest-win64-lgpl-shared-9.0.zip\n{HASH_B} *other.zip\n"
    assert _checksum_for(sums, "ffmpeg-n9.0-latest-win64-lgpl-shared-9.0.zip") == HASH_A
    deno = f"\r\nAlgorithm : SHA256\r\nHash      : {HASH_B.upper()}\r\nPath      : C:\\a\\deno.zip\r\n"
    assert _checksum_for(deno, "deno-x86_64-pc-windows-msvc.zip") == HASH_B
    assert _checksum_for("nothing here", "x.zip") is None
    ytdlp = f"{HASH_A}  yt-dlp\n{HASH_B}  yt-dlp.exe\n"
    assert _exact_checksum(ytdlp, "yt-dlp") == HASH_A
    assert _exact_checksum(ytdlp, "yt-dlp.exe") == HASH_B


def test_version_tuple():
    assert version_tuple("2026.11.23") < version_tuple("2026.12.01")
    assert version_tuple("2026.11.23.123456") > version_tuple("2026.11.23")
    assert version_tuple(None) == ()
