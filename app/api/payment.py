from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.schemas.payment import PaymentWebhook
from app.services.payment import (
    process_payment,
    verify_webhook_signature,
)

router = APIRouter(
    prefix="/api/payments",
    tags=["Payments"],
)


@router.post(
    "/webhook",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["id", "type", "data"],
                        "properties": {
                            "id": {"type": "string"},
                            "type": {
                                "type": "string",
                                "enum": ["payment.succeeded"],
                            },
                            "data": {
                                "type": "object",
                                "required": ["order_id", "amount"],
                                "properties": {
                                    "order_id": {
                                        "type": "string",
                                        "format": "uuid",
                                    },
                                    "amount": {"type": "number"},
                                },
                            },
                        },
                    }
                }
            },
        }
    },
)
async def payment_webhook(
    request: Request,
    signature: Annotated[
        str,
        Header(alias="X-Signature", max_length=256),
    ],
):
    raw_body = await request.body()

    verify_webhook_signature(
        raw_body,
        signature,
    )

    try:
        event = PaymentWebhook.model_validate_json(raw_body)

    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    return await run_in_threadpool(
        process_payment,
        event,
    )
