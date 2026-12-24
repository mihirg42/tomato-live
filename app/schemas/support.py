from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class SupportRequest(BaseModel):
    order_id: UUID
    question: str = Field(
        min_length=3,
        max_length=1000,
    )


class SupportResponse(BaseModel):
    answer: str
    source: Literal["llm_tool", "fallback"]
    order_status: str
    eta_minutes: int | None
    delay_reason: str
