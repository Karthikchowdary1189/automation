import logging
from typing import List

import aiosqlite

from app.schemas import RuleCreate, RuleResponse

logger = logging.getLogger(__name__)


async def create_rule(db: aiosqlite.Connection, payload: RuleCreate) -> RuleResponse:
    cursor = await db.execute(
        "INSERT INTO rules (keyword, message) VALUES (?, ?)",
        (payload.keyword.strip(), payload.dm_message),
    )
    await db.commit()
    rule_id = cursor.lastrowid
    return RuleResponse(
        rule_id=str(rule_id),
        keyword=payload.keyword.strip(),
        dm_message=payload.dm_message,
    )


async def get_matching_rules(db: aiosqlite.Connection, comment_text: str) -> List[dict]:
    lower_text = comment_text.lower()
    async with db.execute("SELECT id, keyword, message FROM rules") as cur:
        rows = await cur.fetchall()
    return [
        {"id": row["id"], "keyword": row["keyword"], "message": row["message"]}
        for row in rows
        if row["keyword"].lower() in lower_text
    ]
