"""User-facing text.

All text shown in Discord lives here so translations can be added later by
adding another locale dict (same keys) to ``LOCALES``. Use ``t(key, **kwargs)``
instead of hardcoded literals in cogs, views and the player.
"""

from __future__ import annotations

from .locales import LOCALES as EXTRA_LOCALES

LOCALES: dict[str, dict[str, str]] = {
    "en": {
        # -- shared / components ---------------------------------------------
        "common.voice_required": "Voice required",
        "common.join_voice": "Join a voice channel first.",
        "common.join_my_voice": "Join my voice channel first.",
        "common.not_in_voice": "I'm not in a voice channel.",
        "common.nothing_playing": "Nothing is playing.",
        "common.nothing_playing_title": "Nothing playing",
        "common.invalid_position": "Invalid position",
        "common.no_track_at_position": "No track at that position.",
        "common.not_allowed": "Not allowed",
        "common.permission_denied": "Permission denied",
        "common.restricted": "This command is restricted.",
        "common.music_not_allowed": (
            "Only a DJ role, the song requester, or whoever invited me can do that."
        ),
        "common.dj_only": "DJ only",

        # -- card headings / footers -----------------------------------------
        "now_playing.title": "Now Playing",
        "now_playing.loop": "Loop: {mode}",
        "now_playing.sponsorblock": "SponsorBlock: {count} segment(s) removed",
        "queue.title": "Queue",
        "queue.now": "**Now:** {title} `{duration}`",
        "queue.entry": "`{index}.` {title} `{duration}`",
        "queue.more": "…and {count} more",
        "queue.footer": "Loop: {loop} • Volume: {volume}%",
        "help.title": "Orpheus commands",
        "help.footer": (
            "Skipping needs 35% of listeners in voice; DJ roles, the bot "
            "inviter and the requester bypass the vote. DJs also have "
            "/playnow, /jump and /blacklist (joiners get a session-only "
            "blacklist)."
        ),
        "status.stopped": "Stopped",
        "status.stopped_body": "Nothing is playing.",
        "status.playback_error": "Couldn't play {title}, skipping.",

        # -- authorization ---------------------------------------------------
        "auth.unauthorized": (
            "This server isn't authorized. A server admin can unlock it with "
            "/auth unlock <code>."
        ),
        "auth.unauthorized_title": "Unauthorized",
        "auth.blacklisted_title": "Blacklisted",
        "auth.blacklisted_body": "You are blacklisted from using Orpheus in this server.",
        "blacklist.session_message": "You've been blacklisted for this session",
        "blacklist.server_message": "You've been blacklisted from Orpheus in this server",
        "blacklist.global_message": "You've been blacklisted from Orpheus",
        "auth.manage_required": "You need Manage Server to unlock this server.",
        "auth.already_unlocked": "This server is already authorized.",
        "auth.already_unlocked_title": "Already unlocked",
        "auth.too_many_attempts": "Try again in a few minutes.",
        "auth.too_many_title": "Too many attempts",
        "auth.invalid_code": "Invalid or expired code",
        "auth.unlock_failed": "Unlock failed",
        "auth.unlock_failed_title": "Unlock failed",
        "auth.invalid_id_title": "Invalid ID",
        "auth.server_authorized_title": "Server authorized",
        "auth.not_authorized_title": "Not authorized",
        "auth.revoked_title": "Authorization revoked",
        "auth.code_generated_title": "Code generated",
        "auth.unlocked": "Server unlocked.",
        "auth.unlocked_title": "Server unlocked",
        "auth.code_generated": "{code}\nExpires in {days} days. Shown once.",
        "auth.invalid_id": "The server ID must be numeric.",
        "auth.server_authorized": "Authorized {name}.{note}",
        "auth.pre_authorize_note": " I'm not in that server yet; it is pre-authorized.",
        "auth.not_authorized": "Server {guild_id} was not authorized.",
        "auth.revoked": "Authorization revoked and playback stopped.",
        "auth.servers_empty": "The bot is not in any servers.",
        "auth.server_line": (
            "**{name}** `{guild_id}` — {members} members — "
            "authorized: {authorized} — authorized_at: {authorized_at} — "
            "playing: {playing}"
        ),

        # -- command descriptions -------------------------------------------
        "cmd.play.desc": "Play a song, playlist, or direct audio link",
        "cmd.play.query": (
            "Search terms, a link (YouTube, SoundCloud, ...), or a direct audio/video file URL"
        ),
        "cmd.playnow.desc": "Play a track immediately (DJ/inviter only)",
        "cmd.playnow.query": "Search terms, link, playlist or direct audio file URL",
        "cmd.skip.desc": "Skip the current track (starts a vote)",
        "cmd.pause.desc": "Pause playback",
        "cmd.resume.desc": "Resume playback",
        "cmd.stop.desc": "Stop playback and clear the queue",
        "cmd.leave.desc": "Disconnect Orpheus from voice",
        "cmd.stay.desc": "Toggle staying in voice without idle disconnect",
        "cmd.nowplaying.desc": "Show the current track",
        "cmd.queue.desc": "Show the upcoming tracks",
        "cmd.help.desc": "List all Orpheus commands",
        "cmd.sponsorblock.desc": "Enable or disable automatic SponsorBlock skipping",
        "cmd.sponsorblock.enabled": (
            "true skips non-music/sponsor segments, false plays the full track"
        ),
        "cmd.shuffle.desc": "Shuffle the queue",
        "cmd.remove.desc": "Remove a track from the queue by its position",
        "cmd.remove.position": "Position shown in /queue",
        "cmd.jump.desc": "Jump to a queue position (DJ/inviter only)",
        "cmd.jump.position": "Position shown in /queue",
        "cmd.loop.desc": "Set loop mode",
        "cmd.volume.desc": "Set the volume (0-100)",
        "cmd.djrole.desc": "Add a role with DJ bypass permissions",
        "cmd.djrole.role": "Role that may skip, playnow and jump without voting",
        "cmd.blacklist.desc": "Blacklist a member from using the music bot",
        "cmd.blacklist.user": "Member to blacklist or un-blacklist",
        "cmd.blacklist.action": "add (default) or remove",
        "cmd.globalblacklist.desc": "Globally blacklist a member from all servers (bot admins only)",
        "cmd.globalblacklist.user": "Member or user ID to blacklist/un-blacklist everywhere",
        "cmd.globalblacklist.action": "add (default) or remove",
        "cmd.auth.desc": "Server authorization",
        "cmd.auth.unlock": "Unlock this server with an auth code",
        "cmd.auth.unlock.code": "Authorization code (op_...)",
        "cmd.auth.grant": "Grant authorization (admin only)",
        "cmd.auth.grant.code": "Generate a single-use authorization code (admin only)",
        "cmd.auth.grant.server": "Authorize a server by ID (admin only)",
        "cmd.auth.grant.guild_id": "Numeric Discord server ID",
        "cmd.auth.revoke": "Revoke a server's authorization (admin only)",
        "cmd.auth.revoke.leave": "Also leave the guild",
        "cmd.servers.desc": "List guilds and authorization status (admin only)",
        "cmd.language.desc": "Set this server's language",
        "cmd.language.locale": "Language code: en, th, ja/jp, ko/kr, es",
        "language.title": "Language",
        "language.body": "Server language set to {language}.",
        "language.manage_required": "You need Manage Server to change the language.",

        # -- command responses -----------------------------------------------
        "play.already_playing": "Already playing",
        "play.already_playing_body": "I'm already playing in another channel.",
        "play.error": "Playback error",
        "play.load_failed": "Couldn't load that: {error}",
        "play.no_results_title": "No results",
        "play.no_results": "No results found.",
        "play.connection_error": "Connection error",
        "play.join_failed": "Couldn't join the voice channel: {error}",
        "play.queued": "Queued",
        "play.queued_one": "Added {title} to the queue.",
        "play.queued_many": "Added {count} tracks to the queue.",
        "play.playing_now_title": "Playing now",
        "play.playing_now_body": "Playing {title} now.",

        "skip.skipped": "Skipped",
        "skip.skipped_body": "Track skipped.",
        "skip.by_vote": "Skipped by vote",
        "skip.by_vote_body": "Track skipped after {votes}/{required} votes.",
        "skip.vote_title": "Skip vote",
        "skip.vote_body": (
            "{votes}/{required} votes — {remaining} more needed. "
            "Other listeners in voice can vote with /skip."
        ),

        "pause.title": "Paused",
        "pause.body": "Playback paused.",
        "resume.title": "Resumed",
        "resume.body": "Playback resumed.",
        "nothing_paused_title": "Nothing paused",
        "nothing_paused": "Nothing is paused.",
        "stop.title": "Stopped",
        "stop.body": "Playback stopped and the queue was cleared.",
        "leave.title": "Disconnected",
        "leave.body": "Left the voice channel.",
        "stay.manage_required": "You need Manage Server to toggle 24/7 mode.",
        "stay.enabled": "I'll stay in voice until you use /24h again or /leave.",
        "stay.disabled": "Idle disconnect is back on.",
        "stay.title": "24/7 mode",

        "queue.empty_title": "Queue empty",
        "queue.empty": "The queue is empty.",
        "shuffle.title": "Shuffled",
        "shuffle.body": "The queue was shuffled.",
        "remove.title": "Removed",
        "remove.body": "Removed {title} from the queue.",
        "remove.denied_body": (
            "Only a DJ, the bot inviter, or the person who requested that track "
            "can remove it."
        ),
        "jump.title": "Jumped",
        "jump.body": "Now playing {title}.",
        "loop.title": "Loop",
        "loop.body": "Loop mode set to {mode}.",
        "volume.title": "Volume",
        "volume.body": "Volume set to {level}%.",

        "djrole.title": "DJ role",
        "djrole.body": "{name} {verb} a DJ role. Current DJ roles: {roles}.",
        "djrole.added": "added",
        "djrole.already": "is already",
        "djrole.none": "none",

        "blacklist.title": "Blacklist",
        "blacklist.body": "{name} {verb} the {scope}{note}.",
        "blacklist.added_to": "added to",
        "blacklist.removed_from": "removed from",
        "blacklist.server_scope": "server blacklist",
        "blacklist.session_scope": "listening-session blacklist",
        "blacklist.both_scope": "blacklists",
        "blacklist.already": " (already in that state)",
        "globalblacklist.title": "Global blacklist",
        "globalblacklist.body": "{name} {verb} the global blacklist{note}.",
        "globalblacklist.not_admin": "Only bot admins can manage the global blacklist.",
        "blacklist.invalid_title": "Invalid target",
        "blacklist.invalid_body": "You can't blacklist the bot or yourself.",

        "sponsorblock.title": "SponsorBlock",
        "sponsorblock.body": (
            "SponsorBlock is now {state} for this server. "
            "Changes apply to the next track that starts."
        ),
        "sponsorblock.enabled": "enabled",
        "sponsorblock.disabled": "disabled",
        "servers.title": "Servers",
        "servers.page_title": "Servers ({page}/{total})",
        "yes": "yes",
        "no": "no",
        "-": "-",
    },
}

LOCALES.update(EXTRA_LOCALES)

# Reverse map so a locale_str created from English text can be translated.
KEY_BY_DEFAULT = {value: key for key, value in LOCALES["en"].items()}

DEFAULT_LOCALE = "en"

LOCALE_ALIASES = {"jp": "ja", "kr": "ko"}


def normalise_locale(code: str | None) -> str:
    """Map aliases like 'jp'/'kr' onto canonical locale codes."""
    if not code:
        return DEFAULT_LOCALE
    code = str(code).strip().lower().replace("_", "-").split("-")[0]
    code = LOCALE_ALIASES.get(code, code)
    return code if code in LOCALES else DEFAULT_LOCALE


def t(key: str, *, locale: str = DEFAULT_LOCALE, **kwargs: object) -> str:
    """Look up a string, falling back to English, then to the key itself."""
    catalog = LOCALES.get(locale, LOCALES[DEFAULT_LOCALE])
    template = catalog.get(key) or LOCALES[DEFAULT_LOCALE].get(key) or key
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, ValueError, IndexError):
        return template


def locale_for_guild(guild_id: int | None) -> str:
    """Canonical locale code configured for a guild."""
    if guild_id is None:
        return DEFAULT_LOCALE
    from .database import get_guild_locale  # lazy: avoids import cycles

    return normalise_locale(get_guild_locale(guild_id))


def tr(guild_id: int | None, key: str, **kwargs: object) -> str:
    """Localised string for a guild (falls back to the default locale)."""
    return t(key, locale=locale_for_guild(guild_id), **kwargs)
