"""
test_webhook.py — Tests for POST /webhook endpoint.

Covers:
  3. Case-insensitive matching
  4. Keyword appearing anywhere in text
  5. Non-matching comment
  6. Duplicate event_id
  7. Same user commenting multiple times for same rule
  8. Different users with same rule
  9. Different rules for same user
  10. Concurrent duplicate events
  21. comment.deleted behavior
"""
import asyncio
import pytest
from httpx import AsyncClient

from app.database import db_context
from tests.conftest import make_webhook_payload


@pytest.mark.asyncio
async def test_webhook_accepted(client: AsyncClient):
    """Webhook returns 200 with accepted status."""
    payload = make_webhook_payload()
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"


@pytest.mark.asyncio
async def test_case_insensitive_matching(client: AsyncClient):
    """Test 3: Keyword match is case-insensitive."""
    # Create rule with lowercase keyword
    await client.post("/rules", json={"keyword": "promo", "dm_message": "Promo msg"})

    # Send comment with mixed case
    payload = make_webhook_payload(text="Check out our PROMO offer!")
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 200

    # Give background task time to run
    await asyncio.sleep(0.2)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 1


@pytest.mark.asyncio
async def test_keyword_anywhere_in_text(client: AsyncClient):
    """Test 4: Keyword can appear anywhere in comment text."""
    await client.post("/rules", json={"keyword": "deal", "dm_message": "Deal msg"})

    payload = make_webhook_payload(text="This is a great deal for everyone!")
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 200

    await asyncio.sleep(0.2)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 1


@pytest.mark.asyncio
async def test_non_matching_comment(client: AsyncClient):
    """Test 5: Comment that doesn't match any rule — no DM job created."""
    await client.post("/rules", json={"keyword": "exclusive", "dm_message": "Exclusive msg"})

    payload = make_webhook_payload(text="Just a normal comment with no keywords")
    resp = await client.post("/webhook", json=payload)
    assert resp.status_code == 200

    await asyncio.sleep(0.2)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 0


@pytest.mark.asyncio
async def test_duplicate_event_id(client: AsyncClient):
    """Test 6: Same event_id delivered twice — only one DM job created."""
    await client.post("/rules", json={"keyword": "sale", "dm_message": "Sale msg"})

    payload = make_webhook_payload(event_id="dup-event", text="Big sale today!")

    r1 = await client.post("/webhook", json=payload)
    r2 = await client.post("/webhook", json=payload)

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate"

    await asyncio.sleep(0.3)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 1  # Only one job, not two


@pytest.mark.asyncio
async def test_same_user_same_rule_twice(client: AsyncClient):
    """Test 7: Same user commenting twice matching same rule → second is duplicate."""
    r = await client.post("/rules", json={"keyword": "offer", "dm_message": "Offer msg"})
    rule_id = r.json()["rule_id"]

    # First comment from user-1
    p1 = make_webhook_payload(
        event_id="evt-a", comment_id="cmt-a",
        user_id="user-1", text="Great offer!"
    )
    await client.post("/webhook", json=p1)

    # Second comment from same user
    p2 = make_webhook_payload(
        event_id="evt-b", comment_id="cmt-b",
        user_id="user-1", text="Another offer here"
    )
    await client.post("/webhook", json=p2)

    await asyncio.sleep(0.3)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            jobs = await cur.fetchone()
        async with db.execute(
            "SELECT value FROM stats_counters WHERE key='duplicates_blocked'"
        ) as cur:
            dup = await cur.fetchone()

    assert jobs["cnt"] == 1       # Only one DM job
    assert dup["value"] == 1      # One duplicate blocked


@pytest.mark.asyncio
async def test_different_users_same_rule(client: AsyncClient):
    """Test 8: Two different users matching same rule → two separate DM jobs."""
    await client.post("/rules", json={"keyword": "launch", "dm_message": "Launch msg"})

    p1 = make_webhook_payload(
        event_id="evt-u1", comment_id="cmt-u1",
        user_id="user-1", text="Exciting launch!"
    )
    p2 = make_webhook_payload(
        event_id="evt-u2", comment_id="cmt-u2",
        user_id="user-2", text="Love this launch"
    )

    await client.post("/webhook", json=p1)
    await client.post("/webhook", json=p2)

    await asyncio.sleep(0.3)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 2


@pytest.mark.asyncio
async def test_different_rules_same_user(client: AsyncClient):
    """Test 9: One user matches two different rules → two DM jobs."""
    await client.post("/rules", json={"keyword": "free", "dm_message": "Free msg"})
    await client.post("/rules", json={"keyword": "bonus", "dm_message": "Bonus msg"})

    # Comment matches both rules
    payload = make_webhook_payload(text="Get a free bonus today!")
    await client.post("/webhook", json=payload)

    await asyncio.sleep(0.3)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 2


@pytest.mark.asyncio
async def test_concurrent_duplicate_events(client: AsyncClient):
    """Test 10: Many concurrent identical events → exactly one DM job."""
    await client.post("/rules", json={"keyword": "win", "dm_message": "Win msg"})
    payload = make_webhook_payload(event_id="concurrent-evt", text="You can win!")

    # Send 10 simultaneous requests
    tasks = [client.post("/webhook", json=payload) for _ in range(10)]
    responses = await asyncio.gather(*tasks)

    # All return 200
    for r in responses:
        assert r.status_code == 200

    await asyncio.sleep(0.5)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    assert row["cnt"] == 1  # Exactly one, not 10


@pytest.mark.asyncio
async def test_comment_deleted_cancels_pending_job(client: AsyncClient):
    """Test 21: comment.deleted after comment.created cancels pending DM job."""
    await client.post("/rules", json={"keyword": "delete", "dm_message": "Delete msg"})

    # First: comment created
    p_create = make_webhook_payload(
        event_id="evt-del-1", event_type="comment.created",
        comment_id="cmt-del", text="to be deleted"
    )
    await client.post("/webhook", json=p_create)
    await asyncio.sleep(0.2)

    # Then: comment deleted
    p_delete = make_webhook_payload(
        event_id="evt-del-2", event_type="comment.deleted",
        comment_id="cmt-del", text=None
    )
    await client.post("/webhook", json=p_delete)
    await asyncio.sleep(0.2)

    async with db_context() as db:
        async with db.execute(
            "SELECT status FROM dm_jobs WHERE comment_id='cmt-del'"
        ) as cur:
            row = await cur.fetchone()

    # Job should be cancelled (or never sent)
    if row:
        assert row["status"] == "cancelled"


@pytest.mark.asyncio
async def test_comment_deleted_before_created(client: AsyncClient):
    """Test 21b: comment.deleted arrives before comment.created → no DM sent."""
    await client.post("/rules", json={"keyword": "early", "dm_message": "Early msg"})

    # Delete arrives first
    p_delete = make_webhook_payload(
        event_id="evt-early-del", event_type="comment.deleted",
        comment_id="cmt-early"
    )
    await client.post("/webhook", json=p_delete)
    await asyncio.sleep(0.1)

    # Create arrives after
    p_create = make_webhook_payload(
        event_id="evt-early-create", event_type="comment.created",
        comment_id="cmt-early", text="early keyword"
    )
    await client.post("/webhook", json=p_create)
    await asyncio.sleep(0.3)

    async with db_context() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM dm_jobs") as cur:
            row = await cur.fetchone()
    # No job should be created (or it should be cancelled)
    async with db_context() as db:
        async with db.execute(
            "SELECT status FROM dm_jobs WHERE comment_id='cmt-early'"
        ) as cur:
            job = await cur.fetchone()

    if job:
        assert job["status"] in ("cancelled",)
