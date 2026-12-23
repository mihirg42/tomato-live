from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    DispatchIntent,
    DispatchOffer,
    Order,
    OrderStatus,
    Restaurant,
    Rider,
)
from app.services.location import is_online, nearby_riders

from fastapi import HTTPException

OFFER_SECONDS = 30
RETRY_SECONDS = 3


def lock_rider(
    db: Session,
    rider_id: UUID,
    *,
    skip_locked=False,
):
    return db.scalar(
        select(Rider)
        .where(Rider.user_id == rider_id)
        .with_for_update(skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )


def dispatch_order(db: Session, order_id: UUID) -> UUID | None:
    """Process one due intent, holding the order lock throughout."""
    # Lock the order
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())

    # Confirm status is READY and rider_id is NULL.
    if order is None or order.status != OrderStatus.READY or order.rider_id is not None:
        return None

    # Confirm the dispatch intent is due
    intent = db.get(DispatchIntent, order_id)
    if intent is None:
        return None
    now = datetime.now(UTC)
    if intent.next_attempt_at > now:
        return None

    # Expire any expired pending offer
    pending = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.order_id == order_id, DispatchOffer.status == "PENDING"
        )
    )
    if pending is not None:
        if pending.expires_at > now:
            intent.next_attempt_at = pending.expires_at
            return None
        pending.status = "EXPIRED"
        db.flush()

    # Search Redis for nearby online riders.
    restaurant = db.get(Restaurant, order.restaurant_id)
    candidates = nearby_riders(restaurant.latitude, restaurant.longitude)

    # Prefer riders not previously offered this order; otherwise least recently
    # offered. Stable sorting preserves Redis distance order among new riders.
    history = dict(
        db.execute(
            select(DispatchOffer.rider_id, func.max(DispatchOffer.created_at))
            .where(DispatchOffer.order_id == order_id)
            .group_by(DispatchOffer.rider_id)
        ).all()
    )
    candidates.sort(
        key=lambda rid: (
            rid in history,
            history.get(rid, datetime.min.replace(tzinfo=UTC)),
        )
    )
    # Lock a candidate rider
    for rid in candidates:
        rider = lock_rider(db, rid, skip_locked=True)
        if rider is None or rider.active_order_count >= rider.capacity:
            continue
        if not is_online(rid):
            continue
        now = datetime.now(UTC)

        # A pending, still-valid offer reserves a slot until expiry/acceptance.
        # Checks how many offers are offered to the rider which he hasnt accepted
        reserved = db.scalar(
            select(func.count())
            .select_from(DispatchOffer)
            .where(
                DispatchOffer.rider_id == rid,
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > now,
            )
        )
        if rider.active_order_count + reserved >= rider.capacity:
            continue
        offer = DispatchOffer(
            order_id=order.id,
            rider_id=rid,
            expires_at=now + timedelta(seconds=OFFER_SECONDS),
        )
        db.add(offer)
        intent.next_attempt_at = offer.expires_at
        db.flush()
        return offer.id

    intent.next_attempt_at = datetime.now(UTC) + timedelta(seconds=RETRY_SECONDS)
    return None


def list_offers(
    db: Session,
    rider_id: UUID,
):
    return db.scalars(
        select(DispatchOffer)
        .where(
            DispatchOffer.rider_id == rider_id,
            DispatchOffer.status == "PENDING",
            DispatchOffer.expires_at > datetime.now(UTC),
        )
        .order_by(DispatchOffer.expires_at)
    ).all()


def accept_offer(db: Session, rider_id: UUID, offer_id: UUID) -> Order:

    # Retrieve the initial offer.
    initial = db.get(DispatchOffer, offer_id)

    if initial is None:
        raise HTTPException(404, "Offer not found")

    if initial.rider_id != rider_id:
        raise HTTPException(403, "Access denied")

    # Lock the order before locking the rider.
    order = db.scalar(
        select(Order).where(Order.id == initial.order_id).with_for_update()
    )

    # Retrieve the latest offer state after acquiring the order lock.
    offer = db.scalar(
        select(DispatchOffer)
        .where(DispatchOffer.id == offer_id)
        .execution_options(populate_existing=True)
    )

    # Idempotent acceptance.
    if offer.status == "ACCEPTED" and order.rider_id == rider_id:
        return order

    # Check whether the order is still assignable.
    if order.status != OrderStatus.READY or order.rider_id is not None:
        raise HTTPException(
            409,
            "Order is no longer assignable",
        )

    # Lock the rider.
    rider = lock_rider(db, rider_id)

    if rider is None:
        raise HTTPException(404, "Rider not found")

    # Validate the offer after acquiring both locks.
    if offer.status != "PENDING" or offer.expires_at <= datetime.now(UTC):
        raise HTTPException(
            409,
            "Offer expired or unavailable",
        )

    # Ensure sufficient rider capacity.
    if rider.active_order_count >= rider.capacity:
        raise HTTPException(
            409,
            "Rider capacity reached",
        )

    # Confirm that the rider is still online.
    if not is_online(rider_id):
        raise HTTPException(409, "Rider offline")

    # Assign the order and consume rider capacity.
    order.rider_id = rider_id
    rider.active_order_count += 1
    offer.status = "ACCEPTED"

    db.flush()

    return order
