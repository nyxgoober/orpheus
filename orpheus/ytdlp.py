"""yt-dlp helpers. Blocking network calls are pushed to worker threads."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import yt_dlp

from .config import ALLOWED_UNOFFICIAL_CHANNELS, MAX_PLAYLIST_ITEMS
from .models import ResolvedStream, Track
from .sponsorblock import fetch_segments

URL_RE = re.compile(r"^https?://", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Search ranking - tune these weights/terms here.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RankingConfig:
    search_count: int = 10          # results fetched per query
    max_results: int = 10           # results returned after ranking
    topic_boost: float = 50.0       # channel ends with " - Topic"
    official_audio_boost: float = 25.0
    audio_boost: float = 10.0
    lyric_video_boost: float = 8.0
    verified_boost: float = 4.0     # recognised label / distributor channels
    artist_match_boost: float = 20.0
    channel_mismatch_penalty: float = 40.0
    unofficial_allow_penalty: float = 8.0  # allowed aggregator: still below real artist
    title_mismatch_penalty: float = 15.0
    penalty_per_term: float = 12.0

    # Generic "Official" is NOT trusted - anyone can put it in a channel name.
    trusted_channels: tuple[str, ...] = (
        "hybe labels", "hybe", "belift lab", "source music", "bighit music",
        "big hit music", "jyp entertainment", "sm entertainment",
        "yg entertainment", "starship entertainment", "cube entertainment",
        "ador", "pile", "illit", "bts", "blackpink", "ive", "newjeans",
        "le sserafim", "txt", "enhypen", "vevo", "t series", "tseries",
        "warner music", "universal music", "sony music", "columbia records",
        "capitol records", "atlantic records", "interscope records",
        "republic records", "island records", "emi records",
    )
    query_stopwords: tuple[str, ...] = (
        "official", "audio", "music", "video", "lyric", "lyrics", "song",
        "full", "hd", "hq", "ver", "version", "the", "a", "an", "by",
    )

    # If any of these appear as whole words, the user clearly wants that version:
    # run their query as-is, with no appended words and no version penalties.
    version_terms: tuple[str, ...] = (
        "cover", "nightcore", "sped up", "speed up", "slowed", "reverb",
        "remix", "live", "acoustic", "karaoke", "instrumental", "8d",
        "mv", "m/v", "music video", "reaction", "lyrics", "lyric",
        "bass boosted", "1 hour",
    )
    # Penalised per term, but never for a term the user asked for.
    penalty_terms: tuple[str, ...] = (
        "m/v", "mv", "official music video", "live", "cover", "remix",
        "sped up", "speed up", "slowed", "reverb", "nightmare", "karaoke",
        "instrumental", "reaction", "8d",
    )
    audio_terms: tuple[str, ...] = ("official audio", "audio", "lyric video")
    verified_terms: tuple[str, ...] = ("vevo", "records", "entertainment", "labels")


RANKING = RankingConfig()


@dataclass(frozen=True)
class QueryIntent:
    artist: str
    tokens: tuple[str, ...]
    normalised: str


def _query_intent(query: str) -> QueryIntent:
    """Pull the artist out of 'Song by Artist' / 'Artist - Song' queries."""
    artist_raw = ""
    song_raw = query
    match = re.search(r"\s+by\s+(.+)$", query, re.IGNORECASE)
    if match:
        artist_raw, song_raw = match.group(1), query[: match.start()]
    elif " - " in query:
        artist_raw, song_raw = query.split(" - ", 1)

    artist = _normalise(artist_raw)
    tokens = tuple(
        dict.fromkeys(
            t
            for part in (song_raw, artist_raw)
            for t in _normalise(part).split()
            if t and t not in RANKING.query_stopwords
        )
    )
    return QueryIntent(artist=artist, tokens=tokens, normalised=_normalise(query))


# Fast, shallow lookup used when queueing (playlist entries are not fully resolved).
SEARCH_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    "extract_flat": "in_playlist",  # no per-video metadata/page fetch for search results
    "playlistend": MAX_PLAYLIST_ITEMS,
    "noplaylist": False,
    "writethumbnail": False,       # never fetch/write images or files
    "writeinfojson": False,
    "writesubtitles": False,
    "cachedir": False,
}

# Full resolution, done right before playback because stream URLs expire.
# We only need the stream URL + headers - never download video/audio here.
# `extract_info(..., download=False)` is the actual guarantee; these flags
# additionally disable every optional file/cache fetch.
RESOLVE_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    "noplaylist": True,
    "writethumbnail": False,
    "writeinfojson": False,
    "writesubtitles": False,
    "cachedir": False,
}


def is_url(query: str) -> bool:
    return bool(URL_RE.match(query.strip()))


def _normalise(text: str) -> str:
    """Lowercase and fold punctuation/hyphens/slashes so 'm/v' == 'M-V'."""
    text = str(text or "").lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _has_term(haystack: str, term: str) -> bool:
    needle = _normalise(term)
    if not needle:
        return False
    return re.search(rf"\b{re.escape(needle)}\b", haystack) is not None


def _normalise_handle(value: str | None) -> str:
    """Normalise a real handle: '@JXS_BP.Official' -> 'jxs_bp.official'."""
    return "".join(
        c for c in str(value or "").lower().lstrip("@") if c.isalnum() or c in "._"
    )


def _handle_from_entry(entry: dict) -> str | None:
    """Prefer yt-dlp's true handle fields; fall back to an /@handle URL."""
    for key in ("uploader_id", "channel_handle", "uploader_handle"):
        value = entry.get(key)
        if value:
            handle = _normalise_handle(value)
            if handle and not handle.startswith("uc"):
                return handle
    for key in ("uploader_url", "channel_url"):
        url = str(entry.get(key) or "")
        if "/@" in url:
            handle = _normalise_handle(url.split("/@", 1)[1].split("/")[0].split("?")[0])
            if handle:
                return handle
    return None


def _allowed_unofficial(handle: str | None) -> bool:
    normalised = _normalise_handle(handle)
    return bool(normalised) and any(
        normalised == _normalise_handle(name) for name in ALLOWED_UNOFFICIAL_CHANNELS
    )


def version_intent(query: str) -> tuple[str, ...]:
    """Whole-word version terms present in the user's query."""
    normalised = _normalise(query)
    return tuple(term for term in RANKING.version_terms if _has_term(normalised, term))


def _thumbnail_of(info: dict) -> str | None:
    thumb = info.get("thumbnail")
    if isinstance(thumb, dict):
        thumb = thumb.get("url")
    if not thumb:
        thumbs = info.get("thumbnails") or []
        if thumbs:
            thumb = thumbs[-1].get("url")
    return thumb if isinstance(thumb, str) and thumb.startswith(("http://", "https://")) else None


def _track_from_entry(entry: dict, rank: int) -> Track | None:
    if not entry:
        return None
    url = entry.get("webpage_url") or entry.get("url")
    if not url:
        return None
    return Track(
        title=entry.get("title") or url.rsplit("/", 1)[-1],
        url=url,
        duration=entry.get("duration"),
        artist=entry.get("channel") or entry.get("uploader"),
        thumbnail=_thumbnail_of(entry),
        video_id=entry.get("id"),
        channel_handle=_handle_from_entry(entry),
        view_count=int(entry.get("view_count") or 0),
        search_rank=rank,
    )


def _entries_to_tracks(entries: list[dict]) -> list[Track]:
    tracks: list[Track] = []
    for rank, entry in enumerate(entries):
        track = _track_from_entry(entry, rank)
        if track:
            tracks.append(track)
    return tracks


def _fetch_sync(query: str) -> list[Track]:
    """Direct links/playlists: no search ranking, keep every entry."""
    with yt_dlp.YoutubeDL(SEARCH_OPTS) as ydl:
        info = ydl.extract_info(query, download=False)
    if info is None:
        return []
    entries = list(info["entries"]) if info.get("_type") == "playlist" else [info]
    return _entries_to_tracks(entries)


def _search_sync(query: str) -> list[Track]:
    count = RANKING.search_count
    opts = {**SEARCH_OPTS, "playlistend": count}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{count}:{query}", download=False)
    if info is None:
        return []
    return _entries_to_tracks(list(info.get("entries") or []))


def _deduplicate(tracks: list[Track]) -> list[Track]:
    seen: dict[str, Track] = {}
    for track in tracks:
        key = track.video_id or track.url
        seen.setdefault(key, track)  # first occurrence has the best original rank
    return list(seen.values())


def _score(track: Track, intent: QueryIntent) -> float:
    title = _normalise(track.title)
    channel = _normalise(track.artist or "")
    score = 0.0

    if channel.endswith(" topic"):
        score += RANKING.topic_boost
    if _has_term(title, "official audio"):
        score += RANKING.official_audio_boost
    if _has_term(title, "audio"):
        score += RANKING.audio_boost
    if _has_term(title, "lyric video"):
        score += RANKING.lyric_video_boost
    if any(_has_term(channel, term) for term in RANKING.verified_terms):
        score += RANKING.verified_boost

    # A reupload by an unrelated channel is not an official upload just because
    # it has "Official" in its name. Require an artist/label match instead,
    # except for explicitly allowed aggregator handles.
    channel_match = any(_has_term(channel, token) for token in intent.tokens)
    allowed = _allowed_unofficial(track.channel_handle)
    track.hide_artist = allowed and not channel_match
    if intent.tokens:
        trusted = any(_has_term(channel, name) for name in RANKING.trusted_channels)
        if channel_match:
            score += RANKING.artist_match_boost
        elif not trusted:
            score -= (
                RANKING.unofficial_allow_penalty
                if allowed
                else RANKING.channel_mismatch_penalty
            )
        if not any(_has_term(title, token) for token in intent.tokens):
            score -= RANKING.title_mismatch_penalty

    for term in RANKING.penalty_terms:
        # A term the user asked for (or that is part of the real title) is not a penalty.
        if _has_term(title, term) and not _has_term(intent.normalised, term):
            score -= RANKING.penalty_per_term
    return score


def _rank(tracks: list[Track], query: str) -> list[Track]:
    intent = _query_intent(query)
    for track in tracks:
        track.score = _score(track, intent)
    tracks.sort(key=lambda t: (-t.score, t.search_rank, -t.view_count))
    return tracks[: RANKING.max_results]


async def fetch_tracks(query: str) -> list[Track]:
    """Search terms are ranked; links/playlists are returned as-is."""
    query = query.strip()
    if not query:
        return []
    if is_url(query):
        return await asyncio.to_thread(_fetch_sync, query)

    if version_intent(query):  # explicit version request: search exactly this
        return await asyncio.to_thread(_search_sync, query)

    queries = (query, f"{query} official audio", f"{query} audio")
    groups = await asyncio.gather(
        *(asyncio.to_thread(_search_sync, item) for item in queries)
    )
    merged = _deduplicate([track for group in groups for track in group])
    return _rank(merged, query)


def _resolve_sync(url: str) -> ResolvedStream:
    with yt_dlp.YoutubeDL(RESOLVE_OPTS) as ydl:
        info = ydl.extract_info(url, download=False)
    if info is None:
        raise ValueError("yt-dlp returned no information for that URL")
    if info.get("entries"):
        info = next((e for e in info["entries"] if e), info)

    stream_url = info.get("url")
    if not stream_url and info.get("requested_formats"):
        stream_url = info["requested_formats"][0].get("url")
    if not stream_url:
        raise ValueError("yt-dlp returned no playable stream URL")

    # SponsorBlock is keyed by YouTube video ID; other sites have no segments.
    video_id = info.get("id")
    page = str(info.get("webpage_url") or url).lower()
    if not (isinstance(video_id, str) and len(video_id) == 11 and "youtube" in page):
        video_id = None

    return ResolvedStream(
        url=stream_url,
        headers=info.get("http_headers") or {},
        duration=info.get("duration"),
        artist=info.get("channel") or info.get("uploader"),
        thumbnail=_thumbnail_of(info),
        video_id=video_id,
    )


async def resolve_stream(
    track: Track, *, sponsorblock_enabled: bool = True
) -> ResolvedStream:
    resolved = await asyncio.to_thread(_resolve_sync, track.url)
    if sponsorblock_enabled and resolved.video_id:
        resolved.segments = await fetch_segments(resolved.video_id, resolved.duration)
    return resolved


def fmt_duration(seconds: float | None) -> str:
    if not seconds:
        return "live/unknown"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
