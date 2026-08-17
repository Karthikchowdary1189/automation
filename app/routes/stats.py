"""
stats.py — GET /stats endpoint.

Derives stats directly from the dm_jobs table to avoid counter drift.
Only duplicates_blocked uses a separate counter (since blocked events
never create a dm_job row).

Stats definitions:
  sent              → dm_jobs with status='delivered'
  failed            → dm_jobs with status='failed'
  queued            → dm_jobs with status IN ('pending','retry','accepted')
  duplicates_blocked → stats_counters row
"""
import logging

from fastapi import APIRouter

from app.database import db_context
from app.schemas import StatsResponse

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/stats", response_model=StatsResponse)
async def get_stats():
    """
    Return real-time delivery statistics derived from the database.

    All numbers come from the dm_jobs table except duplicates_blocked,
    which is tracked in stats_counters because blocked duplicates never
    create a dm_job row.
    """
    async with db_context() as db:
        # Count by status in a single query for efficiency
        async with db.execute(
            """
            SELECT
                SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END) AS sent,
                SUM(CASE WHEN status = 'failed'    THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN status IN ('pending','retry','accepted','cancelled')
                         THEN 1 ELSE 0 END)                           AS queued
            FROM dm_jobs
            """
        ) as cur:
            row = await cur.fetchone()

        async with db.execute(
            "SELECT value FROM stats_counters WHERE key = 'duplicates_blocked'"
        ) as cur:
            dup_row = await cur.fetchone()

    sent = row["sent"] or 0
    failed = row["failed"] or 0
    # queued: pending + retry + accepted (not yet confirmed delivered/failed)
    # cancelled jobs excluded from queued since they won't be processed
    async with db_context() as db:
        async with db.execute(
            """
            SELECT COUNT(*) AS cnt FROM dm_jobs
            WHERE status IN ('pending', 'retry', 'accepted')
            """
        ) as cur:
            q_row = await cur.fetchone()

    queued = q_row["cnt"] or 0
    duplicates_blocked = dup_row["value"] if dup_row else 0

    return StatsResponse(
        sent=sent,
        failed=failed,
        queued=queued,
        duplicates_blocked=duplicates_blocked,
    )
