from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    __table_args__ = (
        CheckConstraint(
            "amount > 0",
            name="ck_payment_events_positive_amount",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(128),
        primary_key=True,
    )

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id"),
        unique=True,
    )

    amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
