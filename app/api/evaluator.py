from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.schemas.evaluator import (
    CreateActorsRequest,
    CreateActorsResponse,
)
from app.services.evaluator import create_actors

router = APIRouter(
    prefix="/api/eval",
    tags=["Evaluator"],
)


def evaluation_enabled():
    if not settings.enable_eval_endpoints:
        raise HTTPException(
            status_code=404,
            detail="Not found",
        )


@router.post(
    "/actors",
    response_model=CreateActorsResponse,
    dependencies=[Depends(evaluation_enabled)],
)
def generate_actors(
    request: CreateActorsRequest,
    db: Annotated[Session, Depends(get_db)],
):

    try:
        return create_actors(db, request)

    except RedisError:
        raise HTTPException(
            status_code=503,
            detail="Rider location store unavailable",
        )
