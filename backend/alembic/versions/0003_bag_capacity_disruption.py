"""Add explicit bag-capacity disruption type.

Revision ID: 0003_bag_capacity_disruption
Revises: 0002_domain_tables
"""
from alembic import op

revision = "0003_bag_capacity_disruption"
down_revision = "0002_domain_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE disruption_type ADD VALUE IF NOT EXISTS 'BAG_CAPACITY_FULL'")


def downgrade() -> None:
    # PostgreSQL cannot remove an enum label without rebuilding the enum. No
    # rows use the label after downgrade in the supported workflow.
    pass
