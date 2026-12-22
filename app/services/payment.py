import hmac
import re

from datetime import UTC, datetime
from time import time

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import OrderStatus, PaymentEvent
from app.schemas.payment import PaymentWebhook
from app.services.order import lock_order


def verify_webhook_signature(
    raw_body: bytes,
    signature: str,
) -> None:

    secret = settings.payment_webhook_secret

    if secret is None or not secret.get_secret_value():
        raise HTTPException(
            503,
            "Payment webhook not configured",
        )

    match = re.fullmatch(
        r"t=([0-9]{1,12}),v1=([0-9a-fA-F]{64})",
        signature,
    )

    if match is None:
        raise HTTPException(
            401,
            "Invalid webhook signature",
        )

    timestamp_text, supplied_digest = match.groups()

    message = timestamp_text.encode("ascii") + b"." + raw_body

    expected_digest = hmac.new(
        secret.get_secret_value().encode("utf-8"),
        message,
        "sha256",
    ).hexdigest()

    if not hmac.compare_digest(
        expected_digest,
        supplied_digest.lower(),
    ):
        raise HTTPException(
            401,
            "Invalid webhook signature",
        )

    timestamp = int(timestamp_text)

    if abs(time() - timestamp) > settings.payment_timestamp_tolerance_seconds:
        raise HTTPException(
            401,
            "Webhook timestamp outside allowed window",
        )


def process_payment(
    event: PaymentWebhook,
) -> dict:

    with SessionLocal.begin() as db:

        order = lock_order(
            db,
            event.data.order_id,
        )

        existing = db.get(
            PaymentEvent,
            event.id,
        )

        if existing is not None:

            if (
                existing.order_id != event.data.order_id
                or existing.amount != event.data.amount
            ):
                raise HTTPException(
                    409,
                    "Payment event ID reused with different data",
                )

            return {
                "status": "already_processed",
                "order_id": str(order.id),
            }

        if order.status == OrderStatus.CANCELLED:
            raise HTTPException(
                409,
                "Cannot pay for cancelled order",
            )

        if order.total != event.data.amount:
            raise HTTPException(
                409,
                "Payment amount mismatch",
            )

        if order.paid_at is not None:
            raise HTTPException(
                409,
                "Order already paid by another event",
            )

        statement = (
            insert(PaymentEvent)
            .values(
                id=event.id,
                order_id=order.id,
                amount=event.data.amount,
            )
            .on_conflict_do_nothing(
                index_elements=[PaymentEvent.id],
            )
            .returning(PaymentEvent.id)
        )

        inserted_id = db.scalar(statement)

        if inserted_id is None:
            conflict = db.get(
                PaymentEvent,
                event.id,
            )

            if conflict.order_id == order.id and conflict.amount == event.data.amount:
                return {
                    "status": "already_processed",
                    "order_id": str(order.id),
                }

            raise HTTPException(
                409,
                "Payment event ID reused with different data",
            )

        order.paid_at = datetime.now(UTC)

        return {
            "status": "processed",
            "order_id": str(order.id),
        }
