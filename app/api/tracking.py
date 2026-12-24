import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import bearer_scheme
from app.services.tracking import (
    TERMINAL_STATUSES,
    get_tracking_snapshot,
)

router = APIRouter(
    prefix="/api/orders",
    tags=["Tracking"],
)

POLL_SECONDS = 2
SSE_HEARTBEAT_SECONDS = 15


def encode_event(event: str, data: dict) -> str:
    return f"event: {event}\n" f"data: {json.dumps(data)}\n\n"


async def stream_tracking(
    request: Request,
    order_id: UUID,
    credentials: HTTPAuthorizationCredentials | None,
    initial: dict,
):
    yield "retry: 2000\n\n"
    yield encode_event("snapshot", initial)

    previous = initial

    if previous["status"] in TERMINAL_STATUSES:
        return

    loop = asyncio.get_running_loop()
    last_sent = loop.time()

    while True:
        await asyncio.sleep(POLL_SECONDS)

        if await request.is_disconnected():
            return

        try:
            snapshot = await run_in_threadpool(
                get_tracking_snapshot,
                order_id,
                credentials,
            )

        except HTTPException as exc:
            yield encode_event(
                "tracking_error",
                {"code": exc.status_code},
            )
            return

        except SQLAlchemyError:
            yield encode_event(
                "tracking_error",
                {"code": 503},
            )
            return

        if snapshot != previous:
            yield encode_event("update", snapshot)

            previous = snapshot
            last_sent = loop.time()

        elif loop.time() - last_sent >= SSE_HEARTBEAT_SECONDS:
            yield ": heartbeat\n\n"
            last_sent = loop.time()

        if snapshot["status"] in TERMINAL_STATUSES:
            return


@router.get(
    "/{order_id}/track",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Order tracking stream",
        }
    },
)
async def track_order(
    order_id: UUID,
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
):
    initial = await run_in_threadpool(
        get_tracking_snapshot,
        order_id,
        credentials,
    )

    return StreamingResponse(
        stream_tracking(
            request,
            order_id,
            credentials,
            initial,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store",
            "X-Accel-Buffering": "no",
        },
    )
