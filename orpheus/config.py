"""Global configuration, loaded from the project's ``config.yml``.

Per-server data (DJ roles, blacklists, SponsorBlock toggle) lives in SQLite;
see :mod:`orpheus.database`. No environment variables are used.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import discord
import yaml

log = logging.getLogger("orpheus.config")

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yml"

DEFAULTS: dict[str, Any] = {
    "discord_token": None,
    "dev_guild_id": None,
    "ffmpeg_path": None,
    "idle_timeout": 300,
    "max_playlist_items": 50,
    "default_volume": 0.5,
    "sponsorblock_enabled": True,
    "sponsorblock_categories": ["music_offtopic", "sponsor"],
    "admin_ids": [],
    "admin_id": None,          # legacy single-ID key, normalised into admin_ids
    "code_expiry_days": 7,
    "unauthorized_leave_hours": 0,
    # Channels allowed as sources even though they are not the artist/label.
    # Values are handles; '@' and punctuation are ignored when matching.
    "allowed_unofficial_channels": ["JXSBPOFFICIAL"],
}


def _as_bool(value: Any, default: bool, key: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    log.warning("%s must be a boolean; using %s", key, default)
    return default


def _as_number(value: Any, default: Any, key: str, cast):
    try:
        if isinstance(value, bool):
            raise ValueError(value)
        return cast(value)
    except (TypeError, ValueError):
        log.warning("%s must be a number; using %s", key, default)
        return default


def _load() -> dict[str, Any]:
    raw: Any = {}
    if CONFIG_PATH.is_file():
        try:
            with CONFIG_PATH.open(encoding="utf-8") as file:
                raw = yaml.safe_load(file)
        except (OSError, yaml.YAMLError) as exc:
            log.warning("Could not read config.yml (%s); using defaults", exc)
            raw = {}
    if not isinstance(raw, dict):
        log.warning("config.yml must contain a mapping; using defaults")
        raw = {}

    data = {**DEFAULTS, **raw}
    data["idle_timeout"] = max(
        0, _as_number(data.get("idle_timeout", 300), 300, "idle_timeout", int)
    )
    data["max_playlist_items"] = max(
        1,
        _as_number(
            data.get("max_playlist_items", 50), 50, "max_playlist_items", int
        ),
    )
    data["default_volume"] = min(
        1.0,
        max(0.0, _as_number(data.get("default_volume", 0.5), 0.5, "default_volume", float)),
    )
    data["sponsorblock_enabled"] = _as_bool(
        data.get("sponsorblock_enabled", True), True, "sponsorblock_enabled"
    )
    cats = data.get("sponsorblock_categories") or []
    if isinstance(cats, str):
        cats = [c.strip() for c in cats.split(",") if c.strip()]
    if not isinstance(cats, (list, tuple)):
        log.warning("sponsorblock_categories must be a list; using defaults")
        cats = DEFAULTS["sponsorblock_categories"]
    data["sponsorblock_categories"] = [str(c).strip() for c in cats if str(c).strip()]
    return data


DATA: dict[str, Any] = _load()


def _parse_admin_ids(data: dict[str, Any]) -> tuple[int, ...]:
    raw = data.get("admin_ids") or []
    if isinstance(raw, (int, str)):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        log.warning("admin_ids must be a list of IDs; admin commands are disabled")
        return ()
    entries = list(raw)
    legacy = data.get("admin_id")
    if legacy is not None:
        entries.append(legacy)  # old single-ID key is still accepted

    ids: list[int] = []
    for entry in entries:
        try:
            if isinstance(entry, bool):  # True must not become admin ID 1
                raise ValueError(entry)
            ids.append(int(entry))
        except (TypeError, ValueError):
            log.warning("Invalid admin ID %r; admin commands are disabled", entry)
            return ()
    if not ids:
        log.warning("No admin IDs configured; admin commands are disabled")
        return ()
    return tuple(dict.fromkeys(ids))


ADMIN_IDS: tuple[int, ...] = _parse_admin_ids(DATA)


def _parse_handles(key: str) -> tuple[str, ...]:
    raw = DATA.get(key)
    if raw is None:  # tolerate the old uppercase spelling
        raw = DATA.get(key.upper())
    if isinstance(raw, (str, int)):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        log.warning("%s must be a list of channel handles; ignoring it", key)
        return ()
    handles: list[str] = []
    for entry in raw:
        if isinstance(entry, bool) or entry is None:
            log.warning("Invalid handle %r in %s", entry, key)
            continue
        handle = "".join(
            c for c in str(entry).lower().lstrip("@") if c.isalnum() or c in "._"
        )
        if handle:
            handles.append(handle)
        else:
            log.warning("Invalid handle %r in %s", entry, key)
    return tuple(dict.fromkeys(handles))


ALLOWED_UNOFFICIAL_CHANNELS: tuple[str, ...] = _parse_handles(
    "allowed_unofficial_channels"
)


def _positive_number(key: str, default: float) -> float:
    try:
        value = float(DATA.get(key, default))
        return value if value >= 0 else default
    except (TypeError, ValueError):
        return default


CODE_EXPIRY_DAYS: int = int(_positive_number("code_expiry_days", 7))
UNAUTHORIZED_LEAVE_HOURS: float = _positive_number("unauthorized_leave_hours", 0)

# Credentials / deployment
DISCORD_TOKEN: str | None = DATA.get("discord_token")
DEV_GUILD_ID: str | None = (
    str(DATA["dev_guild_id"]) if DATA.get("dev_guild_id") else None
)
if DEV_GUILD_ID is not None and not DEV_GUILD_ID.isdigit():
    log.warning("dev_guild_id must be numeric; ignoring it")
    DEV_GUILD_ID = None

# Playback
FFMPEG_PATH: str | None = DATA.get("ffmpeg_path")
IDLE_TIMEOUT: int = DATA["idle_timeout"]
MAX_PLAYLIST_ITEMS: int = DATA["max_playlist_items"]
DEFAULT_VOLUME: float = DATA["default_volume"]

# SponsorBlock global defaults (per-server toggle is in SQLite)
SPONSORBLOCK_ENABLED: bool = DATA["sponsorblock_enabled"]
SPONSORBLOCK_CATEGORIES: tuple[str, ...] = tuple(DATA["sponsorblock_categories"])

# Components V2 container accent (the green bar in the Now Playing card)
ACCENT_COLOR: discord.Color = discord.Color.from_rgb(38, 204, 143)
