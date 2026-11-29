"""Bot entry point: extension loading and slash-command syncing."""

from __future__ import annotations

import logging
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import tasks
from discord.ext import commands

from .config import DEV_GUILD_ID, DISCORD_TOKEN, UNAUTHORIZED_LEAVE_HOURS
from .database import is_authorized
from .ffmpeg import FFMPEG_EXECUTABLE
from .strings import KEY_BY_DEFAULT, LOCALES, locale_for_guild, normalise_locale, t, tr
from .views import StatusView

log = logging.getLogger("orpheus")
# Commands allowed to run in an unauthorized guild.
AUTH_EXEMPT_COMMANDS = frozenset(
    {
        "auth unlock",
        "servers",
        "auth grant code",
        "auth grant server",
        "auth revoke",
        "globalblacklist",
    }
)


class OrpheusTranslator(app_commands.Translator):
    """Translate command names/descriptions using the user's Discord locale."""

    async def translate(
        self, string: app_commands.locale_str, locale: discord.Locale, context: object
    ) -> str | None:
        message = getattr(string, "message", None)
        key = KEY_BY_DEFAULT.get(message, message)
        if not key or key not in LOCALES["en"]:
            return None
        return t(key, locale=normalise_locale(locale.value))


class OrpheusTree(app_commands.CommandTree):
    """Single global gate for every slash command."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Autocomplete has no message response; let it through.
        if interaction.type is discord.InteractionType.autocomplete:
            return True
        command = getattr(interaction, "command", None)
        if command is not None and command.qualified_name in AUTH_EXEMPT_COMMANDS:
            return True
        if interaction.guild is None:  # music commands are guild-only anyway
            return True
        if is_authorized(interaction.guild.id):
            return True
        try:
            await interaction.response.send_message(
                view=StatusView(
                    tr(interaction.guild.id, "auth.unauthorized_title"),
                    tr(interaction.guild.id, "auth.unauthorized"),
                    locale=locale_for_guild(interaction.guild.id),
                ),
                ephemeral=True,
            )
        except discord.InteractionResponded:
            pass  # already acknowledged; still block the command
        return False


class Orpheus(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()  # voice_states included; no privileged intents needed
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            tree_cls=OrpheusTree,
        )

    async def check(self, ctx: commands.Context) -> bool:
        """Same gate for prefix commands, if any are ever added."""
        name = ctx.command.qualified_name if ctx.command else ""
        if name in AUTH_EXEMPT_COMMANDS or ctx.guild is None:
            return True
        if is_authorized(ctx.guild.id):
            return True
        await ctx.send(tr(ctx.guild.id, "auth.unauthorized"))
        return False

    async def setup_hook(self) -> None:
        # Cogs live in orpheus/cogs/ and are loaded as extensions.
        await self.load_extension("orpheus.cogs.music")
        await self.tree.set_translator(OrpheusTranslator())

        if UNAUTHORIZED_LEAVE_HOURS > 0:
            self._unauthorized_leave.start()

        if DEV_GUILD_ID:  # instant command updates while developing
            guild = discord.Object(int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self) -> None:
        log.info("Orpheus is online as %s (%s)", self.user, self.user.id)
        await self.change_presence(
            activity=discord.Activity(type=discord.ActivityType.listening, name="/play")
        )

    @tasks.loop(hours=1)
    async def _unauthorized_leave(self) -> None:
        limit = timedelta(hours=UNAUTHORIZED_LEAVE_HOURS)
        now = discord.utils.utcnow()
        for guild in list(self.guilds):
            if is_authorized(guild.id):
                continue
            joined = getattr(guild.me, "joined_at", None)
            if joined and now - joined >= limit:
                log.info("Leaving unauthorized guild %s (%s)", guild.name, guild.id)
                await guild.leave()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    log.info("Using ffmpeg at: %s", FFMPEG_EXECUTABLE)
    if not DISCORD_TOKEN:
        raise SystemExit("Set discord_token in config.yml (see config.example.yml).")
    Orpheus().run(DISCORD_TOKEN, log_handler=None)
