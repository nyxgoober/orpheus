"""Per-guild audio player: queue, playback, idle handling and card announcements."""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections import deque
from typing import Optional

import discord
from discord.ext import commands

from .config import DEFAULT_VOLUME, IDLE_TIMEOUT, SPONSORBLOCK_ENABLED
from .ffmpeg import FFMPEG_BEFORE, FFMPEG_EXECUTABLE, FFMPEG_OPTIONS
from .models import Track
from .sponsorblock import build_trim_filter
from .strings import locale_for_guild, tr
from .views import NowPlayingView, StatusView
from .ytdlp import resolve_stream

log = logging.getLogger("orpheus")


class GuildPlayer:
    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        self.bot = bot
        self.guild = guild
        self.queue: deque[Track] = deque()
        self.current: Optional[Track] = None
        self.source: Optional[discord.PCMVolumeTransformer] = None
        self.volume = DEFAULT_VOLUME
        self.loop_mode = "off"  # off | track | queue
        self.text_channel: Optional[discord.abc.Messageable] = None
        self.now_playing_message: Optional[discord.Message] = None
        self.joiner_id: Optional[int] = None  # who invited the bot into the current voice channel
        self.stay_connected: bool = False  # /24h: ignore idle and "alone" disconnects
        self.skip_votes: set[int] = set()
        self.session_blacklist: set[int] = set()  # joiner-only, lasts until this player is discarded
        self.sponsorblock_enabled: bool = SPONSORBLOCK_ENABLED
        self._idle_task: Optional[asyncio.Task] = None

    # -- messaging -----------------------------------------------------------
    async def _say(self, **kwargs) -> Optional[discord.Message]:
        if not self.text_channel:
            return None
        try:
            return await self.text_channel.send(**kwargs)
        except discord.HTTPException:
            return None

    async def _announce(self, view: discord.ui.LayoutView) -> None:
        """Remove the previous card, then post a fresh one."""
        if self.now_playing_message is not None:
            try:
                await self.now_playing_message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass  # already gone or not deletable; just post the new card
            self.now_playing_message = None
        self.now_playing_message = await self._say(view=view)

    # -- idle handling -------------------------------------------------------
    def cancel_idle(self) -> None:
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    def start_idle(self) -> None:
        self.cancel_idle()
        if self.stay_connected:
            return
        self._idle_task = asyncio.create_task(self._idle())

    async def _idle(self) -> None:
        if self.stay_connected:
            return
        try:
            await asyncio.sleep(IDLE_TIMEOUT)
        except asyncio.CancelledError:
            return
        vc = self.guild.voice_client
        if not vc:
            return
        alone = all(m.bot for m in vc.channel.members)
        idle = self.current is None and not vc.is_playing() and not vc.is_paused()
        if idle or alone:
            self.queue.clear()
            self.current = None
            await vc.disconnect()

    # -- playback ------------------------------------------------------------
    async def play_next(self) -> None:
        vc: Optional[discord.VoiceClient] = self.guild.voice_client
        if not vc or not vc.is_connected():
            return

        if self.loop_mode == "track" and self.current:
            track = self.current
        else:
            if self.loop_mode == "queue" and self.current:
                self.queue.append(self.current)
            if not self.queue:
                self.current = None
                self.source = None
                self.start_idle()
                return
            track = self.queue.popleft()

        self.current = track
        self.skip_votes.clear()  # a new track starts with a fresh vote
        self.cancel_idle()

        try:
            resolved = await resolve_stream(
                track, sponsorblock_enabled=self.sponsorblock_enabled
            )
        except Exception as exc:  # yt-dlp raises many different error types
            log.warning("Failed to resolve %s: %s", track.url, exc)
            await self._announce(
                StatusView(
                    tr(self.guild.id, "play.error"),
                    tr(self.guild.id, "status.playback_error", title=track.title),
                    locale=locale_for_guild(self.guild.id),
                )
            )
            self.current = None
            if self.loop_mode == "track":
                self.loop_mode = "off"
            return await self.play_next()

        # Enrich the queued track with full metadata for the Components V2 card.
        track.duration = resolved.duration or track.duration
        track.artist = resolved.artist or track.artist
        track.thumbnail = resolved.thumbnail or track.thumbnail

        before = FFMPEG_BEFORE
        if resolved.headers:
            header_blob = "".join(f"{k}: {v}\r\n" for k, v in resolved.headers.items())
            before += f" -headers {shlex.quote(header_blob)}"

        options = FFMPEG_OPTIONS
        removed = 0
        if resolved.segments:
            trim_filter, removed = build_trim_filter(resolved.segments, resolved.duration)
            if trim_filter:
                options += f" -filter_complex {shlex.quote(trim_filter)} -map [out]"
                log.info(
                    "SponsorBlock: cutting %d segment(s) from %s",
                    removed,
                    track.title,
                )

        audio = discord.FFmpegPCMAudio(
            resolved.url,
            executable=FFMPEG_EXECUTABLE,
            before_options=before,
            options=options,
        )
        self.source = discord.PCMVolumeTransformer(audio, volume=self.volume)

        def _after(error: Optional[Exception]):
            if error:
                log.error("Playback error: %s", error)
            asyncio.run_coroutine_threadsafe(self.play_next(), self.bot.loop)

        try:
            vc.play(self.source, after=_after)
        except discord.ClientException as exc:
            log.error("vc.play failed: %s", exc)
            return

        log.info(
            "Playing %s in %s (volume %d%%)",
            track.title,
            vc.channel.name,
            int(self.volume * 100),
        )
        await self._announce(
            NowPlayingView(
                track,
                loop_mode=self.loop_mode,
                segments_removed=removed,
                locale=locale_for_guild(self.guild.id),
            )
        )

    async def stop(self) -> None:
        self.queue.clear()
        self.skip_votes.clear()
        self.loop_mode = "off"
        vc = self.guild.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()  # triggers `after`, which finds an empty queue and goes idle
        await self._announce(
            StatusView(
                tr(self.guild.id, "status.stopped"),
                tr(self.guild.id, "status.stopped_body"),
                locale=locale_for_guild(self.guild.id),
            )
        )
