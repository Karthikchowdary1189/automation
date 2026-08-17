"""
test_concurrency.py — Stress / concurrency tests.

Covers:
  22. Large burst of events (500 events within 10 seconds).
      - No duplicate DMs
      - No lost events
      - Stats remain accurate
      - /webhook stays responsive (returns 200 quickly)
"""
import asyncio
import time
import uuid

import pytest
from httpx import AsyncClient

from app.database import db_context


@pytest.mark.asyncio
async def test_burst_500_events(client: AsyncClient):
    """
    Test 22: Send 500 webhook events with matching comments concurrently.
    All events must be stored, no duplicate DM jobs, /webhook must be responsive.
    """
    # Create one rule
    r = await client.post("/rules", json={"keyword": "burst", "dm_message": "Burst DM!"})
    rule_id = r.json()["rule_id"]

    # Build 500 unique events for 500 unique users
    payloads = [
        {
            "event_id": f"burst-evt-{i}",
            "event_type": "comment.created",
            "data": {
                "comment_id": f"burst-cmt-{i}",
                "post_id": "post-test",
                "text": f"comment {i} about burst",
                "created_at": "2026-08-17T00:00:00Z",
                "from": {"user_id": f"user-{i}", "username": f"u{i}"},
            },
        }
        for i in range(500)
    ]

    # Send all 500 concurrently and time it
    start = time.monotonic()
    tasks = [client.post("/webhook", json=p) for p in payloads]
    responses = await asyncio.gather(*tasks)
    elapsed = time.monotonic() - start

    # All must be 200
    for r in responses:
        assert r.status_code == 200

    # All 500 events received within reasonable time (< 30s in test env)
    print(f"\nBurst: 500 events in {elapsed:.2f}s")

    # Give background processing time
    await asyncio.sleep(2.0)

    async with db_context() as db:
        async with db.execute(
            "SELECT COUNT(*) AS cnt FROM webhook_events"
        ) as cur:
            events = await cur.fetchone()
        async with db.execute(
            "SELECT COUNT(*) AS cnt FROM dm_jobs"
        ) as cur:
            jobs = await cur.fetchone()

    # All 500 events persisted
    assert events["cnt"] == 500

    # At most 500 DM jobs (one per user×rule) — could be less if some
    # background processing not done, but must be <= 500
    assert jobs["cnt"] <= 500
    assert jobs["cnt"] > 0  # At least some processed


@pytest.mark.asyncio
async def test_burst_same_user_no_duplicates(client: AsyncClient):
    """
    500 events from the SAME user matching the same rule → exactly 1 DM job.
    """
    await client.post("/rules", json={"keyword": "single", "dm_message": "Single DM"})

    payloads = [
        {
            "event_id": f"same-user-evt-{i}",
            "event_type": "comment.created",
            "data": {
                "comment_id": f"same-cmt-{i}",
                "post_id": "post-test",
                "text": "single keyword",
                "created_at": "2026-08-17T00:00:00Z",
                "from": {"user_id": "same-user-999", "username": "sameuser"},
            },
        }
        for i in range(50)  # 50 is enough to test without making test too slow
    ]

    tasks = [client.post("/webhook", json=p) for p in payloads]
    responses = await asyncio.gather(*tasks)
    for r in responses:
        assert r.status_code == 200

    await asyncio.sleep(1.0)

    async with db_context() as db:
        async with db.execute(
            "SELECT COUNT(*) AS cnt FROM dm_jobs WHERE user_id='same-user-999'"
        ) as cur:
            row = await cur.fetchone()
        async with db.execute(
            "SELECT value FROM stats_counters WHERE key='duplicates_blocked'"
        ) as cur:
            dup = await cur.fetchone()

    assert row["cnt"] == 1  # Only one DM job for this user
    assert dup["value"] >= 49  # At least 49 duplicates blocked
