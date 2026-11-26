"""Data model of the download queue."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

from .errors import ErrorKind
from .urls import LinkKind


class Status(str, Enum):
    QUEUED = "Queued"
    RESOLVING = "Reading playlist"
    FETCHING = "Fetching info"
    DOWNLOADING = "Downloading"
    CONVERTING = "Converting"
    PAUSED = "Paused"
    CANCELLING = "Cancelling"
    RETRYING = "Retrying"
    WAITING_NETWORK = "Waiting for network"
    DONE = "Done"
    SKIPPED = "Skipped"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


#: A worker thread is currently busy with the item.
ACTIVE_STATUSES = frozenset(
    {Status.RESOLVING, Status.FETCHING, Status.DOWNLOADING, Status.CONVERTING, Status.PAUSED, Status.CANCELLING}
)
#: Waiting to be (re)started.
PENDING_STATUSES = frozenset({Status.QUEUED, Status.RETRYING, Status.WAITING_NETWORK})
#: Finished, successfully or not.
FINAL_STATUSES = frozenset({Status.DONE, Status.SKIPPED, Status.FAILED, Status.CANCELLED})
SUCCESS_STATUSES = frozenset({Status.DONE, Status.SKIPPED})


@dataclass
class JobOptions:
    """Per-item download options, captured when the item is queued."""

    dest_dir: str
    quality: str = "auto"
    filename_template: str = "title"
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    square_thumbnail: bool = True
    skip_existing: bool = True
    #: False keeps the original audio (AAC in .m4a) without re-encoding.
    convert_mp3: bool = True

    @property
    def extension(self) -> str:
        return ".mp3" if self.convert_mp3 else ".m4a"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict) -> JobOptions:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class DownloadItem:
    id: int
    url: str
    kind: LinkKind
    options: JobOptions | None = None
    key: str | None = None
    video_id: str | None = None
    title: str = ""
    status: Status = Status.QUEUED
    progress: float = 0.0
    speed: float | None = None
    eta: float | None = None
    message: str = ""
    error_kind: ErrorKind | None = None
    retryable: bool = True
    attempts: int = 0
    output_path: str | None = None
    bitrate: int | None = None
    duration: float | None = None
    added_at: float = field(default_factory=time.time)
    # Book-keeping used by the queue manager (not shown, not persisted).
    retry_token: int = 0
    offline_wait: bool = False
    last_error: object = None

    @property
    def display_title(self) -> str:
        return self.title or self.url

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def is_pending(self) -> bool:
        return self.status in PENDING_STATUSES

    @property
    def is_final(self) -> bool:
        return self.status in FINAL_STATUSES

    @property
    def can_retry(self) -> bool:
        return self.status in (Status.FAILED, Status.CANCELLED) and self.retryable

    def reset_progress(self) -> None:
        self.progress = 0.0
        self.speed = None
        self.eta = None


@dataclass
class QueueStats:
    total: int = 0
    completed: int = 0
    skipped: int = 0
    failed: int = 0
    cancelled: int = 0
    pending: int = 0
    active: int = 0
    #: Overall progress between 0 and 1.
    progress: float = 0.0

    @property
    def finished(self) -> int:
        return self.completed + self.failed + self.cancelled
