"""SQLite persistence for per-server data.

Global defaults and the bot token live in ``config.yml``. This database holds
only guild-keyed state: DJ roles, blacklists and the per-server SponsorBlock
toggle. The file ``orpheus.db`` sits next to the project.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

log = logging.getLogger("orpheus.database")

DB_PATH = Path(__file__).resolve().parent.parent / "orpheus.db"


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.execute("PRAGMA busy_timeout = 5000")
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def init_db() -> None:
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS guilds (
                guild_id             INTEGER PRIMARY KEY,
                sponsorblock_enabled INTEGER,
                locale               TEXT
            );
            CREATE TABLE IF NOT EXISTS dj_roles (
                guild_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            );
            CREATE TABLE IF NOT EXISTS blacklists (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS global_blacklist (
                user_id INTEGER PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS authorized_guilds (
                guild_id      INTEGER PRIMARY KEY,
                authorized_at TEXT NOT NULL,
                granted_by    TEXT NOT NULL,  -- admin user id or "code:<id>"
                code_id       INTEGER
            );
            CREATE TABLE IF NOT EXISTS codes (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                code_hash          TEXT NOT NULL,
                created_by         INTEGER NOT NULL,
                created_at         TEXT NOT NULL,
                expires_at         TEXT NOT NULL,
                redeemed_by        INTEGER,
                redeemed_guild_id  INTEGER,
                redeemed_at        TEXT
            );
            """
        )
        # Migrate guilds tables created before the locale column existed.
        columns = {row[1] for row in db.execute("PRAGMA table_info(guilds)")}
        if "locale" not in columns:
            db.execute("ALTER TABLE guilds ADD COLUMN locale TEXT")


init_db()


# -- per-guild locale -------------------------------------------------------
def get_guild_locale(guild_id: int) -> str | None:
    with _connect() as db:
        row = db.execute(
            "SELECT locale FROM guilds WHERE guild_id = ?", (guild_id,)
        ).fetchone()
    return row[0] if row else None


def set_guild_locale(guild_id: int, locale: str) -> None:
    with _connect() as db:
        db.execute(
            """INSERT INTO guilds (guild_id, locale) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET locale = excluded.locale""",
            (guild_id, locale),
        )


# -- per-guild SponsorBlock toggle ------------------------------------------
def get_guild_sponsorblock(guild_id: int, default: bool) -> bool:
    with _connect() as db:
        row = db.execute(
            "SELECT sponsorblock_enabled FROM guilds WHERE guild_id = ?", (guild_id,)
        ).fetchone()
    return default if row is None or row[0] is None else bool(row[0])


def set_guild_sponsorblock(guild_id: int, enabled: bool) -> None:
    with _connect() as db:
        db.execute(
            """INSERT INTO guilds (guild_id, sponsorblock_enabled) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                   sponsorblock_enabled = excluded.sponsorblock_enabled""",
            (guild_id, int(enabled)),
        )


# -- DJ roles ---------------------------------------------------------------
def dj_roles(guild_id: int) -> set[int]:
    with _connect() as db:
        rows = db.execute(
            "SELECT role_id FROM dj_roles WHERE guild_id = ?", (guild_id,)
        ).fetchall()
    return {row[0] for row in rows}


def add_dj_role(guild_id: int, role_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO dj_roles (guild_id, role_id) VALUES (?, ?)",
            (guild_id, role_id),
        )
    return cursor.rowcount > 0


def remove_dj_role(guild_id: int, role_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "DELETE FROM dj_roles WHERE guild_id = ? AND role_id = ?",
            (guild_id, role_id),
        )
    return cursor.rowcount > 0


# -- persistent blacklists --------------------------------------------------
def blacklisted_users(guild_id: int) -> set[int]:
    with _connect() as db:
        rows = db.execute(
            "SELECT user_id FROM blacklists WHERE guild_id = ?", (guild_id,)
        ).fetchall()
    return {row[0] for row in rows}


def add_blacklist(guild_id: int, user_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO blacklists (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
    return cursor.rowcount > 0


def remove_blacklist(guild_id: int, user_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "DELETE FROM blacklists WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
    return cursor.rowcount > 0


# -- global (all-server) blacklist ------------------------------------------
def global_blacklisted_users() -> set[int]:
    with _connect() as db:
        rows = db.execute("SELECT user_id FROM global_blacklist").fetchall()
    return {row[0] for row in rows}


def is_globally_blacklisted(user_id: int) -> bool:
    with _connect() as db:
        row = db.execute(
            "SELECT 1 FROM global_blacklist WHERE user_id = ?", (user_id,)
        ).fetchone()
    return row is not None


def add_global_blacklist(user_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO global_blacklist (user_id) VALUES (?)", (user_id,)
        )
    return cursor.rowcount > 0


def remove_global_blacklist(user_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "DELETE FROM global_blacklist WHERE user_id = ?", (user_id,)
        )
    return cursor.rowcount > 0


# -- guild authorization ----------------------------------------------------
AUTHORIZED_CACHE: set[int] = set()


def _load_authorization_cache() -> None:
    global AUTHORIZED_CACHE
    with _connect() as db:
        rows = db.execute("SELECT guild_id FROM authorized_guilds").fetchall()
    AUTHORIZED_CACHE = {row[0] for row in rows}


_load_authorization_cache()


def is_authorized(guild_id: int) -> bool:
    return guild_id in AUTHORIZED_CACHE


def authorization_info(guild_id: int) -> dict | None:
    with _connect() as db:
        row = db.execute(
            """SELECT guild_id, authorized_at, granted_by, code_id
               FROM authorized_guilds WHERE guild_id = ?""",
            (guild_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "guild_id": row[0],
        "authorized_at": row[1],
        "granted_by": row[2],
        "code_id": row[3],
    }


def all_authorizations() -> dict[int, dict]:
    with _connect() as db:
        rows = db.execute(
            """SELECT guild_id, authorized_at, granted_by, code_id
               FROM authorized_guilds"""
        ).fetchall()
    return {
        row[0]: {
            "guild_id": row[0],
            "authorized_at": row[1],
            "granted_by": row[2],
            "code_id": row[3],
        }
        for row in rows
    }


def authorize_guild(
    guild_id: int, granted_by: str, code_id: int | None = None
) -> None:
    with _connect() as db:
        db.execute(
            """INSERT INTO authorized_guilds
                   (guild_id, authorized_at, granted_by, code_id)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                   authorized_at = excluded.authorized_at,
                   granted_by = excluded.granted_by,
                   code_id = excluded.code_id""",
            (guild_id, datetime.now(timezone.utc).isoformat(), str(granted_by), code_id),
        )
    AUTHORIZED_CACHE.add(guild_id)


def revoke_authorization(guild_id: int) -> bool:
    with _connect() as db:
        cursor = db.execute(
            "DELETE FROM authorized_guilds WHERE guild_id = ?", (guild_id,)
        )
    AUTHORIZED_CACHE.discard(guild_id)
    return cursor.rowcount > 0


# -- single-use codes -------------------------------------------------------
_PBKDF2_ROUNDS = 120_000


def hash_code(code: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_code(code: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", code.encode(), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def create_code(created_by: int, expiry_days: int) -> tuple[int, str]:
    """Return ``(code_id, plaintext)``. Only the salted hash is stored."""
    plaintext = "op_" + secrets.token_hex(16)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=expiry_days)
    with _connect() as db:
        cursor = db.execute(
            """INSERT INTO codes
                   (code_hash, created_by, created_at, expires_at)
               VALUES (?, ?, ?, ?)""",
            (hash_code(plaintext), created_by, now.isoformat(), expires.isoformat()),
        )
        code_id = cursor.lastrowid
    return code_id, plaintext


def redeem_code(code: str, guild_id: int, user_id: int) -> int | None:
    """Redeem a valid, unspent, unexpired code. Returns its ID or ``None``."""
    now = datetime.now(timezone.utc)
    with _connect() as db:
        rows = db.execute(
            "SELECT id, code_hash, expires_at, redeemed_at FROM codes"
        ).fetchall()
    code_id: int | None = None
    for row in rows:
        if row[3] is not None:
            continue
        try:
            if datetime.fromisoformat(row[2]) < now:
                continue
        except (ValueError, TypeError):
            continue
        if verify_code(code, row[1]):
            code_id = row[0]
            break
    if code_id is None:
        return None

    with _connect() as db:
        cursor = db.execute(
            """UPDATE codes SET redeemed_by = ?, redeemed_guild_id = ?,
                   redeemed_at = ?
               WHERE id = ? AND redeemed_at IS NULL""",
            (user_id, guild_id, now.isoformat(), code_id),
        )
        if cursor.rowcount != 1:  # spent between lookup and update
            return None
        db.execute(
            """INSERT INTO authorized_guilds
                   (guild_id, authorized_at, granted_by, code_id)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                   authorized_at = excluded.authorized_at,
                   granted_by = excluded.granted_by,
                   code_id = excluded.code_id""",
            (guild_id, now.isoformat(), f"code:{code_id}", code_id),
        )
    AUTHORIZED_CACHE.add(guild_id)
    return code_id
