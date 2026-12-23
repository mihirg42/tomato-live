from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, func, CheckConstraint, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DispatchIntent(Base):
    __tablename__ = "dispatch_intents"

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id"),
        primary_key=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True,
    )

    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )


class DispatchOffer(Base):
    __tablename__ = "dispatch_offers"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING', 'ACCEPTED', 'EXPIRED')",
                        name="ck_dispatch_offer_status"),
        Index("uq_dispatch_pending_order", "order_id", unique=True,
              postgresql_where=text("status = 'PENDING'")),
        Index("uq_dispatch_accepted_order", "order_id", unique=True,
              postgresql_where=text("status = 'ACCEPTED'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    rider_id: Mapped[UUID] = mapped_column(ForeignKey("riders.user_id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="PENDING",
                                        server_default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
