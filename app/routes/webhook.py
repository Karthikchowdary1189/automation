import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Request

from app.config import settings
from app.database import db_context
from app.schemas import WebhookEvent, WebhookResponse
from app.services import dm_service, rule_service, webhook_service
from app.services.signature_service import verify_signature

router = APIRouter()
logger = logging.getLogger(__name__)

_semaphore_state: tuple | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore_state
    loop = asyncio.get_running_loop()
    if _semaphore_state is None or _semaphore_state[0] is not loop:
        _semaphore_state = (loop, asyncio.Semaphore(10))
    return _semaphore_state[1]


async def _mark_processed(event_id: str) -> None:
    async with db_context() as db:
        await db.execute(
            "UPDATE webhook_events SET processed=1 WHERE event_id=?",
            (event_id,),
        )
        await db.commit()


async def _process_comment_created(event: WebhookEvent) -> None:
    data = event.data
    if not data.comment_id or not data.user_id:
        logger.warning("Event %s missing comment_id/user_id", event.event_id)
        await _mark_processed(event.event_id)
        return

    async with _get_semaphore():
        try:
            async with db_context() as db:
                async with db.execute(
                    "SELECT 1 FROM deleted_comments WHERE comment_id=?",
                    (data.comment_id,),
                ) as cur:
                    if await cur.fetchone():
                        await db.execute(
                            "UPDATE webhook_events SET processed=1 WHERE event_id=?",
                            (event.event_id,),
                        )
                        await db.commit()
                        return

                matching = await rule_service.get_matching_rules(db, data.text or "")
                for rule in matching:
                    is_new = await dm_service.create_dm_job(
                        db,
                        rule_id=rule["id"],
                        user_id=data.user_id,
                        comment_id=data.comment_id,
                        message=rule["message"],
                    )
                    if not is_new:
                        await dm_service.increment_duplicates_blocked(db)

                await db.execute(
                    "UPDATE webhook_events SET processed=1 WHERE event_id=?",
                    (event.event_id,),
                )
                await db.commit()
        except Exception:
            logger.exception("Failed processing event %s", event.event_id)
            # Leave processed=0 so startup recovery can safely retry it.


async def _process_comment_deleted(event: WebhookEvent) -> None:
    comment_id = event.data.comment_id
    if not comment_id:
        await _mark_processed(event.event_id)
        return
    try:
        async with db_context() as db:
            await webhook_service.mark_deleted(db, comment_id)
            await db.execute(
                "UPDATE webhook_events SET processed=1 WHERE event_id=?",
                (event.event_id,),
            )
            await db.commit()
    except Exception:
        logger.exception("Failed processing deletion event %s", event.event_id)


def dispatch_event(event: WebhookEvent) -> None:
    if event.event_type == "comment.created":
        asyncio.create_task(_process_comment_created(event))
    elif event.event_type == "comment.deleted":
        asyncio.create_task(_process_comment_deleted(event))
    else:
        # Unknown events are safely acknowledged but marked processed.
        asyncio.create_task(_mark_processed(event.event_id))


async def recover_unprocessed_events() -> int:
    """Replay durable webhook events that were persisted but not processed."""
    async with db_context() as db:
        async with db.execute(
            """
            SELECT event_id, event_type, comment_id, user_id, username, text
            FROM webhook_events
            WHERE processed=0
            ORDER BY received_at
            """
        ) as cur:
            rows = await cur.fetchall()

    count = 0
    for row in rows:
        event = WebhookEvent(
            event_id=row["event_id"],
            event_type=row["event_type"],
            data={
                "comment_id": row["comment_id"],
                "text": row["text"],
                "from": {
                    "user_id": row["user_id"],
                    "username": row["username"],
                },
            },
        )
        dispatch_event(event)
        count += 1
    return count


@router.post("/webhook", response_model=WebhookResponse)
async def post_webhook(request: Request):
    raw_body = await request.body()

    if settings.verify_signature:
        signature = request.headers.get("X-PseudoGram-Signature", "")
        if not verify_signature(raw_body, signature):
            raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        event = WebhookEvent(**json.loads(raw_body))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid payload: {exc}")

    async with db_context() as db:
        is_new = await webhook_service.persist_event(db, event)

    if not is_new:
        return WebhookResponse(status="duplicate")

    dispatch_event(event)
    return WebhookResponse(status="accepted")
