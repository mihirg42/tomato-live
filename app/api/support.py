from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials

from app.core.security import bearer_scheme
from app.schemas.support import (
    SupportRequest,
    SupportResponse,
)
from app.services.support import answer_question

router = APIRouter(
    prefix="/api/support",
    tags=["AI Support"],
)


@router.post(
    "/ask",
    response_model=SupportResponse,
)
def ask_support(
    request: SupportRequest,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
):
    return answer_question(
        request.order_id,
        request.question,
        credentials,
    )
