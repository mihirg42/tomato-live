from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Rider(Base):
    __tablename__ = "riders"

    __table_args__ = (
        CheckConstraint(
            "capacity > 0",
            name="ck_riders_positive_capacity",
        ),
        CheckConstraint(
            "active_order_count >= 0",
            name="ck_riders_nonnegative_count",
        ),
        CheckConstraint(
            "active_order_count <= capacity",
            name="ck_riders_capacity_limit",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id"),
        primary_key=True,
    )

    capacity: Mapped[int] = mapped_column(
        default=2,
        server_default="2",
    )

    active_order_count: Mapped[int] = mapped_column(
        default=0,
        server_default="0",
    )
