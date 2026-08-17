"""
conftest.py — Shared pytest fixtures.

Key design:
- asyncio_default_fixture_loop_scope = "session" in pyproject.toml means
  ALL async fixtures share one event loop for the entire test session.
- This is essential because aiosqlite creates a background thread per
  connection that holds a reference to the event loop. If the loop is
  recreated between tests, aiosqlite's thread tries to callback on a
  closed loop and raises RuntimeError.
- We initialize the DB once, then wipe table data between tests.
"""
import hashlib
import hmac
import json
import os
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport

# ── Env override BEFORE any app imports ──────────────────────────────────────
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_linkplease.db"
os.environ["PSEUDOGRAM_API_KEY"] = "test-api-key"
os.environ["VERIFY_SIGNATURE"] = "false"
os.environ["DM_WORKER_INTERVAL"] = "999"              # workers don't auto-run in tests
os.environ["RECONCILIATION_WORKER_INTERVAL"] = "999"

from app.main import app
from app.database import init_db, db_context


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _init_db_once():
    """Initialize the database schema exactly once for the whole test session."""
    from app import database as db_module
    db_module._initialized = False
    await init_db()


@pytest_asyncio.fixture(autouse=True)
async def reset_db(_init_db_once):
    """Wipe all rows before each test for isolation. Also reset module state."""
    # Reset database module state so init_db checks the current loop
    import app.database as db_module
    db_module._initialized = False
    db_module._init_lock = None
    # Re-initialize (schema already exists, just re-sets _initialized=True)
    await init_db()

    # Reset semaphore state so webhook module gets a fresh one for this loop
    import app.routes.webhook as wh_module
    wh_module._semaphore_state = None

    async with db_context() as db:
        await db.execute("DELETE FROM dm_jobs")
        await db.execute("DELETE FROM webhook_events")
        await db.execute("DELETE FROM deleted_comments")
        await db.execute("DELETE FROM rules")
        await db.execute(
            "UPDATE stats_counters SET value=0 WHERE key='duplicates_blocked'"
        )
        await db.commit()
    yield


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Async ASGI test client — no real HTTP, no real server."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


# ── Payload helpers ───────────────────────────────────────────────────────────

def make_webhook_payload(
    event_id: str = "evt-1",
    event_type: str = "comment.created",
    comment_id: str = "cmt-1",
    user_id: str = "user-1",
    username: str = "alice",
    text: str = "hello world",
) -> dict:
    data = {"comment_id": comment_id}
    if event_type == "comment.created":
        data.update({
            "post_id": "post-test",
            "text": text,
            "created_at": "2026-08-17T00:00:00.000Z",
            "from": {"user_id": user_id, "username": username},
        })
    return {
        "event_id": event_id,
        "event_type": event_type,
        "sent_at": "2026-08-17T00:00:00.000Z",
        "data": data,
    }


def make_signature(payload: dict, secret: str = "test-api-key") -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return f"sha256={sig}"
