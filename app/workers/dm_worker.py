"""
dm_worker.py — Background worker that processes DM jobs from the database.

Loop every DM_WORKER_INTERVAL seconds:
  1. Pick all jobs with status='pending' OR status='retry' where next_retry_at <= now.
  2. For each job, acquire a rate-limit token, then POST to /v1/dm/send.
  3. Handle responses:
     - 202 → mark 'accepted', store dm_id.  Not counted as sent yet.
     - 400 → mark 'failed' immediately (don't retry malformed requests).
     - 429 → read Retry-After, schedule retry.
     - 500 → exponential backoff retry (up to DM_MAX_ATTEMPTS).
     - Other → treat as transient, retry.
  4. After DM_MAX_ATTEMPTS failures, mark 'failed'.

Why loop-based instead of push-based?
  SQLite doesn't support pub/sub. A polling loop is simple, reliable,
  and survives restarts (jobs are durable in DB).
"""
import asyncio
import logging
import time
from typing import Optional

import httpx

from app.config import settings
from app.database import db_context
from app.services.retry_service import get_bucket

logger = logging.getLogger(__name__)

# Exponential backoff base (seconds). Attempt 1→2s, 2→4s, 3→8s, 4→16s, 5→32s
_BACKOFF_BASE = 2


def _backoff(attempt: int) -> float:
    """Return wait seconds for the given attempt number (1-based)."""
    return min(_BACKOFF_BASE ** attempt, 120)  # cap at 2 minutes


async def _send_dm(job: dict, client: httpx.AsyncClient) -> None:
    """
    Attempt to send one DM job. Updates DB status in-place.

    job: dict-like row from dm_jobs table.
    """
    job_id = job["id"]
    attempt = job["attempts"] + 1

    # Acquire rate-limit token before making any API call
    await get_bucket().acquire()

    headers = {
        "X-API-Key": settings.pseudogram_api_key,
        "Idempotency-Key": job["idempotency_key"],
        "Content-Type": "application/json",
    }
    payload = {
        "recipient_user_id": job["user_id"],
        "message": job["message"],
        "comment_id": job["comment_id"],
    }

    try:
        resp = await client.post(
            f"{settings.pseudogram_base_url}/v1/dm/send",
            json=payload,
            headers=headers,
            timeout=15.0,
        )
    except Exception as exc:
        logger.warning("DM job %s: network error attempt %s: %s", job_id, attempt, exc)
        await _schedule_retry(job_id, attempt)
        return

    logger.info("DM job %s attempt %s → HTTP %s", job_id, attempt, resp.status_code)

    if resp.status_code == 202:
        data = resp.json()
        dm_id = data.get("dm_id") or data.get("id")
        async with db_context() as db:
            await db.execute(
                """
                UPDATE dm_jobs
                SET status='accepted', dm_id=?, attempts=?, updated_at=?
                WHERE id=?
                """,
                (dm_id, attempt, time.time(), job_id),
            )
            await db.commit()
        logger.info("DM job %s accepted by API, dm_id=%s", job_id, dm_id)

    elif resp.status_code == 429:
        retry_after = float(resp.headers.get("Retry-After", 60))
        next_retry = time.time() + retry_after
        async with db_context() as db:
            await db.execute(
                """
                UPDATE dm_jobs
                SET status='retry', attempts=?, next_retry_at=?, updated_at=?
                WHERE id=?
                """,
                (attempt, next_retry, time.time(), job_id),
            )
            await db.commit()
        logger.warning(
            "DM job %s: 429 rate limited, retry after %.0fs", job_id, retry_after
        )

    elif resp.status_code == 400:
        # Don't retry — bad request is our bug, not a transient failure
        async with db_context() as db:
            await db.execute(
                """
                UPDATE dm_jobs
                SET status='failed', attempts=?, updated_at=?
                WHERE id=?
                """,
                (attempt, time.time(), job_id),
            )
            await db.commit()
        logger.error("DM job %s: 400 Bad Request — marked failed (no retry)", job_id)

    elif resp.status_code >= 500:
        await _schedule_retry(job_id, attempt)

    else:
        # Unexpected status — treat as transient
        logger.warning("DM job %s: unexpected status %s", job_id, resp.status_code)
        await _schedule_retry(job_id, attempt)


async def _schedule_retry(job_id: int, attempt: int) -> None:
    """Mark job for retry with exponential backoff, or fail if exhausted."""
    async with db_context() as db:
        if attempt >= settings.dm_max_attempts:
            await db.execute(
                """
                UPDATE dm_jobs
                SET status='failed', attempts=?, updated_at=?
                WHERE id=?
                """,
                (attempt, time.time(), job_id),
            )
            await db.commit()
            logger.error("DM job %s: exhausted %s attempts — marked failed", job_id, attempt)
        else:
            next_retry = time.time() + _backoff(attempt)
            await db.execute(
                """
                UPDATE dm_jobs
                SET status='retry', attempts=?, next_retry_at=?, updated_at=?
                WHERE id=?
                """,
                (attempt, next_retry, time.time(), job_id),
            )
            await db.commit()
            logger.info(
                "DM job %s: scheduled retry #%s in %.0fs",
                job_id, attempt + 1, _backoff(attempt),
            )


async def _process_pending_jobs(client: httpx.AsyncClient) -> None:
    """Pick up all due jobs and process them concurrently (bounded)."""
    now = time.time()
    async with db_context() as db:
        async with db.execute(
            """
            SELECT id, rule_id, user_id, comment_id, message,
                   idempotency_key, status, attempts, next_retry_at
            FROM dm_jobs
            WHERE status IN ('pending', 'retry')
              AND (next_retry_at IS NULL OR next_retry_at <= ?)
            ORDER BY created_at
            LIMIT 50
            """,
            (now,),
        ) as cur:
            jobs = [dict(row) for row in await cur.fetchall()]

    if not jobs:
        return

    logger.debug("DM worker: processing %s jobs", len(jobs))

    # Process jobs with limited concurrency to avoid rate-limit hammering.
    # We process sequentially within a single tick to respect the bucket.
    for job in jobs:
        await _send_dm(job, client)


async def run_dm_worker() -> None:
    """
    Infinite loop: poll DB for pending DM jobs and process them.
    Runs as a background asyncio task started in app lifespan.
    """
    logger.info("DM worker started (interval=%.1fs)", settings.dm_worker_interval)
    async with httpx.AsyncClient() as client:
        while True:
            try:
                await _process_pending_jobs(client)
            except Exception as exc:
                logger.exception("DM worker: unexpected error: %s", exc)
            await asyncio.sleep(settings.dm_worker_interval)
