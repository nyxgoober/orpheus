"""Slash commands for music playback."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from collections import deque
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ..config import ADMIN_IDS, CODE_EXPIRY_DAYS, SPONSORBLOCK_ENABLED
from ..database import (
    add_blacklist,
    add_global_blacklist,
    set_guild_locale,
    add_dj_role,
    all_authorizations,
    authorize_guild,
    authorization_info,
    blacklisted_users,
    create_code,
    dj_roles,
    get_guild_sponsorblock,
    is_authorized,
    is_globally_blacklisted,
    redeem_code,
    remove_global_blacklist,
    remove_blacklist,
    revoke_authorization,
    set_guild_sponsorblock,
)
from ..player import GuildPlayer
from ..strings import locale_for_guild, normalise_locale, t, tr
from ..views import HelpView, NowPlayingView, QueueView, StatusView
from ..ytdlp import fetch_tracks, is_url

log = logging.getLogger("orpheus")


def L(key: str) -> app_commands.locale_str:
    """locale_str whose default text is English and whose key drives translation."""
    return app_commands.locale_str(t(key))

# Failed /auth unlock attempts: 5 per 10 minutes, per user and per guild.
AUTH_FAIL_WINDOW = 600
AUTH_FAIL_LIMIT = 5

# Application-command groups. Nested groups need to be registered on the parent.
auth_group = app_commands.Group(name="auth", description=L("cmd.auth.desc"))
grant_group = app_commands.Group(
    name="grant", description=L("cmd.auth.grant"), parent=auth_group
)


class Music(commands.Cog):
    auth = auth_group  # expose the group so the cog registers it

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}
        self.auth_failures: dict[tuple[int, int], list[float]] = {}
        self.auth_guild_failures: dict[int, list[float]] = {}

    def get_player(self, guild: discord.Guild) -> GuildPlayer:
        if guild.id not in self.players:
            player = GuildPlayer(self.bot, guild)
            player.sponsorblock_enabled = get_guild_sponsorblock(
                guild.id, SPONSORBLOCK_ENABLED
            )
            self.players[guild.id] = player
        return self.players[guild.id]

    # Every response (including errors) is a Components V2 card.
    async def _reply(
        self,
        interaction: discord.Interaction,
        title: str,
        message: str,
        *,
        ephemeral: bool = False,
        escape: bool = True,
    ) -> None:
        locale = locale_for_guild(interaction.guild.id if interaction.guild else None)
        await interaction.response.send_message(
            view=StatusView(title, message, escape=escape, locale=locale),
            ephemeral=ephemeral,
        )

    async def _follow(
        self, interaction: discord.Interaction, title: str, message: str, *, escape: bool = True
    ) -> None:
        locale = locale_for_guild(interaction.guild.id if interaction.guild else None)
        await interaction.followup.send(
            view=StatusView(title, message, escape=escape, locale=locale)
        )

    async def _follow_ephemeral(
        self, interaction: discord.Interaction, title: str, message: str, *, escape: bool = True
    ) -> None:
        locale = locale_for_guild(interaction.guild.id if interaction.guild else None)
        await interaction.followup.send(
            view=StatusView(title, message, escape=escape, locale=locale), ephemeral=True
        )

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id in ADMIN_IDS

    async def _deny_admin(self, interaction: discord.Interaction) -> None:
        await self._reply(
            interaction, tr(interaction.guild.id, "common.not_allowed"), tr(interaction.guild.id, "common.restricted"), ephemeral=True
        )

    def _rate_limited(self, guild_id: int, user_id: int) -> bool:
        now = time.monotonic()
        user_key = (guild_id, user_id)
        for store, key in (
            (self.auth_failures, user_key),
            (self.auth_guild_failures, guild_id),
        ):
            attempts = [t for t in store.get(key, []) if now - t < AUTH_FAIL_WINDOW]
            store[key] = attempts
            if len(attempts) >= AUTH_FAIL_LIMIT:
                return True
        return False

    def _record_failure(self, guild_id: int, user_id: int) -> None:
        now = time.monotonic()
        self.auth_failures.setdefault((guild_id, user_id), []).append(now)
        self.auth_guild_failures.setdefault(guild_id, []).append(now)

    async def _control(self, interaction: discord.Interaction) -> Optional[GuildPlayer]:
        """Common check for commands that control an existing session."""
        vc = interaction.guild.voice_client
        if not vc:
            await self._reply(interaction, tr(interaction.guild.id, "common.voice_required"), tr(interaction.guild.id, "common.not_in_voice"), ephemeral=True)
            return None
        voice = interaction.user.voice
        if not voice or voice.channel != vc.channel:
            await self._reply(interaction, tr(interaction.guild.id, "common.voice_required"), tr(interaction.guild.id, "common.join_my_voice"), ephemeral=True)
            return None
        return self.get_player(interaction.guild)

    def _is_dj(self, interaction: discord.Interaction) -> bool:
        """True only for members with a configured DJ role."""
        member = interaction.user
        roles = getattr(member, "roles", []) or []
        return bool(dj_roles(interaction.guild.id) & {role.id for role in roles})

    def _has_bypass(self, interaction: discord.Interaction, player: GuildPlayer) -> bool:
        """DJ roles and whoever invited the bot share bypass permissions."""
        return self._is_dj(interaction) or player.joiner_id == interaction.user.id

    def _can_control_playback(
        self, interaction: discord.Interaction, player: GuildPlayer
    ) -> bool:
        """DJ, inviter, or the requester of the current track."""
        track = player.current
        return self._has_bypass(interaction, player) or bool(
            track and track.requester_id == interaction.user.id
        )

    async def _deny_dj(self, interaction: discord.Interaction) -> None:
        await self._reply(
            interaction,
            tr(interaction.guild.id, "common.dj_only"),
            tr(interaction.guild.id, "common.music_not_allowed"),
            ephemeral=True,
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Block blacklisted users from every command in this cog."""
        command = getattr(interaction, "command", None)
        # These are exempt so someone can un-blacklist themselves.
        if command and command.name in {"blacklist", "globalblacklist"}:
            return True

        user_id = interaction.user.id
        guild_id = interaction.guild.id if interaction.guild else None
        key: str | None = None
        if is_globally_blacklisted(user_id):
            key = "blacklist.global_message"
        elif guild_id is not None:
            if user_id in blacklisted_users(guild_id):
                key = "blacklist.server_message"
            else:
                player = self.players.get(guild_id)
                if player and user_id in player.session_blacklist:
                    key = "blacklist.session_message"
        if key:
            await self._reply(
                interaction,
                tr(guild_id, "auth.blacklisted_title"),
                tr(guild_id, key),
                ephemeral=True,
            )
            return False
        return True

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        guild = member.guild
        vc = guild.voice_client
        if member == self.bot.user and after.channel is None:
            player = self.players.pop(guild.id, None)
            if player:
                player.cancel_idle()
                player.queue.clear()
                player.current = None
            return
        if vc and before.channel == vc.channel and not member.bot:
            if all(m.bot for m in vc.channel.members):
                self.get_player(guild).start_idle()

    # -- /play ---------------------------------------------------------------
    @app_commands.command(name="play", description=L("cmd.play.desc"))
    @app_commands.describe(
        query=L("cmd.play.query")
    )
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, query: str):
        voice = interaction.user.voice
        if not voice or not voice.channel:
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.voice_required"), tr(interaction.guild.id, "common.join_voice"), ephemeral=True
            )

        await interaction.response.defer()
        vc = interaction.guild.voice_client
        if vc and vc.channel != voice.channel and (vc.is_playing() or vc.is_paused()):
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.already_playing"), tr(interaction.guild.id, "play.already_playing_body")
            )

        try:
            tracks = await fetch_tracks(query.strip())
        except Exception as exc:
            log.warning("Lookup failed for %r: %s", query, exc)
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.error"), tr(interaction.guild.id, "play.load_failed", error=str(exc)[:300])
            )
        if not is_url(query.strip()):
            tracks = tracks[:1]  # ranked search: queue only the best match
        if not tracks:
            return await self._follow(interaction, tr(interaction.guild.id, "play.no_results_title"), tr(interaction.guild.id, "play.no_results"))

        joined = False
        try:
            if vc is None:
                vc = await voice.channel.connect(self_deaf=True)
                joined = True
            elif vc.channel != voice.channel:
                await vc.move_to(voice.channel)
                joined = True
        except (discord.ClientException, asyncio.TimeoutError) as exc:
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.connection_error"), tr(interaction.guild.id, "play.join_failed", error=exc)
            )

        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        player.cancel_idle()
        if joined:
            player.joiner_id = interaction.user.id
            player.session_blacklist.clear()

        for t in tracks:
            t.requester = interaction.user.display_name
            t.requester_id = interaction.user.id
        player.queue.extend(tracks)

        if len(tracks) == 1:
            await self._follow(interaction, tr(interaction.guild.id, "play.queued"), tr(interaction.guild.id, "play.queued_one", title=tracks[0].title))
        else:
            await self._follow(interaction, tr(interaction.guild.id, "play.queued"), tr(interaction.guild.id, "play.queued_many", count=len(tracks)))

        if player.current is None:
            await player.play_next()

    # -- /playnow -------------------------------------------------------------
    @app_commands.command(
        name="playnow", description=L("cmd.playnow.desc")
    )
    @app_commands.describe(query=L("cmd.playnow.query"))
    @app_commands.guild_only()
    async def playnow(self, interaction: discord.Interaction, query: str):
        voice = interaction.user.voice
        if not voice or not voice.channel:
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.voice_required"), tr(interaction.guild.id, "common.join_voice"), ephemeral=True
            )
        if not self._has_bypass(interaction, self.get_player(interaction.guild)):
            return await self._deny_dj(interaction)

        await interaction.response.defer()
        vc = interaction.guild.voice_client
        if vc and vc.channel != voice.channel and (vc.is_playing() or vc.is_paused()):
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.already_playing"), tr(interaction.guild.id, "play.already_playing_body")
            )

        try:
            tracks = await fetch_tracks(query.strip())
        except Exception as exc:
            log.warning("Playnow lookup failed for %r: %s", query, exc)
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.error"), tr(interaction.guild.id, "play.load_failed", error=str(exc)[:300])
            )
        if not is_url(query.strip()):
            tracks = tracks[:1]  # ranked search: queue only the best match
        if not tracks:
            return await self._follow(interaction, tr(interaction.guild.id, "play.no_results_title"), tr(interaction.guild.id, "play.no_results"))

        joined = False
        try:
            if vc is None:
                vc = await voice.channel.connect(self_deaf=True)
                joined = True
            elif vc.channel != voice.channel:
                await vc.move_to(voice.channel)
                joined = True
        except (discord.ClientException, asyncio.TimeoutError) as exc:
            return await self._follow(
                interaction, tr(interaction.guild.id, "play.connection_error"), tr(interaction.guild.id, "play.join_failed", error=exc)
            )

        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        player.cancel_idle()
        if joined:
            player.joiner_id = interaction.user.id
            player.session_blacklist.clear()

        for track in tracks:
            track.requester = interaction.user.display_name
            track.requester_id = interaction.user.id
        # Keep playlist order while putting these tracks at the front.
        player.queue.extendleft(reversed(tracks))

        if vc.is_playing() or vc.is_paused():
            player.loop_mode = "off"
            vc.stop()  # `after` starts the new front-of-queue track
        else:
            await player.play_next()

        await self._follow(interaction, tr(interaction.guild.id, "play.playing_now_title"), tr(interaction.guild.id, "play.playing_now_body", title=tracks[0].title))

    # -- transport -----------------------------------------------------------
    @app_commands.command(name="skip", description=L("cmd.skip.desc"))
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        vc = interaction.guild.voice_client
        if not player.current:
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.nothing_playing_title"), tr(interaction.guild.id, "common.nothing_playing"), ephemeral=True
            )

        track = player.current
        user_id = interaction.user.id

        # DJs, the bot inviter and the requester skip without a vote.
        if self._has_bypass(interaction, player) or user_id == track.requester_id:
            if player.loop_mode == "track":
                player.loop_mode = "off"
            player.skip_votes.clear()
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            else:
                await player.play_next()
            return await self._reply(interaction, tr(interaction.guild.id, "skip.skipped"), tr(interaction.guild.id, "skip.skipped_body"))

        # Everyone else needs 35% of the humans currently in voice.
        eligible = {m.id for m in vc.channel.members if not m.bot}
        votes = (player.skip_votes & eligible) | {user_id}
        required = max(1, math.ceil(0.35 * len(eligible)))

        if len(votes) >= required:
            player.skip_votes.clear()
            if player.loop_mode == "track":
                player.loop_mode = "off"
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            else:
                await player.play_next()
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "skip.by_vote"),
                tr(interaction.guild.id, "skip.by_vote_body", votes=len(votes), required=required),
            )

        player.skip_votes = votes
        await self._reply(
            interaction,
            tr(interaction.guild.id, "skip.vote_title"),
            t(
                "skip.vote_body",
                votes=len(votes),
                required=required,
                remaining=required - len(votes),
            ),
        )

    @app_commands.command(name="pause", description=L("cmd.pause.desc"))
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        if not self._can_control_playback(interaction, player):
            return await self._deny_dj(interaction)
        vc = interaction.guild.voice_client
        if vc.is_playing():
            vc.pause()
            await self._reply(interaction, tr(interaction.guild.id, "pause.title"), tr(interaction.guild.id, "pause.body"))
        else:
            await self._reply(
                interaction, tr(interaction.guild.id, "common.nothing_playing_title"), tr(interaction.guild.id, "common.nothing_playing"), ephemeral=True
            )

    @app_commands.command(name="resume", description=L("cmd.resume.desc"))
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        if not self._can_control_playback(interaction, player):
            return await self._deny_dj(interaction)
        vc = interaction.guild.voice_client
        if vc.is_paused():
            vc.resume()
            await self._reply(interaction, tr(interaction.guild.id, "resume.title"), tr(interaction.guild.id, "resume.body"))
        else:
            await self._reply(
                interaction, tr(interaction.guild.id, "nothing_paused_title"), tr(interaction.guild.id, "nothing_paused"), ephemeral=True
            )

    @app_commands.command(name="stop", description=L("cmd.stop.desc"))
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        await player.stop()
        await self._reply(interaction, tr(interaction.guild.id, "stop.title"), tr(interaction.guild.id, "stop.body"))

    @app_commands.command(name="leave", description=L("cmd.leave.desc"))
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        await player.stop()
        await interaction.guild.voice_client.disconnect()
        await self._reply(interaction, tr(interaction.guild.id, "leave.title"), tr(interaction.guild.id, "leave.body"))

    @app_commands.command(
        name="24h", description=L("cmd.stay.desc")
    )
    @app_commands.guild_only()
    async def stay(self, interaction: discord.Interaction):
        perms = getattr(interaction.user, "guild_permissions", None)
        if perms is None or not perms.manage_guild:
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "common.permission_denied"),
                tr(interaction.guild.id, "stay.manage_required"),
                ephemeral=True,
            )
        player = await self._control(interaction)
        if not player:
            return
        player.stay_connected = not player.stay_connected
        if player.stay_connected:
            player.cancel_idle()
            message = tr(interaction.guild.id, "stay.enabled")
        else:
            player.start_idle()
            message = tr(interaction.guild.id, "stay.disabled")
        await self._reply(interaction, tr(interaction.guild.id, "stay.title"), message)

    # -- queue management ----------------------------------------------------
    @app_commands.command(name="nowplaying", description=L("cmd.nowplaying.desc"))
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current:
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.nothing_playing_title"), tr(interaction.guild.id, "common.nothing_playing"), ephemeral=True
            )
        await interaction.response.send_message(
            view=NowPlayingView(
                player.current,
                loop_mode=player.loop_mode,
                locale=locale_for_guild(interaction.guild.id),
            )
        )
        # Track this card too, so the next track deletes it instead of leaving
        # a stale "Now Playing" message behind.
        try:
            player.now_playing_message = await interaction.original_response()
        except discord.HTTPException:
            pass

    @app_commands.command(name="queue", description=L("cmd.queue.desc"))
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current and not player.queue:
            return await self._reply(
                interaction, tr(interaction.guild.id, "queue.empty_title"), tr(interaction.guild.id, "queue.empty"), ephemeral=True
            )

        await interaction.response.send_message(
            view=QueueView(
                current=player.current,
                upcoming=list(player.queue),
                loop_mode=player.loop_mode,
                volume=player.volume,
                locale=locale_for_guild(interaction.guild.id),
            )
        )

    @app_commands.command(name="help", description=L("cmd.help.desc"))
    @app_commands.guild_only()
    async def help(self, interaction: discord.Interaction):
        # Build the list from the live command tree, so new cogs/commands show up
        # automatically without touching this command.
        entries: list[tuple[str, str]] = []
        # walk_commands() flattens groups and nested groups; Groups have no
        # `parameters`, so use getattr for safety.
        for command in sorted(
            self.bot.tree.walk_commands(), key=lambda c: c.qualified_name
        ):
            params = " ".join(
                f"<{p.name}>" if p.required else f"[{p.name}]"
                for p in getattr(command, "parameters", ())
            )
            usage = f"/{command.qualified_name}" + (f" {params}" if params else "")
            entries.append((usage, getattr(command, "description", "") or ""))

        await interaction.response.send_message(
            view=HelpView(
                entries,
                footer=tr(interaction.guild.id, "help.footer"),
                locale=locale_for_guild(interaction.guild.id),
            ),
            ephemeral=True,
        )

    @app_commands.command(name="language", description=L("cmd.language.desc"))
    @app_commands.describe(locale=L("cmd.language.locale"))
    @app_commands.choices(
        locale=[
            app_commands.Choice(name="English", value="en"),
            app_commands.Choice(name="ไทย (Thai)", value="th"),
            app_commands.Choice(name="日本語 (Japanese)", value="ja"),
            app_commands.Choice(name="한국어 (Korean)", value="ko"),
            app_commands.Choice(name="Español (Spanish)", value="es"),
        ]
    )
    @app_commands.guild_only()
    async def language(
        self, interaction: discord.Interaction, locale: app_commands.Choice[str]
    ):
        perms = getattr(interaction.user, "guild_permissions", None)
        if not ((perms and perms.manage_guild) or self._is_admin(interaction)):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "common.permission_denied"),
                tr(interaction.guild.id, "language.manage_required"),
                ephemeral=True,
            )
        code = normalise_locale(locale.value)
        set_guild_locale(interaction.guild.id, code)
        await self._reply(
            interaction,
            tr(interaction.guild.id, "language.title"),
            tr(interaction.guild.id, "language.body", language=code),
        )

    # -- authorization / administration --------------------------------------
    @auth_group.command(name="unlock", description=L("cmd.auth.unlock"))
    @app_commands.describe(code=L("cmd.auth.unlock.code"))
    @app_commands.guild_only()
    async def auth_unlock(self, interaction: discord.Interaction, code: str):
        perms = getattr(interaction.user, "guild_permissions", None)
        if perms is None or not perms.manage_guild:
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "common.permission_denied"),
                tr(interaction.guild.id, "auth.manage_required"),
                ephemeral=True,
            )

        guild_id = interaction.guild.id
        if is_authorized(guild_id):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "auth.already_unlocked_title"),
                tr(interaction.guild.id, "auth.already_unlocked"),
                ephemeral=True,
            )
        if self._rate_limited(guild_id, interaction.user.id):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "auth.too_many_title"),
                tr(interaction.guild.id, "auth.too_many_attempts"),
                ephemeral=True,
            )

        code_id = redeem_code(code.strip(), guild_id, interaction.user.id)
        if code_id is None:
            self._record_failure(guild_id, interaction.user.id)
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "auth.unlock_failed_title"),
                tr(interaction.guild.id, "auth.invalid_code"),
                ephemeral=True,
            )
        log.info(
            "AUTH UNLOCK guild=%s by=%s code_id=%s at=%s",
            guild_id,
            interaction.user.id,
            code_id,
            discord.utils.utcnow().isoformat(),
        )
        await self._reply(interaction, tr(interaction.guild.id, "auth.unlocked_title"), tr(interaction.guild.id, "auth.unlocked"), ephemeral=True)

    @grant_group.command(
        name="code", description=L("cmd.auth.grant.code")
    )
    async def auth_grant_code(self, interaction: discord.Interaction):
        if not self._is_admin(interaction):
            return await self._deny_admin(interaction)
        code_id, plaintext = create_code(interaction.user.id, CODE_EXPIRY_DAYS)
        log.info(
            "ADMIN GRANT CODE by=%s code_id=%s at=%s",
            interaction.user.id,
            code_id,
            discord.utils.utcnow().isoformat(),
        )
        await self._reply(
            interaction,
            tr(interaction.guild.id, "auth.code_generated_title"),
            tr(interaction.guild.id, "auth.code_generated", code=plaintext, days=CODE_EXPIRY_DAYS),
            ephemeral=True,
        )

    @grant_group.command(name="server", description=L("cmd.auth.grant.server"))
    @app_commands.describe(guild_id=L("cmd.auth.grant.guild_id"))
    async def auth_grant_server(self, interaction: discord.Interaction, guild_id: str):
        if not self._is_admin(interaction):
            return await self._deny_admin(interaction)
        if not guild_id.strip().isdigit() or int(guild_id.strip()) <= 0:
            return await self._reply(
                interaction, tr(interaction.guild.id, "auth.invalid_id_title"), tr(interaction.guild.id, "auth.invalid_id"), ephemeral=True
            )
        target = int(guild_id.strip())
        guild = self.bot.get_guild(target)
        authorize_guild(target, str(interaction.user.id))
        log.info(
            "ADMIN GRANT SERVER guild=%s by=%s at=%s",
            target,
            interaction.user.id,
            discord.utils.utcnow().isoformat(),
        )
        note = "" if guild else tr(interaction.guild.id, "auth.pre_authorize_note")
        name = guild.name if guild else str(target)
        await self._reply(
            interaction, tr(interaction.guild.id, "auth.server_authorized_title"), tr(interaction.guild.id, "auth.server_authorized", name=name, note=note), ephemeral=True
        )

    @auth_group.command(name="revoke", description=L("cmd.auth.revoke"))
    @app_commands.describe(
        guild_id=L("cmd.auth.grant.guild_id"), leave=L("cmd.auth.revoke.leave")
    )
    async def auth_revoke(
        self, interaction: discord.Interaction, guild_id: str, leave: bool = False
    ):
        if not self._is_admin(interaction):
            return await self._deny_admin(interaction)
        if not guild_id.strip().isdigit() or int(guild_id.strip()) <= 0:
            return await self._reply(
                interaction, tr(interaction.guild.id, "auth.invalid_id_title"), tr(interaction.guild.id, "auth.invalid_id"), ephemeral=True
            )
        target = int(guild_id.strip())
        if not authorization_info(target):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "auth.not_authorized_title"),
                tr(interaction.guild.id, "auth.not_authorized", guild_id=target),
                ephemeral=True,
            )
        revoke_authorization(target)
        guild = self.bot.get_guild(target)
        if guild:
            vc = guild.voice_client
            if vc:
                await vc.disconnect()
            if leave:
                await guild.leave()
        log.info(
            "ADMIN REVOKE guild=%s by=%s leave=%s at=%s",
            target,
            interaction.user.id,
            leave,
            discord.utils.utcnow().isoformat(),
        )
        await self._reply(
            interaction,
            tr(interaction.guild.id, "auth.revoked_title"),
            tr(interaction.guild.id, "auth.revoked"),
            ephemeral=True,
        )

    @app_commands.command(
        name="servers", description=L("cmd.servers.desc")
    )
    async def servers(self, interaction: discord.Interaction):
        if not self._is_admin(interaction):
            return await self._deny_admin(interaction)

        authorizations = all_authorizations()
        lines: list[str] = []
        for guild in sorted(self.bot.guilds, key=lambda g: g.name):
            info = authorizations.get(guild.id)
            vc = guild.voice_client
            playing = bool(vc and (vc.is_playing() or vc.is_paused()))
            name = discord.utils.escape_markdown(guild.name)
            authorised_at = info["authorized_at"][:19].replace("T", " ") if info else "-"
            lines.append(
                t(
                    "auth.server_line",
                    name=name,
                    guild_id=guild.id,
                    members=guild.member_count,
                    authorized=tr(interaction.guild.id, "yes") if info else tr(interaction.guild.id, "no"),
                    authorized_at=authorised_at,
                    playing=tr(interaction.guild.id, "yes") if playing else tr(interaction.guild.id, "no"),
                )
            )
        if not lines:
            lines = [tr(interaction.guild.id, "auth.servers_empty")]

        pages: list[list[str]] = []
        current: list[str] = []
        for line in lines:
            if current and len("\n".join(current + [line])) > 1800:
                pages.append(current)
                current = []
            current.append(line)
        if current:
            pages.append(current)

        for index, page in enumerate(pages):
            title = (
                tr(interaction.guild.id, "servers.title")
                if len(pages) == 1
                else tr(interaction.guild.id, "servers.page_title", page=index + 1, total=len(pages))
            )
            if index == 0:
                await self._reply(
                    interaction, title, "\n".join(page), ephemeral=True, escape=False
                )
            else:
                await self._follow_ephemeral(
                    interaction, title, "\n".join(page), escape=False
                )

    @app_commands.command(
        name="sponsorblock",
        description=L("cmd.sponsorblock.desc"),
    )
    @app_commands.describe(
        enabled=L("cmd.sponsorblock.enabled")
    )
    @app_commands.guild_only()
    async def sponsorblock(self, interaction: discord.Interaction, enabled: bool):
        set_guild_sponsorblock(interaction.guild.id, enabled)
        player = self.get_player(interaction.guild)
        player.sponsorblock_enabled = enabled
        state = tr(interaction.guild.id, "sponsorblock.enabled") if enabled else tr(interaction.guild.id, "sponsorblock.disabled")
        await self._reply(
            interaction,
            tr(interaction.guild.id, "sponsorblock.title"),
            tr(interaction.guild.id, "sponsorblock.body", state=state),
        )

    @app_commands.command(
        name="blacklist", description=L("cmd.blacklist.desc")
    )
    @app_commands.describe(
        user=L("cmd.blacklist.user"),
        action=L("cmd.blacklist.action"),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    @app_commands.guild_only()
    async def blacklist(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        action: Optional[app_commands.Choice[str]] = None,
    ):
        player = self.get_player(interaction.guild)
        removing = bool(action and action.value == "remove")
        is_dj = self._is_dj(interaction)
        is_joiner = player.joiner_id == interaction.user.id
        is_self = user.id == interaction.user.id

        if user.id == self.bot.user.id or (is_self and not removing):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "blacklist.invalid_title"),
                tr(interaction.guild.id, "blacklist.invalid_body"),
                ephemeral=True,
            )
        # A blacklisted person may still remove themselves from a blacklist.
        if not (is_dj or is_joiner or (is_self and removing)):
            return await self._deny_dj(interaction)

        if is_self and removing:
            # Allow a blacklisted person to clear themselves from either list.
            was_persistent = remove_blacklist(interaction.guild.id, user.id)
            was_session = user.id in player.session_blacklist
            player.session_blacklist.discard(user.id)
            changed = was_persistent or was_session
            scope = tr(interaction.guild.id, "blacklist.both_scope")
        elif is_dj:  # DJs edit the persistent server blacklist.
            changed = (
                remove_blacklist(interaction.guild.id, user.id)
                if removing
                else add_blacklist(interaction.guild.id, user.id)
            )
            scope = tr(interaction.guild.id, "blacklist.server_scope")
        else:  # The joiner's list lasts only for this listening session.
            changed = user.id in player.session_blacklist
            if removing:
                player.session_blacklist.discard(user.id)
            else:
                player.session_blacklist.add(user.id)
                changed = not changed
            scope = tr(interaction.guild.id, "blacklist.session_scope")

        verb = tr(interaction.guild.id, "blacklist.removed_from") if removing else tr(interaction.guild.id, "blacklist.added_to")
        note = "" if changed else tr(interaction.guild.id, "blacklist.already")
        await self._reply(
            interaction,
            tr(interaction.guild.id, "blacklist.title"),
            tr(interaction.guild.id, "blacklist.body", name=user.display_name, verb=verb, scope=scope, note=note),
        )

    @app_commands.command(
        name="globalblacklist", description=L("cmd.globalblacklist.desc")
    )
    @app_commands.describe(
        user=L("cmd.globalblacklist.user"),
        action=L("cmd.globalblacklist.action"),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def globalblacklist(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        action: Optional[app_commands.Choice[str]] = None,
    ):
        if not self._is_admin(interaction):
            return await self._reply(
                interaction,
                tr(interaction.guild.id if interaction.guild else None, "common.not_allowed"),
                tr(interaction.guild.id if interaction.guild else None, "globalblacklist.not_admin"),
                ephemeral=True,
            )
        removing = bool(action and action.value == "remove")
        if user.id == self.bot.user.id or (
            user.id == interaction.user.id and not removing
        ):
            return await self._reply(
                interaction,
                tr(interaction.guild.id if interaction.guild else None, "blacklist.invalid_title"),
                tr(interaction.guild.id if interaction.guild else None, "blacklist.invalid_body"),
                ephemeral=True,
            )
        changed = (
            remove_global_blacklist(user.id)
            if removing
            else add_global_blacklist(user.id)
        )
        guild_id = interaction.guild.id if interaction.guild else None
        verb = tr(guild_id, "blacklist.removed_from") if removing else tr(guild_id, "blacklist.added_to")
        note = "" if changed else tr(guild_id, "blacklist.already")
        await self._reply(
            interaction,
            tr(guild_id, "globalblacklist.title"),
            tr(guild_id, "globalblacklist.body", name=user.display_name, verb=verb, note=note),
        )

    @app_commands.command(
        name="djrole", description=L("cmd.djrole.desc")
    )
    @app_commands.describe(role=L("cmd.djrole.role"))
    @app_commands.guild_only()
    async def djrole(self, interaction: discord.Interaction, role: discord.Role):
        added = add_dj_role(interaction.guild.id, role.id)
        names = []
        for role_id in sorted(dj_roles(interaction.guild.id)):
            existing = interaction.guild.get_role(role_id)
            names.append(existing.name if existing else str(role_id))
        current = ", ".join(names) or tr(interaction.guild.id, "djrole.none")
        await self._reply(
            interaction,
            tr(interaction.guild.id, "djrole.title"),
            t(
                "djrole.body",
                name=role.name,
                verb=tr(interaction.guild.id, "djrole.added") if added else tr(interaction.guild.id, "djrole.already"),
                roles=current,
            ),
        )

    @app_commands.command(name="shuffle", description=L("cmd.shuffle.desc"))
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction):
        player = await self._control(interaction)
        if not player:
            return
        items = list(player.queue)
        random.shuffle(items)
        player.queue = deque(items)
        await self._reply(interaction, tr(interaction.guild.id, "shuffle.title"), tr(interaction.guild.id, "shuffle.body"))

    @app_commands.command(name="jump", description=L("cmd.jump.desc"))
    @app_commands.describe(position=L("cmd.remove.position"))
    @app_commands.guild_only()
    async def jump(self, interaction: discord.Interaction, position: app_commands.Range[int, 1]):
        player = await self._control(interaction)
        if not player:
            return
        if not self._has_bypass(interaction, player):
            return await self._deny_dj(interaction)
        if position > len(player.queue):
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.invalid_position"), tr(interaction.guild.id, "common.no_track_at_position"), ephemeral=True
            )

        track = player.queue[position - 1]
        del player.queue[position - 1]
        player.queue.appendleft(track)
        vc = interaction.guild.voice_client
        if vc.is_playing() or vc.is_paused():
            player.loop_mode = "off"
            vc.stop()  # `after` starts the queued track we just moved to the front
        else:
            await player.play_next()
        await self._reply(interaction, tr(interaction.guild.id, "jump.title"), tr(interaction.guild.id, "jump.body", title=track.title))

    @app_commands.command(name="remove", description=L("cmd.remove.desc"))
    @app_commands.describe(position=L("cmd.remove.position"))
    @app_commands.guild_only()
    async def remove(self, interaction: discord.Interaction, position: app_commands.Range[int, 1]):
        player = await self._control(interaction)
        if not player:
            return
        if position > len(player.queue):
            return await self._reply(
                interaction, tr(interaction.guild.id, "common.invalid_position"), tr(interaction.guild.id, "common.no_track_at_position"), ephemeral=True
            )
        track = player.queue[position - 1]
        if not (
            self._has_bypass(interaction, player)
            or track.requester_id == interaction.user.id
        ):
            return await self._reply(
                interaction,
                tr(interaction.guild.id, "common.not_allowed"),
                tr(interaction.guild.id, "remove.denied_body"),
                ephemeral=True,
            )
        del player.queue[position - 1]
        await self._reply(interaction, tr(interaction.guild.id, "remove.title"), tr(interaction.guild.id, "remove.body", title=track.title))

    @app_commands.command(name="loop", description=L("cmd.loop.desc"))
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="off", value="off"),
            app_commands.Choice(name="track", value="track"),
            app_commands.Choice(name="queue", value="queue"),
        ]
    )
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        player = await self._control(interaction)
        if not player:
            return
        player.loop_mode = mode.value
        await self._reply(interaction, tr(interaction.guild.id, "loop.title"), tr(interaction.guild.id, "loop.body", mode=mode.value))

    @app_commands.command(name="volume", description=L("cmd.volume.desc"))
    @app_commands.guild_only()
    async def volume(self, interaction: discord.Interaction, level: app_commands.Range[int, 0, 100]):
        player = await self._control(interaction)
        if not player:
            return
        player.volume = level / 100
        if player.source:
            player.source.volume = player.volume
        await self._reply(interaction, tr(interaction.guild.id, "volume.title"), tr(interaction.guild.id, "volume.body", level=level))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Music(bot))
