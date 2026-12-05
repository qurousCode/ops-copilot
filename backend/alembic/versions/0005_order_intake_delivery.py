"""Persist new-order intake identity, idempotency, and delivery completion time.

Revision ID: 0005_order_intake_delivery
Revises: 0004_rider_auth_sessions
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_order_intake_delivery"
down_revision = "0004_rider_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("customer_name", sa.String(length=200), nullable=True))
    op.add_column("orders", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("intake_key", sa.String(length=64), nullable=True))
    op.add_column("orders", sa.Column("intake_payload_hash", sa.String(length=64), nullable=True))
    op.create_index("uq_orders_intake_key", "orders", ["intake_key"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_orders_intake_key", table_name="orders")
    op.drop_column("orders", "intake_payload_hash")
    op.drop_column("orders", "intake_key")
    op.drop_column("orders", "delivered_at")
    op.drop_column("orders", "customer_name")
