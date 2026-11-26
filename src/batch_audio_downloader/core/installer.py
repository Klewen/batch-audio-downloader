"""Download and install optional components from their official GitHub releases.

* FFmpeg/FFprobe: LGPL "shared" Windows build from https://github.com/BtbN/FFmpeg-Builds
* Deno (JavaScript runtime for yt-dlp's YouTube challenge solver): https://github.com/denoland/deno
* yt-dlp engine updates: zipimport build from https://github.com/yt-dlp/yt-dlp

Downloads are verified against the SHA-256 checksums published with each release.
This module can also be run from the command line (used by the build script)::

    python -m batch_audio_downloader.core.installer fetch-tools --dest build/tools
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import ssl
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from .. import __version__, paths
from .deps import deno_version, exe_name, ffmpeg_version

log = logging.getLogger(__name__)

USER_AGENT = f"BatchAudioDownloader/{__version__}"
FFMPEG_REPO = "BtbN/FFmpeg-Builds"
DENO_REPO = "denoland/deno"
YTDLP_REPO = "yt-dlp/yt-dlp"
DENO_ASSET = "deno-x86_64-pc-windows-msvc.zip"
# BtbN publishes a rolling "latest" release ("ffmpeg-n9.0-latest-win64-lgpl-shared-9.0.zip") and dated
# "autobuild-*" releases ("ffmpeg-n9.0.2-982-g836df4e858-win64-lgpl-shared-9.0.zip"). Accept both.
FFMPEG_RELEASE_RE = re.compile(r"^ffmpeg-n\d+\.\d+\S*-win64-lgpl-shared-(\d+)\.(\d+)\.zip$")
FFMPEG_MASTER_RE = re.compile(r"^ffmpeg-(?:master-latest|N-\d+-g[0-9a-f]+)-win64-lgpl-shared\.zip$")
_CHUNK = 256 * 1024

#: progress(stage_text, done_bytes, total_bytes); total is 0 when unknown.
ProgressCallback = Callable[[str, int, int], None]


class InstallError(Exception):
    pass


class InstallCancelled(Exception):
    pass


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover - fall back to the system store
        return ssl.create_default_context()


def _request(url: str, accept: str | None = None):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=60, context=_ssl_context())


def github_latest_release(repo: str) -> dict:
    try:
        with _request(f"https://api.github.com/repos/{repo}/releases/latest", "application/vnd.github+json") as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise InstallError(f"Could not reach GitHub to look up {repo}: {exc}") from exc


def _asset(release: dict, name: str) -> dict | None:
    return next((a for a in release.get("assets") or [] if a.get("name") == name), None)


def _fetch_text(url: str) -> str:
    with _request(url) as resp:
        return resp.read().decode("utf-8", "replace")


def _checksum_for(text: str, filename: str) -> str | None:
    """Find the SHA-256 of ``filename`` in a checksum file.

    Supports ``<hash>  <name>`` lists (sha256sum style) and single-file formats such as the
    PowerShell ``Get-FileHash`` list output Deno publishes (``Hash : <hash>``).
    """
    for line in text.splitlines():
        parts = line.strip().replace("*", " ").split()
        if len(parts) >= 2 and parts[-1].endswith(filename) and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    tokens = set(re.findall(r"\b[0-9a-fA-F]{64}\b", text))
    if len(tokens) == 1:
        return tokens.pop().lower()
    return None


def download(
    url: str,
    dest: Path,
    label: str,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> str:
    """Stream ``url`` to ``dest`` and return the SHA-256 hex digest."""
    digest = hashlib.sha256()
    with _request(url) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel is not None and cancel.is_set():
                raise InstallCancelled()
            chunk = resp.read(_CHUNK)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if progress:
                progress(label, done, total)
    return digest.hexdigest()


def _verify(actual: str, expected: str | None, name: str) -> None:
    if expected is None:
        log.warning("No checksum published for %s; skipping verification", name)
        return
    if actual.lower() != expected.lower():
        raise InstallError(f"Checksum mismatch for {name}. The download may be corrupted; please try again.")


def _replace_dir(staging: Path, target: Path) -> None:
    old = target.with_name(target.name + ".old")
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    shutil.rmtree(old, ignore_errors=True)


def pick_ffmpeg_asset(release: dict) -> dict:
    best: tuple[tuple[int, int], dict] | None = None
    for asset in release.get("assets") or []:
        match = FFMPEG_RELEASE_RE.match(asset.get("name", ""))
        if match:
            version = (int(match.group(1)), int(match.group(2)))
            if best is None or version > best[0]:
                best = (version, asset)
    if best is not None:
        return best[1]
    master = next((a for a in release.get("assets") or [] if FFMPEG_MASTER_RE.match(a.get("name", ""))), None)
    if master is None:
        raise InstallError("No suitable FFmpeg build was found in the release.")
    return master


def github_recent_releases(repo: str, count: int = 6) -> list[dict]:
    try:
        url = f"https://api.github.com/repos/{repo}/releases?per_page={count}"
        with _request(url, "application/vnd.github+json") as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise InstallError(f"Could not reach GitHub to look up {repo}: {exc}") from exc
    return [r for r in data if isinstance(r, dict) and not r.get("draft")]


def find_ffmpeg_release() -> tuple[dict, dict]:
    """Newest release that has a Windows LGPL shared build (uploads of a new build can be partial)."""
    for release in github_recent_releases(FFMPEG_REPO):
        try:
            asset = pick_ffmpeg_asset(release)
        except InstallError:
            continue
        if asset.get("state", "uploaded") == "uploaded" and _asset(release, "checksums.sha256"):
            return release, asset
    raise InstallError("No suitable FFmpeg build was found on GitHub. Please try again later.")


def install_ffmpeg(
    target_root: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Install ffmpeg.exe, ffprobe.exe and their DLLs into ``<target_root>/ffmpeg``."""
    target_root = Path(target_root or paths.components_dir())
    target_root.mkdir(parents=True, exist_ok=True)
    if progress:
        progress("Looking up the latest FFmpeg build", 0, 0)
    release, asset = find_ffmpeg_release()
    checksums = _asset(release, "checksums.sha256")
    expected = _checksum_for(_fetch_text(checksums["browser_download_url"]), asset["name"]) if checksums else None

    work = Path(tempfile.mkdtemp(prefix=".ffmpeg-", dir=target_root))
    try:
        archive = work / asset["name"]
        actual = download(asset["browser_download_url"], archive, "Downloading FFmpeg", progress, cancel)
        _verify(actual, expected, asset["name"])
        if progress:
            progress("Extracting FFmpeg", 0, 0)
        staging = work / "ffmpeg"
        staging.mkdir()
        wanted = {"ffmpeg.exe", "ffprobe.exe"}
        found: set[str] = set()
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                parts = member.filename.split("/")
                name = parts[-1]
                in_bin = len(parts) >= 2 and parts[-2] == "bin"
                is_license = len(parts) == 2 and name.upper().startswith("LICENSE")
                is_dll = name.lower().endswith(".dll") and not name.lower().startswith("sdl")
                if in_bin and (name in wanted or is_dll):
                    found.add(name)
                elif not is_license:
                    continue
                # Write by base name only: never trust paths inside the archive.
                with zf.open(member) as src, open(staging / name, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        if not wanted <= found:
            raise InstallError("The FFmpeg archive does not contain ffmpeg.exe and ffprobe.exe.")
        if ffmpeg_version(str(staging / "ffmpeg.exe")) is None:
            raise InstallError("The downloaded FFmpeg does not run on this computer.")
        target = target_root / "ffmpeg"
        _replace_dir(staging, target)
        if progress:
            progress("FFmpeg installed", 1, 1)
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install_deno(
    target_root: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Install deno.exe into ``<target_root>/deno``."""
    target_root = Path(target_root or paths.components_dir())
    target_root.mkdir(parents=True, exist_ok=True)
    if progress:
        progress("Looking up the latest Deno release", 0, 0)
    release = github_latest_release(DENO_REPO)
    asset = _asset(release, DENO_ASSET)
    if asset is None:
        raise InstallError("No Windows build of Deno was found in the latest release.")
    checksum_asset = _asset(release, DENO_ASSET + ".sha256sum")
    expected = None
    if checksum_asset:
        expected = _checksum_for(_fetch_text(checksum_asset["browser_download_url"]), DENO_ASSET)

    work = Path(tempfile.mkdtemp(prefix=".deno-", dir=target_root))
    try:
        archive = work / DENO_ASSET
        actual = download(asset["browser_download_url"], archive, "Downloading Deno", progress, cancel)
        _verify(actual, expected, DENO_ASSET)
        if progress:
            progress("Extracting Deno", 0, 0)
        staging = work / "deno"
        staging.mkdir()
        with zipfile.ZipFile(archive) as zf:
            member = next((m for m in zf.infolist() if m.filename.split("/")[-1] == exe_name("deno")), None)
            if member is None:
                raise InstallError("The Deno archive does not contain deno.exe.")
            with zf.open(member) as src, open(staging / exe_name("deno"), "wb") as dst:
                shutil.copyfileobj(src, dst)
        license_text = (
            "Deno is distributed under the MIT License.\n"
            "Copyright 2018-2026 the Deno authors.\n"
            "Source code and full license: https://github.com/denoland/deno\n"
        )
        (staging / "LICENSE.txt").write_text(license_text, encoding="utf-8")
        if deno_version(str(staging / exe_name("deno"))) is None:
            raise InstallError("The downloaded Deno does not run on this computer.")
        target = target_root / "deno"
        _replace_dir(staging, target)
        if progress:
            progress("Deno installed", 1, 1)
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def latest_engine_version() -> str | None:
    release = github_latest_release(YTDLP_REPO)
    return release.get("tag_name")


def update_engine(
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    target: Path | None = None,
) -> str:
    """Download the latest yt-dlp zipimport build. Returns its version (effective after restart)."""
    from ..engine import override_path, zip_engine_version

    target = Path(target or override_path())
    if progress:
        progress("Looking up the latest yt-dlp release", 0, 0)
    release = github_latest_release(YTDLP_REPO)
    asset = _asset(release, "yt-dlp")
    sums = _asset(release, "SHA2-256SUMS")
    if asset is None:
        raise InstallError("The latest yt-dlp release has no zipimport build.")
    # SHA2-256SUMS lists every release file; match the exact name "yt-dlp".
    expected = _exact_checksum(_fetch_text(sums["browser_download_url"]), "yt-dlp") if sums else None
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".yt-dlp-", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        actual = download(asset["browser_download_url"], tmp, "Downloading yt-dlp", progress, cancel)
        _verify(actual, expected, "yt-dlp")
        version = zip_engine_version(tmp)
        if not version:
            raise InstallError("The downloaded yt-dlp build is not valid.")
        with zipfile.ZipFile(tmp) as zf:
            names = set(zf.namelist())
        if not any(name.startswith("yt_dlp_ejs/") for name in names):
            log.warning("Updated yt-dlp build does not bundle yt-dlp-ejs")
        os.replace(tmp, target)
        if progress:
            progress(f"yt-dlp {version} downloaded", 1, 1)
        return version
    finally:
        if tmp.exists():
            tmp.unlink()


def _exact_checksum(text: str, filename: str) -> str | None:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == filename:
            return parts[0].lower()
    return None


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m batch_audio_downloader.core.installer")
    sub = parser.add_subparsers(dest="command", required=True)
    fetch = sub.add_parser("fetch-tools", help="Download FFmpeg and Deno into a folder (for bundling)")
    fetch.add_argument("--dest", required=True, type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    last: dict[str, int] = {}

    def report(stage: str, done: int, total: int) -> None:
        percent = int(done * 100 / total) if total else -1
        if last.get(stage) == percent // 10:
            return
        last[stage] = percent // 10
        print(f"{stage}: {percent}%" if percent >= 0 else stage, flush=True)

    if args.command == "fetch-tools":
        ffmpeg_dir = install_ffmpeg(args.dest, report)
        deno_dir = install_deno(args.dest, report)
        print(f"FFmpeg: {ffmpeg_dir}\nDeno:   {deno_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
