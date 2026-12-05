"""Index order date and weight fields used by management queries.

Revision ID: 0006_order_management_indexes
Revises: 0005_order_intake_delivery
"""
from alembic import op

revision = "0006_order_management_indexes"
down_revision = "0005_order_intake_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_orders_created_at", "orders", ["created_at"])
    op.create_index("ix_orders_weight_g", "orders", ["weight_g"])


def downgrade() -> None:
    op.drop_index("ix_orders_weight_g", table_name="orders")
    op.drop_index("ix_orders_created_at", table_name="orders")
