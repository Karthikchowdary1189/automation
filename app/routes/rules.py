from fastapi import APIRouter, HTTPException

from app.database import db_context
from app.schemas import RuleCreate, RuleResponse
from app.services.rule_service import create_rule

router = APIRouter()


@router.post("/rules", response_model=RuleResponse, status_code=201)
async def post_rules(payload: RuleCreate):
    if not payload.keyword.strip():
        raise HTTPException(status_code=422, detail="keyword must not be blank")
    if not payload.dm_message.strip():
        raise HTTPException(status_code=422, detail="dm_message must not be blank")

    async with db_context() as db:
        return await create_rule(db, payload)
