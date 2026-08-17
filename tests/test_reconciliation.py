"""
test_reconciliation.py — Tests for reconciliation worker (Part C).

Covers:
  16. Delivery eventually becomes delivered (after polling confirms it)
  17. Delivery eventually becomes failed (after polling confirms it)
"""
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import Response

from app.database import db_context
from app.workers.reconciliation_worker import _check_dm_status


def _mock_resp(status_code, json_body=None, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_body or {}
    resp.headers = headers or {}
    return resp


@pytest.mark.asyncio
async def test_reconciliation_marks_delivered():
    """Test 16: GET /dm/{id} returns delivered → job status becomes 'delivered'."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, dm_id)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'k1', 'accepted', 'dm-123')"""
        )
        await db.commit()

    mock_client = AsyncMock()
    mock_client.get.return_value = _mock_resp(200, {"status": "delivered"})

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.services.retry_service.get_bucket",
                   lambda: AsyncMock(acquire=AsyncMock()))
        from app.services import retry_service
        original_get = retry_service.get_bucket
        retry_service.get_bucket = lambda: AsyncMock(acquire=AsyncMock())
        await _check_dm_status("dm-123", 1, mock_client)
        retry_service.get_bucket = original_get

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "delivered"


@pytest.mark.asyncio
async def test_reconciliation_marks_failed():
    """Test 17: GET /dm/{id} returns failed → job status becomes 'failed'."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, dm_id)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'k1', 'accepted', 'dm-456')"""
        )
        await db.commit()

    mock_client = AsyncMock()
    mock_client.get.return_value = _mock_resp(200, {"status": "failed"})

    from app.services import retry_service
    original_get = retry_service.get_bucket
    retry_service.get_bucket = lambda: AsyncMock(acquire=AsyncMock())
    await _check_dm_status("dm-456", 1, mock_client)
    retry_service.get_bucket = original_get

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "failed"


@pytest.mark.asyncio
async def test_reconciliation_leaves_queued_alone():
    """Jobs still 'queued' on PseudoGram side should stay 'accepted'."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'x', 'y')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, dm_id)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'k1', 'accepted', 'dm-789')"""
        )
        await db.commit()

    mock_client = AsyncMock()
    mock_client.get.return_value = _mock_resp(200, {"status": "queued"})

    from app.services import retry_service
    retry_service.get_bucket = lambda: AsyncMock(acquire=AsyncMock())
    await _check_dm_status("dm-789", 1, mock_client)

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "accepted"  # unchanged
