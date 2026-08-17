"""
reconciliation_worker.py — Part C: Poll GET /v1/dm/{dm_id} to confirm delivery.

After /v1/dm/send returns 202 (accepted/queued), we don't know if the DM
was actually delivered. This worker periodically polls the status endpoint
and updates job status accordingly:

  queued    → keep polling
  delivered → mark job 'delivered' (counts as sent in /stats)
  failed    → mark job 'failed' (counts as failed in /stats)

Why is this important?
  ~15% of accepted DMs eventually fail. Without reconciliation, /stats would
  count them as "queued" indefinitely, making our stats wrong.

Rate limiting: Each GET /v1/dm/{dm_id} call consumes a token from the
shared rate-limit bucket, so we don't exceed 10 req/60s.
"""
import asyncio
import logging
import time

import httpx

from app.config import settings
from app.database import db_context
from app.services.retry_service import get_bucket

logger = logging.getLogger(__name__)


async def _check_dm_status(dm_id: str, job_id: int, client: httpx.AsyncClient) -> None:
    """Poll GET /v1/dm/{dm_id} and update job status."""
    await get_bucket().acquire()

    try:
        resp = await client.get(
            f"{settings.pseudogram_base_url}/v1/dm/{dm_id}",
            headers={"X-API-Key": settings.pseudogram_api_key},
            timeout=15.0,
        )
    except Exception as exc:
        logger.warning("Reconciliation: network error for dm_id=%s: %s", dm_id, exc)
        return

    if resp.status_code == 200:
        data = resp.json()
        status = data.get("status", "")

        if status == "delivered":
            async with db_context() as db:
                await db.execute(
                    """
                    UPDATE dm_jobs SET status='delivered', updated_at=?
                    WHERE id=?
                    """,
                    (time.time(), job_id),
                )
                await db.commit()
            logger.info("DM job %s (dm_id=%s): confirmed delivered", job_id, dm_id)

        elif status == "failed":
            async with db_context() as db:
                await db.execute(
                    """
                    UPDATE dm_jobs SET status='failed', updated_at=?
                    WHERE id=?
                    """,
                    (time.time(), job_id),
                )
                await db.commit()
            logger.warning("DM job %s (dm_id=%s): confirmed failed", job_id, dm_id)

        else:
            logger.debug("DM job %s (dm_id=%s): still %r", job_id, dm_id, status)

    elif resp.status_code == 404:
        logger.warning("DM job %s: dm_id=%s not found (404)", job_id, dm_id)
    else:
        logger.warning(
            "Reconciliation: unexpected %s for dm_id=%s", resp.status_code, dm_id
        )


async def run_reconciliation_worker() -> None:
    """Continuously reconcile every accepted DM until it reaches a terminal state."""
    logger.info(
        "Reconciliation worker started (interval=%.1fs)",
        settings.reconciliation_worker_interval,
    )
    async with httpx.AsyncClient() as client:
        while True:
            try:
                async with db_context() as db:
                    async with db.execute(
                        """
                        SELECT id, dm_id
                        FROM dm_jobs
                        WHERE status='accepted' AND dm_id IS NOT NULL
                        ORDER BY updated_at
                        LIMIT 20
                        """
                    ) as cur:
                        jobs = [dict(row) for row in await cur.fetchall()]

                for job in jobs:
                    await _check_dm_status(job["dm_id"], job["id"], client)

            except Exception as exc:
                logger.exception("Reconciliation worker: unexpected error: %s", exc)

            await asyncio.sleep(settings.reconciliation_worker_interval)
