from datetime import UTC, datetime
from time import time
from uuid import UUID

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from redis.exceptions import RedisError

from app.core.security import get_current_user, require_owner_or_admin
from app.db.redis import redis_client
from app.db.session import SessionLocal
from app.models import Order, Restaurant, UserRole
from app.services.evaluator import (
    RIDER_GEO_KEY,
    RIDER_HEARTBEAT_KEY,
)
from app.services.location import OFFLINE_SECONDS
from app.services.eta import estimate_eta

TERMINAL_STATUSES = {"DELIVERED", "CANCELLED"}


def read_rider_location(rider_id: UUID):
    try:
        with redis_client.pipeline(transaction=True) as pipe:
            pipe.geopos(
                RIDER_GEO_KEY,
                str(rider_id),
            )
            pipe.zscore(
                RIDER_HEARTBEAT_KEY,
                str(rider_id),
            )
            positions, heartbeat = pipe.execute()

    except RedisError:
        return None, "UNAVAILABLE"

    if heartbeat is None:
        return None, "MISSING"

    if time() - heartbeat >= OFFLINE_SECONDS:
        return None, "STALE"

    if not positions or positions[0] is None:
        return None, "MISSING"

    lng, lat = positions[0]

    return {
        "lat": lat,
        "lng": lng,
    }, "FRESH"


def classify_delay(order: Order, location_state: str) -> str:
    if order.status in TERMINAL_STATUSES:
        return "NOT_APPLICABLE"

    elapsed = (datetime.now(UTC) - order.updated_at).total_seconds()

    if order.rider_id is not None:
        if location_state != "FRESH":
            return "RIDER_LOCATION_UNAVAILABLE"

    if order.status == "PLACED":
        if order.paid_at is None and elapsed >= 300:
            return "PAYMENT_PENDING"

        if order.paid_at is not None and elapsed >= 300:
            return "RESTAURANT_ACCEPTANCE_PENDING"

    if order.status == "ACCEPTED" and elapsed >= 900:
        return "PREPARATION_TAKING_LONG"

    if order.status == "READY":
        if order.rider_id is None and elapsed >= 120:
            return "AWAITING_RIDER"

        if order.rider_id is not None and elapsed >= 600:
            return "PICKUP_PENDING"

    if order.status == "PICKED_UP" and elapsed >= 2700:
        return "DELIVERY_TAKING_LONG"

    return "NO_DELAY_DETERMINED"


def get_tracking_snapshot(
    order_id: UUID,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    customer_only: bool = False
) -> dict:
    with SessionLocal() as db:
        user = get_current_user(credentials, db)

        allowed_roles = (
            (UserRole.CUSTOMER,)
            if customer_only
            else (UserRole.CUSTOMER, UserRole.ADMIN)
        )

        if user.role not in allowed_roles:
            raise HTTPException(
                403,
                "Insufficient permissions",
            )

        order = db.get(Order, order_id)

        if order is None:
            raise HTTPException(404, "Order not found")

        require_owner_or_admin(user, order.customer_id)

        restaurant = db.get(
            Restaurant,
            order.restaurant_id,
        )

        restaurant_coords = (
            (restaurant.latitude, restaurant.longitude)
            if restaurant is not None
            else None
        )

        delivery = (
            (order.delivery_lat, order.delivery_lng)
            if order.delivery_lat is not None and order.delivery_lng is not None
            else None
        )

        location = None
        location_state = "NOT_ASSIGNED"

        if order.status in TERMINAL_STATUSES:
            location_state = "NOT_APPLICABLE"

        elif order.rider_id is not None:
            location, location_state = read_rider_location(order.rider_id)

        rider_coords = (
            (location["lat"], location["lng"]) if location is not None else None
        )

        return {
            "order_id": str(order.id),
            "status": order.status,
            "rider_location": location,
            "rider_location_state": location_state,
            "eta_minutes": estimate_eta(
                order.status,
                rider_coords,
                restaurant_coords,
                delivery,
            ),
            "delay_reason": classify_delay(
                order,
                location_state,
            ),
            "updated_at": order.updated_at.isoformat(),
        }
