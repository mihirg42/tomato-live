from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select

from app.db.session import SessionLocal
from app.models import DispatchIntent, Order, OrderStatus

PUBLISH_LEASE_SECONDS = 5
SCAN_BATCH = 500


def claim_due_intents() -> list[UUID]:
    """Reserve a short publication lease; expired leases are always recoverable."""
    now = datetime.now(UTC)
    with SessionLocal.begin() as db:
        intents = db.scalars(
            select(DispatchIntent).join(Order, Order.id == DispatchIntent.order_id)
            .where(
                Order.status == OrderStatus.READY, Order.rider_id.is_(None),
                DispatchIntent.next_attempt_at <= now,
                or_(DispatchIntent.published_at.is_(None),
                    DispatchIntent.published_at <= now - timedelta(seconds=PUBLISH_LEASE_SECONDS)),
            )
            .order_by(DispatchIntent.next_attempt_at)
            .limit(SCAN_BATCH)
            .with_for_update(of=DispatchIntent, skip_locked=True)
        ).all()
        for intent in intents:
            intent.published_at = now
        return [intent.order_id for intent in intents]
