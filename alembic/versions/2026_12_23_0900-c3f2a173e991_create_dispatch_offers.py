"""Create dispatch offers and durable retry schedule.

Revision ID: c3f2a173e991
Revises: f3141fb9142e
"""
import sqlalchemy as sa
from alembic import op

revision = "c3f2a173e991"
down_revision = "f3141fb9142e"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("dispatch_intents", sa.Column("next_attempt_at",
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_dispatch_intents_next_attempt_at", "dispatch_intents", ["next_attempt_at"])
    op.create_table(
        "dispatch_offers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("rider_id", sa.Uuid(), sa.ForeignKey("riders.user_id"), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="PENDING"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('PENDING', 'ACCEPTED', 'EXPIRED')",
                           name="ck_dispatch_offer_status"),
    )
    op.create_index("ix_dispatch_offers_order_id", "dispatch_offers", ["order_id"])
    op.create_index("ix_dispatch_offers_rider_id", "dispatch_offers", ["rider_id"])
    op.create_index("uq_dispatch_pending_order", "dispatch_offers", ["order_id"],
                    unique=True, postgresql_where=sa.text("status = 'PENDING'"))
    op.create_index("uq_dispatch_accepted_order", "dispatch_offers", ["order_id"],
                    unique=True, postgresql_where=sa.text("status = 'ACCEPTED'"))


def downgrade():
    op.drop_table("dispatch_offers")
    op.drop_index("ix_dispatch_intents_next_attempt_at", table_name="dispatch_intents")
    op.drop_column("dispatch_intents", "next_attempt_at")
