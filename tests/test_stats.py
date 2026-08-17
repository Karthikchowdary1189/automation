"""
test_stats.py — Tests for GET /stats endpoint.

Covers:
  16. Delivery eventually becomes delivered → sent increments
  17. Delivery eventually becomes failed → failed increments
  18. Stats accuracy
"""
import asyncio
import time

import pytest
from httpx import AsyncClient

from app.database import db_context


@pytest.mark.asyncio
async def test_stats_initial(client: AsyncClient):
    """GET /stats returns zeros on fresh DB."""
    resp = await client.get("/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {"sent": 0, "failed": 0, "queued": 0, "duplicates_blocked": 0}


@pytest.mark.asyncio
async def test_stats_queued_counts_pending(client: AsyncClient):
    """Test 18: pending/retry/accepted jobs show in queued."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (rule_id, user_id, comment_id, message, idempotency_key, status)
               VALUES (1, 'u1', 'c1', 'msg', 'k1', 'pending')"""
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (rule_id, user_id, comment_id, message, idempotency_key, status)
               VALUES (1, 'u2', 'c2', 'msg', 'k2', 'accepted')"""
        )
        await db.commit()

    resp = await client.get("/stats")
    data = resp.json()
    assert data["queued"] == 2
    assert data["sent"] == 0
    assert data["failed"] == 0


@pytest.mark.asyncio
async def test_stats_delivered_counts_as_sent(client: AsyncClient):
    """Test 16: delivered jobs count as sent."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (rule_id, user_id, comment_id, message, idempotency_key, status)
               VALUES (1, 'u1', 'c1', 'msg', 'k1', 'delivered')"""
        )
        await db.commit()

    resp = await client.get("/stats")
    data = resp.json()
    assert data["sent"] == 1
    assert data["queued"] == 0


@pytest.mark.asyncio
async def test_stats_failed_counts_correctly(client: AsyncClient):
    """Test 17: failed jobs count as failed."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (rule_id, user_id, comment_id, message, idempotency_key, status)
               VALUES (1, 'u1', 'c1', 'msg', 'k1', 'failed')"""
        )
        await db.commit()

    resp = await client.get("/stats")
    data = resp.json()
    assert data["failed"] == 1
    assert data["sent"] == 0


@pytest.mark.asyncio
async def test_stats_duplicates_blocked(client: AsyncClient):
    """Test 18: duplicates_blocked counter is accurate after webhook dedup."""
    # Create a rule and trigger duplicate
    r = await client.post("/rules", json={"keyword": "offer", "dm_message": "msg"})

    # Two events from same user → one duplicate blocked
    from tests.conftest import make_webhook_payload

    p1 = make_webhook_payload(event_id="s-evt-1", comment_id="s-c1",
                               user_id="u1", text="nice offer")
    p2 = make_webhook_payload(event_id="s-evt-2", comment_id="s-c2",
                               user_id="u1", text="another offer")

    await client.post("/webhook", json=p1)
    await client.post("/webhook", json=p2)
    await asyncio.sleep(0.3)

    resp = await client.get("/stats")
    data = resp.json()
    assert data["duplicates_blocked"] == 1


@pytest.mark.asyncio
async def test_stats_mixed_scenario(client: AsyncClient):
    """Test 18: Mixed states all count correctly."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        # 2 delivered, 1 failed, 1 pending, 1 accepted
        for i, (uid, st) in enumerate([
            ("u1", "delivered"), ("u2", "delivered"),
            ("u3", "failed"), ("u4", "pending"), ("u5", "accepted")
        ]):
            await db.execute(
                f"""INSERT INTO dm_jobs
                   (rule_id, user_id, comment_id, message, idempotency_key, status)
                   VALUES (1, '{uid}', 'c{i}', 'msg', 'k{i}', '{st}')"""
            )
        await db.execute(
            "UPDATE stats_counters SET value=5 WHERE key='duplicates_blocked'"
        )
        await db.commit()

    resp = await client.get("/stats")
    data = resp.json()
    assert data["sent"] == 2
    assert data["failed"] == 1
    assert data["queued"] == 2   # pending + accepted
    assert data["duplicates_blocked"] == 5
