"""
dm_service.py — Creating durable DM jobs and handling the mock API send call.

Key design:
- A DM job row represents one intent to send a DM: (rule_id, user_id).
- UNIQUE(rule_id, user_id) in the DB prevents the same DM from ever being
  created twice, even under concurrent inserts — the second INSERT OR IGNORE
  simply does nothing.
- The idempotency_key is sent to the mock API so that if we retry an
  already-accepted request, the API won't create a duplicate DM on their end.
"""
import hashlib
import logging
import time
from typing import Optional

import aiosqlite

logger = logging.getLogger(__name__)


def _make_idempotency_key(rule_id: int, user_id: str) -> str:
    """Deterministic key for (rule_id, user_id) pair."""
    raw = f"{rule_id}:{user_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


async def create_dm_job(
    db: aiosqlite.Connection,
    rule_id: int,
    user_id: str,
    comment_id: str,
    message: str,
) -> bool:
    """
    Insert a DM job if one doesn't already exist for (rule_id, user_id).

    Returns:
        True  → job created (new).
        False → duplicate; job already exists (increment duplicates_blocked).

    INSERT OR IGNORE means: if the UNIQUE(rule_id, user_id) constraint fires,
    do nothing and return rowcount=0. This is the atomic dedup gate.
    """
    key = _make_idempotency_key(rule_id, user_id)
    cursor = await db.execute(
        """
        INSERT OR IGNORE INTO dm_jobs
            (rule_id, user_id, comment_id, message, idempotency_key,
             status, attempts, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)
        """,
        (rule_id, user_id, comment_id, message, key, time.time(), time.time()),
    )
    # Don't commit here — caller commits after also updating stats_counters
    is_new = cursor.rowcount > 0
    return is_new


async def increment_duplicates_blocked(db: aiosqlite.Connection) -> None:
    """Atomically increment the duplicates_blocked counter."""
    await db.execute(
        "UPDATE stats_counters SET value = value + 1 WHERE key = 'duplicates_blocked'"
    )
