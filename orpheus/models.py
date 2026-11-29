"""Data models shared across modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Track:
    """A queued song. The stream URL is resolved lazily at play time."""

    title: str
    url: str  # page URL or direct media URL
    duration: Optional[float] = None
    requester: str = "unknown"
    requester_id: Optional[int] = None
    artist: Optional[str] = None
    thumbnail: Optional[str] = None
    video_id: Optional[str] = None
    channel_handle: Optional[str] = None  # real @handle, e.g. "@JXSBPOFFICIAL"
    view_count: int = 0
    search_rank: int = 0
    score: float = 0.0
    hide_artist: bool = False  # uploader is an allowed aggregator, not the artist


@dataclass(frozen=True)
class Segment:
    """A SponsorBlock range to cut from playback, in seconds."""

    start: float
    end: float
    category: str


@dataclass
class ResolvedStream:
    """Everything discovered when a track is about to be played."""

    url: str
    headers: dict[str, str]
    duration: Optional[float] = None
    artist: Optional[str] = None
    thumbnail: Optional[str] = None
    video_id: Optional[str] = None
    segments: list[Segment] = field(default_factory=list)
