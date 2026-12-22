from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Order, OrderStatus, Restaurant, User, UserRole
from app.schemas.order import CreateOrderRequest


def create_order(
    db: Session,
    customer: User,
    key: str,
    request: CreateOrderRequest,
) -> tuple[Order, bool]:

    restaurant = db.get(
        Restaurant,
        request.restaurant_id,
    )

    if restaurant is None:
        raise HTTPException(
            status_code=404,
            detail="Restaurant not found",
        )

    statement = (
        insert(Order)
        .values(
            id=uuid4(),
            customer_id=customer.id,
            restaurant_id=request.restaurant_id,
            idempotency_key=key,
            status=OrderStatus.PLACED.value,
            total=request.total,
            delivery_lat=request.delivery_lat,
            delivery_lng=request.delivery_lng,
        )
        .on_conflict_do_nothing(
            index_elements=[
                Order.customer_id,
                Order.idempotency_key,
            ]
        )
        .returning(Order.id)
    )

    order_id = db.scalar(statement)

    if order_id is not None:
        return db.get(Order, order_id), True

    existing = db.scalar(
        select(Order).where(
            Order.customer_id == customer.id,
            Order.idempotency_key == key,
        )
    )

    if (
        existing.restaurant_id != request.restaurant_id
        or existing.total != request.total
        or existing.delivery_lat != request.delivery_lat
        or existing.delivery_lng != request.delivery_lng
    ):
        raise HTTPException(
            status_code=409,
            detail="Idempotency key reused with different request",
        )

    return existing, False


def require_order_access(
    user: User,
    order: Order,
) -> None:

    if user.role == UserRole.ADMIN:
        return

    if user.role == UserRole.CUSTOMER and user.id == order.customer_id:
        return

    if user.role == UserRole.RESTAURANT and user.id == order.restaurant_id:
        return

    if user.role == UserRole.RIDER and user.id == order.rider_id:
        return

    raise HTTPException(
        status_code=403,
        detail="Access denied",
    )


def get_order(
    db: Session,
    user: User,
    order_id: UUID,
) -> Order:

    order = db.get(Order, order_id)

    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Order not found",
        )

    require_order_access(user, order)

    return order
