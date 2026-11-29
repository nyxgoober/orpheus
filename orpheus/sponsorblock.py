"""SponsorBlock lookup and ffmpeg filter generation.

Only YouTube videos have SponsorBlock data. Segments are cut at decode time with
an ``atrim``/``concat`` filter, so playback never needs to seek or re-resolve the
stream URL mid-song.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional, Sequence
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .config import SPONSORBLOCK_CATEGORIES
from .models import Segment

log = logging.getLogger("orpheus")

API_URL = "https://api.sponsor.ajay.app/api/skipSegments"
MIN_SEGMENT = 0.5  # ignore sub-half-second noise


def parse_segments(data: object, duration: Optional[float] = None) -> list[Segment]:
    """Validate, clamp and merge SponsorBlock API results."""
    if not isinstance(data, list):
        return []

    segments: list[Segment] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        # "mute" and "poi"/"chapter" segments are not skippable ranges.
        if item.get("actionType", "skip") != "skip":
            continue
        pair = item.get("segment")
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        try:
            start, end = float(pair[0]), float(pair[1])
        except (TypeError, ValueError):
            continue
        start = max(0.0, start)
        if duration:
            end = min(end, float(duration))
        if end - start < MIN_SEGMENT:
            continue
        segments.append(Segment(start, end, str(item.get("category", "unknown"))))

    segments.sort(key=lambda s: s.start)
    merged: list[Segment] = []
    for seg in segments:
        if merged and seg.start <= merged[-1].end + 0.1:
            last = merged[-1]
            merged[-1] = Segment(last.start, max(last.end, seg.end), last.category)
        else:
            merged.append(seg)
    return merged


def _fetch_sync(
    video_id: str,
    categories: Sequence[str] | None,
    duration: Optional[float],
    timeout: float = 4.0,
) -> list[Segment]:
    cats = list(categories) if categories else list(SPONSORBLOCK_CATEGORIES)
    query = urlencode([("videoID", video_id), *[("category", c) for c in cats]])
    request = Request(
        f"{API_URL}?{query}",
        headers={"User-Agent": "Orpheus/2.0 (discord.py music bot)"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except Exception as exc:  # API down, 404 (no segments), timeout, bad JSON...
        log.debug("SponsorBlock lookup failed for %s: %s", video_id, exc)
        return []
    return parse_segments(data, duration)


async def fetch_segments(
    video_id: Optional[str],
    duration: Optional[float] = None,
    categories: Sequence[str] | None = None,
) -> list[Segment]:
    if not video_id:
        return []
    return await asyncio.to_thread(_fetch_sync, video_id, categories, duration)


def build_trim_filter(
    segments: Sequence[Segment], duration: Optional[float] = None
) -> tuple[str | None, int]:
    """Build an ffmpeg filter that concatenates everything *outside* segments.

    Returns ``(filter_complex, count)``. ``filter_complex`` is ``None`` when
    there is nothing useful to cut.
    """
    if not segments:
        return None, 0

    kept: list[tuple[float, Optional[float]]] = []
    cursor = 0.0
    for seg in segments:
        start = max(0.0, seg.start)
        end = seg.end
        if duration:
            end = min(end, float(duration))
        if end <= start:
            continue
        if start > cursor + MIN_SEGMENT:
            kept.append((cursor, start))
        cursor = max(cursor, end)
    if duration is None or cursor < float(duration) - MIN_SEGMENT:
        kept.append((cursor, float(duration) if duration else None))

    # A single "keep everything" range means no filter is needed.
    if len(kept) == 1 and kept[0][0] <= 0.01 and kept[0][1] is None:
        return None, 0
    if not kept:
        return None, 0

    parts: list[str] = []
    labels: list[str] = []
    for i, (start, end) in enumerate(kept):
        if start <= 0.01 and end is not None:
            trim = f"atrim=end={end:.3f}"
        elif end is None:
            trim = f"atrim=start={start:.3f}"
        else:
            trim = f"atrim=start={start:.3f}:end={end:.3f}"
        parts.append(f"[0:a]{trim},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[a{i}]")
    parts.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]")
    return ";".join(parts), len(segments)
