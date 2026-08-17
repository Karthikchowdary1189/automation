from typing import Optional
from pydantic import BaseModel, Field, ConfigDict


class RuleCreate(BaseModel):
    """Exact assignment contract for POST /rules."""
    keyword: str = Field(..., min_length=1)
    dm_message: str = Field(..., min_length=1)


class RuleResponse(BaseModel):
    """Exact assignment response shape."""
    rule_id: str
    keyword: str
    dm_message: str


class WebhookData(BaseModel):
    """Assignment webhook data. Deleted events may contain only comment_id."""
    comment_id: Optional[str] = None
    post_id: Optional[str] = None
    text: Optional[str] = None
    created_at: Optional[str] = None
    from_: Optional[dict] = Field(default=None, alias="from")
    # The assignment identifies the commenter by data.from.user_id.
    # Keep username optional because identity must never depend on it.

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    @property
    def user_id(self) -> Optional[str]:
        return self.from_.get("user_id") if self.from_ else None

    @property
    def username(self) -> Optional[str]:
        return self.from_.get("username") if self.from_ else None


class WebhookEvent(BaseModel):
    event_id: str
    event_type: str
    sent_at: Optional[str] = None
    data: WebhookData


class WebhookResponse(BaseModel):
    status: str = "accepted"


class StatsResponse(BaseModel):
    sent: int
    failed: int
    queued: int
    duplicates_blocked: int
