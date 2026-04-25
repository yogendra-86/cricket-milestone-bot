"""Async SQLite layer. Tables:
- users:         chat_id, platform (telegram/whatsapp), added_at
- subscriptions: chat_id, platform, match_id ('*' for all live)
- sent_events:   match_id, event_key, sent_at  (idempotency)
- last_xi:       team_id, match_id, xi_json   (for IN/OUT diff next match)
- match_state:   match_id, state_json         (poller snapshot)
"""
import json
import logging
import time
from typing import Iterable

import aiosqlite

from config import DB_PATH

log = logging.getLogger(__name__)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    chat_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    username TEXT,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, platform)
);

CREATE TABLE IF NOT EXISTS subscriptions (
    chat_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    match_id TEXT NOT NULL,
    PRIMARY KEY (chat_id, platform, match_id)
);

CREATE TABLE IF NOT EXISTS sent_events (
    match_id TEXT NOT NULL,
    event_key TEXT NOT NULL,
    sent_at INTEGER NOT NULL,
    PRIMARY KEY (match_id, event_key)
);

CREATE TABLE IF NOT EXISTS last_xi (
    team_id TEXT PRIMARY KEY,
    match_id TEXT NOT NULL,
    xi_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS match_state (
    match_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_subs_match ON subscriptions(match_id);
"""


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()
    log.info("DB initialized at %s", DB_PATH)


# ---------- Users & subscriptions ----------

async def add_user(chat_id: str, platform: str, username: str = "") -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(chat_id, platform, username, added_at) "
            "VALUES (?, ?, ?, ?)",
            (chat_id, platform, username, int(time.time())),
        )
        await db.commit()


async def add_subscription(chat_id: str, platform: str, match_id: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO subscriptions(chat_id, platform, match_id) "
            "VALUES (?, ?, ?)",
            (chat_id, platform, match_id),
        )
        await db.commit()


async def remove_subscription(chat_id: str, platform: str, match_id: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "DELETE FROM subscriptions WHERE chat_id=? AND platform=? AND match_id=?",
            (chat_id, platform, match_id),
        )
        await db.commit()
        return cur.rowcount


async def get_subscriptions_for_match(match_id: str) -> list[tuple[str, str]]:
    """Returns [(chat_id, platform), ...] for a given match.
    Includes both match-specific subscribers and '*' (all live) subscribers."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT DISTINCT chat_id, platform FROM subscriptions "
            "WHERE match_id = ? OR match_id = '*'",
            (match_id,),
        )
        return list(await cur.fetchall())


async def get_user_subscriptions(chat_id: str, platform: str) -> list[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT match_id FROM subscriptions WHERE chat_id=? AND platform=?",
            (chat_id, platform),
        )
        return [r[0] for r in await cur.fetchall()]


# ---------- Event dedup ----------

async def was_event_sent(match_id: str, event_key: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM sent_events WHERE match_id=? AND event_key=?",
            (match_id, event_key),
        )
        return (await cur.fetchone()) is not None


async def mark_event_sent(match_id: str, event_key: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO sent_events(match_id, event_key, sent_at) "
            "VALUES (?, ?, ?)",
            (match_id, event_key, int(time.time())),
        )
        await db.commit()


# ---------- XI history (for IN/OUT diff) ----------

async def get_last_xi(team_id: str) -> list[str] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT xi_json FROM last_xi WHERE team_id=?", (team_id,)
        )
        row = await cur.fetchone()
        return json.loads(row[0]) if row else None


async def save_xi(team_id: str, match_id: str, xi: Iterable[str]) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO last_xi(team_id, match_id, xi_json, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (team_id, match_id, json.dumps(list(xi)), int(time.time())),
        )
        await db.commit()


# ---------- Match state snapshot ----------

async def get_match_state(match_id: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT state_json FROM match_state WHERE match_id=?", (match_id,)
        )
        row = await cur.fetchone()
        return json.loads(row[0]) if row else None


async def save_match_state(match_id: str, state: dict) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO match_state(match_id, state_json, updated_at) "
            "VALUES (?, ?, ?)",
            (match_id, json.dumps(state), int(time.time())),
        )
        await db.commit()
