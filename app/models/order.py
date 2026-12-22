from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class Order(Base):
    __tablename__ = "orders"

    __table_args__ = (
        UniqueConstraint(
            "customer_id",
            "idempotency_key",
            name="uq_orders_customer_idempotency",
        ),
        CheckConstraint(
            "total > 0",
            name="ck_orders_positive_total",
        ),
        CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'READY', "
            "'PICKED_UP', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "status IN ('PLACED', 'CANCELLED') OR paid_at IS NOT NULL",
            name="ck_orders_payment_required",
        ),
        CheckConstraint(
            "status != 'CANCELLED' OR paid_at IS NULL",
            name="ck_orders_unpaid_cancellation",
        ),
        CheckConstraint(
            "status NOT IN ('PICKED_UP', 'DELIVERED') " "OR rider_id IS NOT NULL",
            name="ck_orders_rider_required",
        ),
        CheckConstraint(
            "(delivery_lat IS NULL AND delivery_lng IS NULL) "
            "OR (delivery_lat IS NOT NULL AND delivery_lng IS NOT NULL "
            "AND delivery_lat BETWEEN -90 AND 90 "
            "AND delivery_lng BETWEEN -180 AND 180)",
            name="ck_orders_delivery_coordinates",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id"),
    )

    restaurant_id: Mapped[UUID] = mapped_column(
        ForeignKey("restaurants.user_id"),
        index=True,
    )

    rider_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("riders.user_id"),
        index=True,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(128),
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default=OrderStatus.PLACED.value,
        server_default=OrderStatus.PLACED.value,
    )

    total: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
    )

    delivery_lat: Mapped[float | None]
    delivery_lng: Mapped[float | None]

    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
