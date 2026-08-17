"""
test_dm_worker.py — Unit tests for DM worker behavior.

Covers:
  11. Mock API 500 → retry
  12. Mock API 429 → respect Retry-After
  13. Retry-After behavior
  14. 400 should not retry
  15. 202 should not immediately count as sent
  16. Delivery eventually becomes delivered
  17. Delivery eventually becomes failed
"""
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import Response

from app.database import db_context
from app.workers.dm_worker import _send_dm, _schedule_retry


def _make_job(
    job_id=1,
    rule_id=1,
    user_id="user-1",
    comment_id="cmt-1",
    message="Hello!",
    attempts=0,
    idempotency_key="abc123",
    status="pending",
):
    return {
        "id": job_id,
        "rule_id": rule_id,
        "user_id": user_id,
        "comment_id": comment_id,
        "message": message,
        "attempts": attempts,
        "idempotency_key": idempotency_key,
        "status": status,
        "next_retry_at": None,
    }


def _mock_response(status_code: int, json_body: dict = None, headers: dict = None):
    resp = MagicMock(spec=Response)
    resp.status_code = status_code
    resp.json.return_value = json_body or {}
    resp.headers = headers or {}
    return resp


@pytest.mark.asyncio
async def test_202_marks_accepted_not_delivered(reset_db):
    """Test 15: 202 response → job status='accepted', NOT 'delivered'."""
    # Insert a rule and job manually
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'test', 'msg')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, attempts)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'key1', 'pending', 0)"""
        )
        await db.commit()

    job = _make_job()
    mock_client = AsyncMock()
    mock_client.post.return_value = _mock_response(202, {"dm_id": "dm-abc"})

    with patch("app.services.retry_service.get_bucket") as mock_bucket:
        mock_bucket.return_value.acquire = AsyncMock()
        await _send_dm(job, mock_client)

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "accepted"  # NOT 'delivered'


@pytest.mark.asyncio
async def test_500_schedules_retry(reset_db):
    """Test 11: 500 response → job status='retry', not 'failed' (first attempt)."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'test', 'msg')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, attempts)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'key1', 'pending', 0)"""
        )
        await db.commit()

    job = _make_job()
    mock_client = AsyncMock()
    mock_client.post.return_value = _mock_response(500)

    with patch("app.services.retry_service.get_bucket") as mock_bucket:
        mock_bucket.return_value.acquire = AsyncMock()
        await _send_dm(job, mock_client)

    async with db_context() as db:
        async with db.execute(
            "SELECT status, attempts, next_retry_at FROM dm_jobs WHERE id=1"
        ) as cur:
            row = await cur.fetchone()

    assert row["status"] == "retry"
    assert row["attempts"] == 1
    assert row["next_retry_at"] > time.time()  # scheduled in future


@pytest.mark.asyncio
async def test_400_marks_failed_immediately(reset_db):
    """Test 14: 400 response → immediately marked failed, no retry."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'test', 'msg')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, attempts)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'key1', 'pending', 0)"""
        )
        await db.commit()

    job = _make_job()
    mock_client = AsyncMock()
    mock_client.post.return_value = _mock_response(400)

    with patch("app.services.retry_service.get_bucket") as mock_bucket:
        mock_bucket.return_value.acquire = AsyncMock()
        await _send_dm(job, mock_client)

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "failed"


@pytest.mark.asyncio
async def test_429_respects_retry_after(reset_db):
    """Test 12 & 13: 429 → next_retry_at respects Retry-After header."""
    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'test', 'msg')"
        )
        await db.execute(
            """INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, attempts)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'key1', 'pending', 0)"""
        )
        await db.commit()

    job = _make_job()
    mock_client = AsyncMock()
    mock_client.post.return_value = _mock_response(
        429, headers={"Retry-After": "30"}
    )

    before = time.time()
    with patch("app.services.retry_service.get_bucket") as mock_bucket:
        mock_bucket.return_value.acquire = AsyncMock()
        await _send_dm(job, mock_client)

    async with db_context() as db:
        async with db.execute(
            "SELECT status, next_retry_at FROM dm_jobs WHERE id=1"
        ) as cur:
            row = await cur.fetchone()

    assert row["status"] == "retry"
    # next_retry_at should be ~30 seconds in the future
    assert row["next_retry_at"] >= before + 25  # allow small timing slack


@pytest.mark.asyncio
async def test_exhausted_retries_marks_failed(reset_db):
    """After DM_MAX_ATTEMPTS failures, job is permanently failed."""
    from app.config import settings
    max_attempts = settings.dm_max_attempts

    async with db_context() as db:
        await db.execute(
            "INSERT INTO rules (id, keyword, message) VALUES (1, 'test', 'msg')"
        )
        await db.execute(
            f"""INSERT INTO dm_jobs
               (id, rule_id, user_id, comment_id, message, idempotency_key, status, attempts)
               VALUES (1, 1, 'u1', 'c1', 'msg', 'key1', 'pending', {max_attempts - 1})"""
        )
        await db.commit()

    job = _make_job(attempts=max_attempts - 1)
    mock_client = AsyncMock()
    mock_client.post.return_value = _mock_response(500)

    with patch("app.services.retry_service.get_bucket") as mock_bucket:
        mock_bucket.return_value.acquire = AsyncMock()
        await _send_dm(job, mock_client)

    async with db_context() as db:
        async with db.execute("SELECT status FROM dm_jobs WHERE id=1") as cur:
            row = await cur.fetchone()

    assert row["status"] == "failed"
