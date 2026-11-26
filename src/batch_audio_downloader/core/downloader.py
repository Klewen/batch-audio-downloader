"""Download the audio of one video (or resolve one playlist) with yt-dlp and FFmpeg.

Everything in this module runs on worker threads. Jobs report back through a
:class:`JobListener` and are controlled (pause/cancel) through a :class:`JobControl`.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .errors import AppError, ErrorKind, UserCancelled
from .filenames import candidate_names, fit_stem, path_key
from .media import (
    TrackTags,
    file_stem_for,
    guess_tags,
    probe_file,
    tags_reference_video,
    target_bitrate,
    verify_audio,
)
from .models import JobOptions, Status
from .urls import _VIDEO_ID_RE, video_url

log = logging.getLogger(__name__)

TEMP_DIR_NAME = ".batch-audio-downloader-temp"
_PROGRESS_INTERVAL = 0.25
_PARTIAL_SUFFIXES = (".part", ".ytdl")
_MB = 1024 * 1024


# --- shared types ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Toolset:
    ffmpeg: str | None
    ffprobe: str | None
    js_runtime_name: str | None = None
    js_runtime_path: str | None = None
    allow_remote_ejs: bool = False
    cache_dir: str | None = None


@dataclass
class JobResult:
    status: Status
    path: str | None
    title: str
    artist: str | None = None
    duration: float | None = None
    bitrate: int | None = None
    size: int | None = None
    message: str = ""


@dataclass(frozen=True)
class PlaylistEntry:
    url: str
    video_id: str
    title: str


@dataclass(frozen=True)
class PlaylistResult:
    title: str
    entries: list[PlaylistEntry]


class JobListener(Protocol):
    def status(self, status: Status, message: str = "") -> None: ...

    def info(self, title: str, duration: float | None) -> None: ...

    def progress(self, percent: float, speed: float | None, eta: float | None) -> None: ...


class NullListener:
    def status(self, status: Status, message: str = "") -> None:
        pass

    def info(self, title: str, duration: float | None) -> None:
        pass

    def progress(self, percent: float, speed: float | None, eta: float | None) -> None:
        pass


def _set_event() -> threading.Event:
    event = threading.Event()
    event.set()
    return event


class JobControl:
    """Pause/cancel state shared by the queue manager (UI thread) and a job (worker thread)."""

    def __init__(self, resume_event: threading.Event | None = None):
        self._cancel = threading.Event()
        self.keep_partial = False
        #: Set while downloads may run; cleared while the queue is paused.
        self.resume_event = resume_event if resume_event is not None else _set_event()

    def cancel(self, keep_partial: bool = False) -> None:
        self.keep_partial = keep_partial
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        if self._cancel.is_set():
            raise UserCancelled()

    def wait_while_paused(self, on_pause: Callable[[], None], on_resume: Callable[[], None]) -> None:
        if self.resume_event.is_set():
            return
        on_pause()
        while not self.resume_event.wait(0.2):
            self.check()
        self.check()
        on_resume()


# --- file system helpers ----------------------------------------------------------------------


def temp_dir_for(dest_dir: Path | str) -> Path:
    return Path(dest_dir) / TEMP_DIR_NAME


def ensure_temp_dir(dest_dir: Path | str) -> Path:
    temp = temp_dir_for(dest_dir)
    temp.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(temp), 0x02)  # FILE_ATTRIBUTE_HIDDEN
        except Exception:  # pragma: no cover - cosmetic only
            pass
    return temp


def cleanup_temp_files(dest_dir: Path | str, video_id: str | None, keep_partial: bool = False) -> None:
    """Delete intermediate files of ``video_id``; optionally keep resumable partial downloads."""
    if not video_id:
        return
    temp = temp_dir_for(dest_dir)
    if not temp.is_dir():
        return
    for entry in temp.glob(f"{video_id}.*"):
        if keep_partial and entry.name.endswith(_PARTIAL_SUFFIXES):
            continue
        try:
            entry.unlink()
        except OSError as exc:
            log.debug("Could not delete %s: %s", entry, exc)


def remove_temp_dir_if_empty(dest_dir: Path | str) -> None:
    temp = temp_dir_for(dest_dir)
    try:
        temp.rmdir()
    except OSError:
        pass


def check_writable(dest_dir: Path | str) -> None:
    """Make sure the destination exists and is writable, raising a friendly AppError otherwise."""
    dest = Path(dest_dir)
    if not str(dest_dir).strip():
        raise AppError(ErrorKind.PERMISSION, "No destination folder selected.")
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AppError(ErrorKind.PERMISSION, f"Cannot create the destination folder: {exc.strerror or exc}") from exc
    probe = dest / f".write-test-{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        with open(probe, "wb") as handle:
            handle.write(b"ok")
    except OSError as exc:
        raise AppError(
            ErrorKind.PERMISSION,
            f"No permission to write to {dest}. Choose another folder.",
        ) from exc
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def human_size(num_bytes: float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def estimate_required_space(duration: float | None, source_abr: float | None, kbps: int) -> int:
    if not duration:
        return 150 * _MB
    per_second = ((source_abr or 160.0) + kbps) * 1000 / 8
    return int(duration * per_second * 1.3) + 25 * _MB


def check_disk_space(dest_dir: Path | str, required: int) -> None:
    try:
        free = shutil.disk_usage(dest_dir).free
    except OSError:
        return
    if free < required:
        drive = os.path.splitdrive(str(Path(dest_dir).resolve()))[0] or str(dest_dir)
        raise AppError(
            ErrorKind.DISK_FULL,
            f"Not enough free disk space on {drive} ({human_size(free)} free, about {human_size(required)} needed).",
        )


class NameRegistry:
    """Hands out unique output file names across parallel jobs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reserved: set[str] = set()

    def reserve(
        self,
        dest_dir: Path,
        stem: str,
        extension: str,
        is_same_video: Callable[[Path], bool] | None = None,
    ) -> tuple[Path, Path | None]:
        """Reserve a free name. Returns ``(reserved_path, existing_copy)``.

        ``existing_copy`` is set (and nothing is reserved) when a file with a candidate name
        already exists and ``is_same_video`` says it is this very video.
        """
        with self._lock:
            for name in candidate_names(stem, extension):
                candidate = dest_dir / name
                key = path_key(candidate)
                if key in self._reserved:
                    continue
                if candidate.exists():
                    if is_same_video is not None and is_same_video(candidate):
                        return candidate, candidate
                    continue
                self._reserved.add(key)
                return candidate, None
        raise AppError(ErrorKind.PERMISSION, "Could not find a free file name in the destination folder.")

    def release(self, path: Path) -> None:
        with self._lock:
            self._reserved.discard(path_key(path))

    def commit(self, source: Path, reserved: Path) -> Path:
        """Move ``source`` to ``reserved`` (or the next free name if it appeared meanwhile)."""
        with self._lock:
            target = reserved
            if target.exists():
                stem = reserved.stem
                for name in candidate_names(stem, reserved.suffix):
                    candidate = reserved.parent / name
                    if not candidate.exists() and path_key(candidate) not in self._reserved:
                        target = candidate
                        break
            os.replace(source, target)
            return target


# --- yt-dlp glue --------------------------------------------------------------------------------


class _YdlLogger:
    def __init__(self, label: str):
        self.label = label
        self.warnings: list[str] = []

    def debug(self, msg: str) -> None:
        log.debug("[%s] %s", self.label, msg)

    def info(self, msg: str) -> None:
        log.debug("[%s] %s", self.label, msg)

    def warning(self, msg: str) -> None:
        self.warnings.append(msg)
        log.info("[%s] yt-dlp warning: %s", self.label, msg)

    def error(self, msg: str) -> None:
        log.warning("[%s] yt-dlp error: %s", self.label, msg)


def base_params(tools: Toolset, logger: _YdlLogger) -> dict:
    params: dict = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": logger,
        "color": {"stdout": "no_color", "stderr": "no_color"},
        "socket_timeout": 30,
        "extractor_retries": 3,
        "retries": 10,
        "fragment_retries": 10,
        "file_access_retries": 5,
        "cachedir": tools.cache_dir or False,
    }
    if tools.ffmpeg:
        params["ffmpeg_location"] = str(Path(tools.ffmpeg).parent)
    if tools.js_runtime_name:
        config = {"path": tools.js_runtime_path} if tools.js_runtime_path else {}
        params["js_runtimes"] = {tools.js_runtime_name: config}
    if tools.allow_remote_ejs:
        params["remote_components"] = ["ejs:github"]
    # Debug/test knob: throttle downloads (bytes per second), e.g. to observe pausing.
    ratelimit = os.environ.get("BATCH_AUDIO_DOWNLOADER_RATELIMIT", "").strip()
    if ratelimit.isdigit():
        params["ratelimit"] = int(ratelimit)
    return params


_PP_MESSAGES = {
    "ExtractAudio": "{convert}",
    "Metadata": "Writing tags",
    "EmbedThumbnail": "Adding cover art",
}

_ORIGINAL_AUDIO_FORMAT = "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best"
_SQUARE_CROP ="crop='if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'"


class AudioJob:
    """Download, convert, tag and verify the audio of a single video."""

    def __init__(
        self,
        url: str,
        video_id: str | None,
        options: JobOptions,
        tools: Toolset,
        control: JobControl,
        listener: JobListener,
        names: NameRegistry,
        history=None,
    ):
        self.url = url
        self.video_id = video_id
        self.options = options
        self.tools = tools
        self.control = control
        self.listener = listener
        self.names = names
        self.history = history
        self._kbps = 0
        self._last_emit = 0.0
        self._last_pp = ""

    # -- hooks (worker thread) --

    def _on_progress(self, data: dict) -> None:
        self.control.check()
        self.control.wait_while_paused(
            lambda: self.listener.status(Status.PAUSED, "Paused"),
            lambda: self.listener.status(Status.DOWNLOADING),
        )
        state = data.get("status")
        if state == "downloading":
            now = time.monotonic()
            if now - self._last_emit < _PROGRESS_INTERVAL:
                return
            self._last_emit = now
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes") or 0
            if total:
                percent = done / total * 100
            elif data.get("fragment_count"):
                percent = (data.get("fragment_index") or 0) / data["fragment_count"] * 100
            else:
                percent = 0.0
            self.listener.progress(max(0.0, min(percent, 99.9)), data.get("speed"), data.get("eta"))
        elif state == "finished":
            self.listener.progress(100.0, None, None)

    def _on_postprocess(self, data: dict) -> None:
        self.control.check()
        if data.get("status") != "started":
            return
        name = data.get("postprocessor") or ""
        # yt-dlp attaches hooks once per set_downloader() call, so events can arrive twice.
        if name == self._last_pp:
            return
        self._last_pp = name
        template = _PP_MESSAGES.get(name)
        if template:
            convert = (
                f"Converting to MP3 ({self._kbps} kbps)" if self.options.convert_mp3 else "Saving original audio (M4A)"
            )
            self.listener.status(Status.CONVERTING, template.format(convert=convert))

    # -- helpers --

    def _require_tools(self) -> None:
        if not (self.tools.ffmpeg and self.tools.ffprobe):
            raise AppError(ErrorKind.FFMPEG_MISSING, "FFmpeg is not installed. Click 'Install components'.")
        if not self.tools.js_runtime_name:
            raise AppError(
                ErrorKind.JS_RUNTIME_MISSING,
                "A JavaScript runtime (Deno) is required for YouTube. Click 'Install components'.",
            )

    def _params(self, temp_dir: Path, label: str) -> dict:
        o = self.options
        params = base_params(self.tools, _YdlLogger(label))
        params.update(
            {
                "noplaylist": True,
                # Keep-original mode prefers YouTube's AAC stream so it can be saved without re-encoding.
                "format": "bestaudio/best" if o.convert_mp3 else _ORIGINAL_AUDIO_FORMAT,
                "paths": {"home": str(temp_dir), "temp": str(temp_dir)},
                "outtmpl": {"default": "%(id)s.%(ext)s"},
                "progress_hooks": [self._on_progress],
                "postprocessor_hooks": [self._on_postprocess],
                "continuedl": True,
                "updatetime": False,
                "writethumbnail": bool(o.embed_thumbnail),
                "windowsfilenames": True,
            }
        )
        if o.embed_thumbnail and o.square_thumbnail:
            params["postprocessor_args"] = {
                "thumbnailsconvertor+ffmpeg_o": ["-c:v", "mjpeg", "-q:v", "2", "-vf", _SQUARE_CROP],
            }
        return params

    @staticmethod
    def _validate(info: dict | None) -> dict:
        if not info:
            raise AppError(ErrorKind.UNAVAILABLE, "YouTube returned no information for this video.")
        if info.get("_type") in ("playlist", "multi_video"):
            raise AppError(ErrorKind.INVALID_URL, "This link points to a playlist, not a single video.")
        live = info.get("live_status")
        if info.get("is_live") or live == "is_live":
            raise AppError(ErrorKind.LIVE, "Live streams cannot be downloaded. Try again after the stream ends.")
        if live == "is_upcoming":
            raise AppError(ErrorKind.LIVE, "This premiere or live stream has not started yet.")
        if live == "post_live":
            raise AppError(ErrorKind.LIVE, "YouTube is still processing this stream recording. Try again later.")
        if info.get("_has_drm") or info.get("has_drm"):
            raise AppError(ErrorKind.DRM, "This video is DRM-protected and cannot be downloaded.")
        return info

    def _is_same_video(self, path: Path, video_id: str) -> bool:
        if not self.tools.ffprobe:
            return False
        try:
            return tags_reference_video(probe_file(path, self.tools.ffprobe).tags, video_id)
        except Exception:
            return False

    @staticmethod
    def _apply_tags(info: dict, tags: TrackTags) -> None:
        # yt-dlp's FFmpegMetadata post-processor gives "meta_*" fields priority.
        if tags.artist:
            info["meta_artist"] = tags.artist
        if tags.title:
            info["meta_title"] = tags.title
        if tags.album:
            info["meta_album"] = tags.album

    def _add_postprocessors(self, ydl, kbps: int) -> None:
        from yt_dlp.postprocessor import (
            EmbedThumbnailPP,
            FFmpegExtractAudioPP,
            FFmpegMetadataPP,
            FFmpegThumbnailsConvertorPP,
        )

        o = self.options
        if o.embed_thumbnail:
            ydl.add_post_processor(FFmpegThumbnailsConvertorPP(ydl, format="jpg"), when="before_dl")
        if o.convert_mp3:
            extract = FFmpegExtractAudioPP(ydl, preferredcodec="mp3", preferredquality=str(kbps))
        else:
            # AAC sources are copied into .m4a unchanged; anything else is converted to AAC.
            extract = FFmpegExtractAudioPP(ydl, preferredcodec="m4a")
        ydl.add_post_processor(extract, when="post_process")
        if o.embed_metadata:
            ydl.add_post_processor(
                FFmpegMetadataPP(ydl, add_metadata=True, add_chapters=False, add_infojson=False),
                when="post_process",
            )
        if o.embed_thumbnail:
            ydl.add_post_processor(EmbedThumbnailPP(ydl, already_have_thumbnail=False), when="post_process")

    @staticmethod
    def _find_output(result: dict | None, temp_dir: Path, video_id: str, extension: str) -> Path:
        for download in (result or {}).get("requested_downloads") or []:
            filepath = download.get("filepath")
            if filepath and Path(filepath).suffix.lower() == extension and Path(filepath).is_file():
                return Path(filepath)
        fallback = temp_dir / f"{video_id}{extension}"
        if fallback.is_file():
            return fallback
        raise AppError(ErrorKind.CORRUPT_OUTPUT, f"The {extension.lstrip('.').upper()} file was not created.")

    # -- main entry point --

    def run(self) -> JobResult:
        from yt_dlp import YoutubeDL

        control = self.control
        options = self.options
        control.check()
        self._require_tools()
        # Absolute path: yt-dlp resolves a relative temp path against the home path.
        dest = Path(os.path.abspath(options.dest_dir))
        check_writable(dest)

        if options.skip_existing and self.history is not None and self.video_id:
            previous = self.history.find_completed(self.video_id, dest)
            if previous is not None:
                return JobResult(
                    status=Status.SKIPPED,
                    path=previous.file_path,
                    title=previous.title or self.video_id,
                    duration=previous.duration,
                    bitrate=previous.bitrate,
                    size=previous.file_size,
                    message=f"Already downloaded: {Path(previous.file_path).name}",
                )

        self.listener.status(Status.FETCHING)
        temp_dir = ensure_temp_dir(dest)
        cleanup_temp_files(dest, self.video_id, keep_partial=True)
        video_id = self.video_id or "unknown"
        try:
            with YoutubeDL(self._params(temp_dir, video_id)) as ydl:
                info = self._validate(ydl.extract_info(self.url, download=False))
                control.check()
                video_id = info.get("id") or video_id
                title = info.get("title") or video_id
                duration = info.get("duration")
                self.listener.info(title, duration)

                tags = guess_tags(info)
                source_abr = info.get("abr") or info.get("tbr")
                kbps = target_bitrate(options.quality, source_abr)
                self._kbps = kbps
                check_disk_space(dest, estimate_required_space(duration, source_abr, kbps))

                extension = options.extension
                stem = fit_stem(file_stem_for(info, tags, options.filename_template), dest, extension)
                same_check = (lambda p: self._is_same_video(p, video_id)) if options.skip_existing else None
                reserved, existing = self.names.reserve(dest, stem, extension, same_check)
                if existing is not None:
                    return JobResult(
                        status=Status.SKIPPED,
                        path=str(existing),
                        title=title,
                        artist=tags.artist,
                        duration=duration,
                        size=existing.stat().st_size,
                        message=f"Already in folder: {existing.name}",
                    )
                try:
                    if options.embed_metadata:
                        self._apply_tags(info, tags)
                    self._add_postprocessors(ydl, kbps)
                    self.listener.status(Status.DOWNLOADING)
                    result = ydl.process_ie_result(info, download=True)
                    control.check()
                    produced = self._find_output(result, temp_dir, video_id, extension)
                    self.listener.status(Status.CONVERTING, "Verifying file")
                    codecs = ("mp3",) if options.convert_mp3 else ("aac",)
                    probe = verify_audio(produced, self.tools.ffprobe, duration, self.tools.ffmpeg, codecs)
                    control.check()
                    final = self.names.commit(produced, reserved)
                finally:
                    self.names.release(reserved)
        except UserCancelled:
            if not control.keep_partial:
                cleanup_temp_files(dest, video_id)
            raise

        cleanup_temp_files(dest, video_id)
        bitrate = round(probe.bitrate / 1000) if probe.bitrate else kbps
        return JobResult(
            status=Status.DONE,
            path=str(final),
            title=title,
            artist=tags.artist,
            duration=probe.duration or duration,
            bitrate=bitrate,
            size=final.stat().st_size,
            message=f"Saved as {final.name}",
        )


class PlaylistJob:
    """Expand a playlist link into its video links (no download)."""

    def __init__(self, url: str, tools: Toolset, control: JobControl, listener: JobListener):
        self.url = url
        self.tools = tools
        self.control = control
        self.listener = listener

    def run(self) -> PlaylistResult:
        from yt_dlp import YoutubeDL

        self.control.check()
        self.listener.status(Status.RESOLVING)
        params = base_params(self.tools, _YdlLogger("playlist"))
        params.update({"extract_flat": "in_playlist", "skip_download": True, "lazy_playlist": False})
        with YoutubeDL(params) as ydl:
            info = ydl.extract_info(self.url, download=False)
        self.control.check()
        entries: list[PlaylistEntry] = []
        seen: set[str] = set()
        for entry in (info or {}).get("entries") or []:
            if not entry:
                continue
            video_id = entry.get("id")
            if not video_id or not _VIDEO_ID_RE.match(video_id) or video_id in seen:
                continue
            seen.add(video_id)
            entries.append(PlaylistEntry(url=video_url(video_id), video_id=video_id, title=entry.get("title") or ""))
        if not entries:
            raise AppError(ErrorKind.UNAVAILABLE, "The playlist is empty, private or unavailable.")
        return PlaylistResult(title=(info or {}).get("title") or "Playlist", entries=entries)
