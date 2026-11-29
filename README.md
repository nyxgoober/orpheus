# Orpheus

A modular Discord music bot (discord.py + yt-dlp)

## Requirements

- Python 3.10+
- yt-dlp runs **metadata-only**: searches are flat, every `extract_info` call
  passes `download=False`, `skip_download` is set, and file/thumbnail writes are
  disabled. No video or audio is ever downloaded, only the final stream URL is
  resolved when a track starts.
- A self-contained FFmpeg binary is already bundled at `bin/ffmpeg` (Linux x86_64).
  No system FFmpeg installation is required. Override with `ffmpeg_path` in `config.yml`.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yml config.yml   # then paste your token into discord_token
python orpheus.py
```

`orpheus.db` is created automatically on first run. It stores **per-server**
state. DJ roles, blacklists and the SponsorBlock toggle keyed by server ID;
global defaults and the token stay in `config.yml`. Both files are gitignored.

The bot needs `Connect` and `Speak` permissions in voice.

> `discord.py >= 2.6.4` is required: Components V2 support was added in 2.6.0.

## Components V2

`orpheus/views.py` builds the layouts with `discord.ui.LayoutView`:

| Component | Used for |
| --- | --- |
| `ui.Container` | the bordered card with the green `accent_colour` bar |
| `ui.TextDisplay` | `## Now Playing` heading, title, artist, duration (Markdown supported) |
| `ui.Separator` | visible divider between heading and track details |
| `ui.Section` + `ui.Thumbnail` | track details beside the album art |

Components V2 messages are sent with `view=...` only, no `content` or `embeds`.
discord.py sets the `IS_COMPONENTS_V2` message flag automatically. **Every**
command response (including errors, status updates and the registry-generated
`/help` list) uses a card with a visible separator under its heading. Each new track
**deletes the previous card and posts a fresh one** instead of flooding the channel.

## Layout

```
orpheus.py              launcher (thin wrapper)
orpheus/
  bot.py                bot class, extension loading, command sync
  config.py             config.yml globals, colours
  database.py           SQLite storage for per-server state
  ffmpeg.py             bundled/system FFmpeg discovery + ffmpeg flags
  models.py             Track, Segment and ResolvedStream dataclasses
  ytdlp.py              search/resolution helpers (threaded)
  sponsorblock.py       segment lookup + ffmpeg trim/concat filter
  views.py              all Components V2 layouts
  strings.py            all user-facing text (locale-ready `t()` helper)
  player.py             per-guild playback, queue, idle, card updates
  cogs/music.py         slash commands (loaded as an extension)
bin/ffmpeg              static FFmpeg binary
```

Adding a feature usually means a new cog in `orpheus/cogs/` (with an async
`setup(bot)` function) plus, if it needs a card, a new `LayoutView` in `views.py`.

**Localization:** no user-facing string is hardcoded in the cogs, views or
player. They go through `t(key, **kwargs)` / `tr(guild_id, key, **kwargs)` from
`orpheus/strings.py`. Command names/descriptions are `locale_str` keys translated
by `OrpheusTranslator` using the **user's** Discord language; all responses use
the **server's** language from `/language`.

Supported locales: `en`, `th`, `ja` (`jp`), `ko` (`kr`), `es`. `/language`
requires Manage Server **or bot admin** and stores the choice in `orpheus.db`.
`/help` is ephemeral so it never floods chat. To add a language,
add a dict with the same keys to `orpheus/locales.py`; missing keys fall back to
English.

## Commands

`/play`, `/playnow`, `/skip`, `/pause`, `/resume`, `/stop`, `/leave`,
`/nowplaying`, `/queue`, `/jump`, `/shuffle`, `/remove`, `/loop`, `/volume`,
`/help`, `/24h`, `/language`, `/sponsorblock`, `/djrole`, `/blacklist`,
`/globalblacklist`, `/auth unlock`,
`/auth grant code`, `/auth grant server`, `/auth revoke`, `/servers`.

`/help` builds its Components V2 card from the live command tree, so commands
from any added cog appear automatically with no edits to the help command.

### Server authorization

Every command except `/auth unlock` and the admin commands is blocked in an
unauthorized guild, with the same ephemeral prompt on **every** attempt. The
gate lives in one place: a global `CommandTree.interaction_check` (plus a
`Bot.check` for prefix commands).

- Set `admin_ids` in `config.yml` (a list) or the legacy single `admin_id`.
  If it's missing, empty or invalid, a warning is logged and all admin commands
  are disabled (fail closed).
- An admin runs `/auth grant code` to create a single-use `op_…` code (7 days by
  default, `code_expiry_days`). Only a salted PBKDF2 hash is stored.
- A user with **Manage Server** runs `/auth unlock <code>` in the guild. The code
  is marked spent and the guild is authorized immediately, no restart needed.
  Failed attempts are rate-limited (5 per 10 minutes, per user and per guild).
- `/auth grant server <id>` pre-authorizes a guild directly; `/auth revoke <id>`
  removes authorization, clears the cache, stops playback and disconnects voice
  (add `leave: true` to leave the guild too).
- `/servers` lists every guild with authorization status and playback state.
- Authorizations and codes live in `orpheus.db`; granted_by is stored as the
  admin ID or `code:<id>`, never the plaintext code.
- `unauthorized_leave_hours` (default 0 = off) auto-leaves stale unauthorized guilds.

Admin commands are enforced by `admin_ids` in code. Discord's client may still
show them to non-admins, but using them returns a generic "not allowed" card.

### Search ranking

Searches default to clean studio audio. `orpheus/ytdlp.py` has a tunable
`RankingConfig` at the top with the weights and term lists:

1. If the query clearly asks for a version (whole words like `live`, `cover`,
   `remix`, `nightcore`, `m/v`, `8d`, `sped up`, `karaoke`, `lyrics`, `1 hour`…),
   it is searched **as-is** with no appended words and no penalties.
2. Otherwise three searches run in parallel. The raw query, `... official audio`
   and `... audio`, results are deduplicated by video ID.
3. `Artist - Topic` channels and titles containing "Official Audio"/"Audio"/
   "Lyric Video" get boosts; unrequested version terms get per-term penalties.
   Terms present in the user's own query are never penalized.
4. **Channel trust:** in a query like `Pop by ILLIT`, the artist is extracted and
   channels that neither match the artist/query nor look like a known label
   (HYBE Labels, VEVO, Sony Music, …) get a heavy penalty. "Official" alone in a
   channel name is *not* trusted, so random reuploads stop outranking the artist.
   Aggregators you actually trust can be listed in
   `allowed_unofficial_channels` in `config.yml`. Matching uses yt-dlp's real
   handle fields (`uploader_id` / `/@handle` URL), never the display name so
   `@JXSBPOFFICIAL` matches while a channel merely named "JXS_BP Official" does
   not. Allowed channels get a reduced penalty and the artist line is hidden on
   their Now Playing card.
5. Results sort by score, then original search rank, then view count. `/play`
   queues only the best match; links and playlists still queue every entry.

### Skip voting

`/skip` skips immediately for DJ roles, whoever invited the bot, and the
requester of the current track. Otherwise, votes from at least 35% of the human
listeners in voice are required (rounded up, minimum 1); each listener votes by
running `/skip`. Votes reset when the next track starts or playback stops.

### DJ roles

`/djrole @role` grants a role bypass permissions, persisted in `orpheus.db`:

- skip any song without a vote,
- `/playnow` — put a track at the front of the queue and play it immediately,
- `/jump <index>` — jump straight to a queue position.

Whoever made the bot join the voice channel gets the same bypass permissions.
`/pause` and `/resume` are limited to the DJ, the bot inviter, or the requester
of the current track. For `/remove <index>`, the DJ, the bot inviter, **and the
requester of that specific track** are allowed to remove it.

### Blacklist

`/blacklist @user` blocks a member from using **any** Orpheus command; append
`action: remove` to un-block them.

- DJ roles manage the **persistent server blacklist**, stored in `orpheus.db`.
- Whoever invited the bot manages a **session-only blacklist**, it is cleared
  when the bot leaves voice or a new person invites it.
- Blacklisted users can still un-blacklist themselves with
  `/blacklist @self action: remove`.
- Bot admins can use `/globalblacklist @user [action:remove]` to block someone
  in **every** server. Blocked users see a scope-specific message:
  session, this server, or all of Orpheus. Admin commands work in unauthorized
  servers and DMs, and globally blocked admins can still unblock themselves.

### SponsorBlock

Enabled by default for YouTube videos. Segments marked `music_offtopic` (talking,
silent intros, non-music parts of MVs) and `sponsor` are removed at playback time
with an ffmpeg `atrim`/`concat` filter, no seeking and no re-resolving of the
stream URL. The Now Playing card notes how many segments were removed.

- Disable per server with `/sponsorblock false` (re-enable with `/sponsorblock true`).
  The change applies to the next track that starts.
- Globally disable or change categories with `sponsorblock_enabled` /
  `sponsorblock_categories` in `config.yml`.
- Only `skip`-type segments are used; `mute`, `poi` and `chapter` are ignored.
- Default categories exclude `intro`/`outro` because in MVs they often contain
  real music. Note that sponsor segments occasionally overlap songs; if a track
  is cut incorrectly, toggle SponsorBlock off with `/sponsorblock false`.

### 24/7 mode

`/24h` toggles an idle-disconnect override for the current voice session: the
bot stays connected even when nobody is listening or nothing is playing. Only
users with **Manage Server** can toggle it. Use it again to restore the normal
idle timeout, or `/leave` to disconnect explicitly.

## "Speaking ring but no sound"

This is a known incompatibility: **discord.py 2.7.1 sends silent voice packets
when `davey >= 0.2` is installed** (green speaking indicator, no audio).
`requirements.txt` pins `davey>=0.1.7,<0.2`; run
`pip install -r requirements.txt` and restart the bot if you hit this.

If it persists, check the client side:

1. Your own Discord output device and master/user volume.
2. Your own deafen (headset) button in the voice panel.
3. The bot's per-user volume: right-click Orpheus in the member list → **User Volume**.
4. That the bot is not server-muted in that voice channel.
5. Try another voice channel / server region.

The decoder is verified separately: it produces non-silent PCM when run outside
Discord, so the fault is in the voice transport, not ffmpeg.

## FFmpeg binary

Use your system FFmpeg or download a static one from
[BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases)
(`ffmpeg-master-latest-linux64-gpl.tar.xz`, 2026-11-28). All codec libraries are
linked statically; only standard system libc/libm are dynamic.
