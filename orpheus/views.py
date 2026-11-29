"""Components V2 layouts (discord.py >= 2.6).

These are ``LayoutView`` instances, sent with ``view=...`` and *no* content or
embeds. Discord sets the IS_COMPONENTS_V2 message flag automatically, which is
what enables the bordered container, headings, sections and thumbnails.
"""

from __future__ import annotations

from typing import Optional, Sequence

import discord

from .config import ACCENT_COLOR
from .models import Track
from .strings import t
from .ytdlp import fmt_duration

MAX_TEXT = 3900  # leave headroom under the 4000-char Components V2 text budget


def _escape(text: str, limit: int = 300) -> str:
    """Escape user/metadata-supplied markdown so titles render literally."""
    return discord.utils.escape_markdown(text)[:limit]


def _add_heading(container: discord.ui.Container, title: str) -> None:
    """Big heading plus the spacing separator used on every card."""
    container.add_item(discord.ui.TextDisplay(f"## {_escape(title)}"))
    container.add_item(
        discord.ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small)
    )


class NowPlayingView(discord.ui.LayoutView):
    """Card matching the reference design: heading, track info, side thumbnail."""

    def __init__(
        self,
        track: Track,
        *,
        loop_mode: str = "off",
        segments_removed: int = 0,
        locale: str = "en",
    ) -> None:
        super().__init__(timeout=None)  # informational view; no interactions to time out

        container = discord.ui.Container(accent_colour=ACCENT_COLOR)
        _add_heading(container, t("now_playing.title", locale=locale))

        lines = [f"**{_escape(track.title)}**"]
        if track.artist and not track.hide_artist:
            lines.append(_escape(track.artist))
        lines.append(fmt_duration(track.duration))
        if segments_removed:
            lines.append(
                f"-# {t('now_playing.sponsorblock', locale=locale, count=segments_removed)}"
            )
        if loop_mode != "off":
            lines.append(f"-# {t('now_playing.loop', locale=locale, mode=loop_mode)}")

        body = "\n".join(lines)[:MAX_TEXT]
        thumbnail = track.thumbnail
        if thumbnail and thumbnail.startswith(("http://", "https://")):
            container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(body),
                    accessory=discord.ui.Thumbnail(thumbnail, description=_escape(track.title, 256)),
                )
            )
        else:
            container.add_item(discord.ui.TextDisplay(body))

        self.add_item(container)


class QueueView(discord.ui.LayoutView):
    """The same card style for /queue."""

    def __init__(
        self,
        *,
        current: Optional[Track],
        upcoming: list[Track],
        loop_mode: str,
        volume: float,
        locale: str = "en",
    ) -> None:
        super().__init__(timeout=None)

        container = discord.ui.Container(accent_colour=ACCENT_COLOR)
        _add_heading(container, t("queue.title", locale=locale))

        lines: list[str] = []
        if current:
            lines.append(
                t(
                    "queue.now",
                    locale=locale,
                    title=_escape(current.title),
                    duration=fmt_duration(current.duration),
                )
            )
        for i, track in enumerate(upcoming[:10], start=1):
            lines.append(
                t(
                    "queue.entry",
                    locale=locale,
                    index=i,
                    title=_escape(track.title),
                    duration=fmt_duration(track.duration),
                )
            )
        if len(upcoming) > 10:
            lines.append(t("queue.more", locale=locale, count=len(upcoming) - 10))

        container.add_item(discord.ui.TextDisplay("\n".join(lines)[:MAX_TEXT]))
        container.add_item(
            discord.ui.TextDisplay(
                f"-# {t('queue.footer', locale=locale, loop=loop_mode, volume=int(volume * 100))}"
            )
        )
        self.add_item(container)


class StatusView(discord.ui.LayoutView):
    """Generic card used for every command response (status, errors, votes...)."""

    def __init__(
        self,
        title: str,
        message: str,
        *,
        footer: Optional[str] = None,
        escape: bool = True,
        locale: str = "en",
    ) -> None:
        super().__init__(timeout=None)

        container = discord.ui.Container(accent_colour=ACCENT_COLOR)
        _add_heading(container, title)
        # Command-generated cards can opt out of escaping their own markup.
        container.add_item(
            discord.ui.TextDisplay(
                _escape(message, MAX_TEXT) if escape else message[:MAX_TEXT]
            )
        )
        if footer:
            container.add_item(discord.ui.TextDisplay(f"-# {_escape(footer)}"))
        self.add_item(container)


def _chunk_lines(lines: list[str], limit: int) -> list[str]:
    """Group lines into TextDisplays without exceeding the character budget."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        # +1 accounts for the joining newline.
        if current and size + len(line) + 1 > limit:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


class HelpView(discord.ui.LayoutView):
    """Command list in the same Components V2 card style as /nowplaying.

    Entries come from the bot's command tree; nothing about individual commands
    is hardcoded here.
    """

    def __init__(
        self,
        entries: Sequence[tuple[str, str]],
        *,
        title: str | None = None,
        footer: Optional[str] = None,
        locale: str = "en",
    ) -> None:
        super().__init__(timeout=None)
        title = title or t("help.title", locale=locale)

        header = f"## {_escape(title)}"
        footer_line = f"-# {_escape(footer)}" if footer else None
        budget = MAX_TEXT - len(header) - len(footer_line or "") - 1

        lines = [f"`{_escape(usage)}` — {_escape(description)}" for usage, description in entries]
        container = discord.ui.Container(accent_colour=ACCENT_COLOR)
        _add_heading(container, title)
        for chunk in _chunk_lines(lines, budget):
            container.add_item(discord.ui.TextDisplay(chunk))
        if footer_line:
            container.add_item(discord.ui.TextDisplay(footer_line))
        self.add_item(container)
