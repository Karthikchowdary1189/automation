"""
database.py — Async SQLite engine + session factory, schema creation, WAL mode.

Why aiosqlite / async:
  FastAPI is async; using an async DB driver lets us await DB operations
  without blocking the event loop, keeping the webhook endpoint fast.

Why WAL mode:
  SQLite's default journal mode serialises ALL writes. WAL allows concurrent
  readers + one writer, drastically improving throughput under burst load.

Why busy_timeout=30000 (30 seconds):
  Under high concurrency with 500 events, writers queue briefly instead of
  raising "database is locked" immediately. 30s gives plenty of headroom.

Why no asyncio.Lock at module level:
  asyncio primitives are bound to the event loop that was running when they
  were created. In tests, each test can get a new event loop. Module-level
  locks created at import time would be "bound to a different event loop"
  in subsequent tests. Instead, we rely on SQLite's own locking via WAL +
  busy_timeout, which is correct and simpler.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

import aiosqlite

from app.config import settings

logger = logging.getLogger(__name__)

# Extract the file path from the URL (strip "sqlite+aiosqlite:///")
_DB_PATH = settings.database_url.replace("sqlite+aiosqlite:///", "")

# Initialization guard — module-level bool + lazy lock
_initialized = False
_init_lock: asyncio.Lock | None = None


def _get_init_lock() -> asyncio.Lock:
    """Return (or create) the init lock for the current event loop."""
    global _init_lock
    # If no lock exists yet, or the lock belongs to a dead/different loop,
    # create a fresh one. We detect stale locks by checking if the lock
    # belongs to the currently running loop.
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if _init_lock is None:
        _init_lock = asyncio.Lock()
    else:
        # Check if lock is for a different loop (common in tests)
        try:
            lock_loop = _init_lock._loop  # internal asyncio attr
            if lock_loop is not None and lock_loop is not running_loop:
                _init_lock = asyncio.Lock()
        except AttributeError:
            pass  # If internal attr doesn't exist, keep existing lock

    return _init_lock


async def get_db() -> aiosqlite.Connection:
    """
    Open a new aiosqlite connection with WAL mode and row_factory set to
    aiosqlite.Row (lets us access columns by name like row["status"]).

    Usage:
        async with get_db() as db:
            await db.execute(...)
    """
    conn = await aiosqlite.connect(_DB_PATH)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL")
    # 30s busy timeout — handles 500 concurrent writers gracefully
    await conn.execute("PRAGMA busy_timeout=30000")
    await conn.execute("PRAGMA foreign_keys=ON")
    # Synchronous mode NORMAL: good balance of safety and performance
    await conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@asynccontextmanager
async def db_context():
    """Async context manager that opens and closes a connection automatically."""
    conn = await get_db()
    try:
        yield conn
    finally:
        await conn.close()


async def init_db() -> None:
    """
    Create all tables and indexes if they do not exist.
    Called once at application startup.
    Safe to call multiple times (idempotent due to IF NOT EXISTS).
    """
    global _initialized
    lock = _get_init_lock()
    async with lock:
        if _initialized:
            return
        async with db_context() as db:
            await db.executescript("""
                -- ── Rules ────────────────────────────────────────────────────
                CREATE TABLE IF NOT EXISTS rules (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    keyword     TEXT    NOT NULL,
                    message     TEXT    NOT NULL,
                    created_at  REAL    NOT NULL DEFAULT (unixepoch('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_rules_keyword ON rules(keyword);

                -- ── Webhook events ────────────────────────────────────────────
                -- event_id is PRIMARY KEY → second INSERT of same event_id fails
                -- atomically, preventing duplicate processing.
                CREATE TABLE IF NOT EXISTS webhook_events (
                    event_id    TEXT PRIMARY KEY,
                    event_type  TEXT NOT NULL,
                    comment_id  TEXT,
                    user_id     TEXT,
                    username    TEXT,
                    text        TEXT,
                    received_at REAL NOT NULL DEFAULT (unixepoch('now')),
                    processed   INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_events_comment ON webhook_events(comment_id);

                -- ── Deleted comments ──────────────────────────────────────────
                -- Lets us cancel pending DM jobs when a deletion arrives.
                CREATE TABLE IF NOT EXISTS deleted_comments (
                    comment_id  TEXT PRIMARY KEY,
                    deleted_at  REAL NOT NULL DEFAULT (unixepoch('now'))
                );

                -- ── DM jobs ───────────────────────────────────────────────────
                -- idempotency_key is sha256(rule_id:user_id) → unique per rule×user.
                -- UNIQUE (rule_id, user_id) prevents the same rule from being sent
                -- to the same user twice, even under concurrent inserts.
                CREATE TABLE IF NOT EXISTS dm_jobs (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_id          INTEGER NOT NULL REFERENCES rules(id),
                    user_id          TEXT    NOT NULL,
                    comment_id       TEXT,
                    message          TEXT    NOT NULL,
                    idempotency_key  TEXT    NOT NULL UNIQUE,
                    status           TEXT    NOT NULL DEFAULT 'pending',
                    dm_id            TEXT,
                    attempts         INTEGER NOT NULL DEFAULT 0,
                    next_retry_at    REAL,
                    created_at       REAL    NOT NULL DEFAULT (unixepoch('now')),
                    updated_at       REAL    NOT NULL DEFAULT (unixepoch('now')),
                    UNIQUE(rule_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_dm_jobs_status      ON dm_jobs(status);
                CREATE INDEX IF NOT EXISTS idx_dm_jobs_next_retry  ON dm_jobs(next_retry_at);
                CREATE INDEX IF NOT EXISTS idx_dm_jobs_dm_id       ON dm_jobs(dm_id);
                CREATE INDEX IF NOT EXISTS idx_dm_jobs_comment     ON dm_jobs(comment_id);

                -- ── Stats counter ─────────────────────────────────────────────
                -- duplicates_blocked has no corresponding dm_job row, so we
                -- track it as a single incrementable counter here.
                CREATE TABLE IF NOT EXISTS stats_counters (
                    key   TEXT PRIMARY KEY,
                    value INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO stats_counters(key, value)
                VALUES ('duplicates_blocked', 0);
                -- Persistent rolling-window limiter for the PseudoGram API.
                CREATE TABLE IF NOT EXISTS api_rate_limit_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    called_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_api_rate_limit_calls_called_at
                    ON api_rate_limit_calls(called_at);
            """)
            await db.commit()
        _initialized = True
        logger.info("Database initialised at %s", _DB_PATH)
