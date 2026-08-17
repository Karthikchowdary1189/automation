import logging
import time
import aiosqlite

from app.schemas import WebhookEvent

logger = logging.getLogger(__name__)


async def persist_event(db: aiosqlite.Connection, event: WebhookEvent) -> bool:
    data = event.data
    user_id = data.user_id
    username = data.username
    cursor = await db.execute(
        """
        INSERT OR IGNORE INTO webhook_events
            (event_id, event_type, comment_id, user_id, username, text, received_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event.event_id,
            event.event_type,
            data.comment_id,
            user_id,
            username,
            data.text,
            time.time(),
        ),
    )
    await db.commit()
    return cursor.rowcount > 0


async def mark_deleted(db: aiosqlite.Connection, comment_id: str) -> None:
    await db.execute(
        "INSERT OR IGNORE INTO deleted_comments (comment_id) VALUES (?)",
        (comment_id,),
    )
    await db.execute(
        """
        UPDATE dm_jobs
        SET status='cancelled', updated_at=?
        WHERE comment_id=? AND status IN ('pending', 'retry')
        """,
        (time.time(), comment_id),
    )
    await db.commit()
