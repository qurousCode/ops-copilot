"""Add authenticated users, revocable sessions, and rider completion history.

Revision ID: 0004_rider_auth_sessions
Revises: 0003_bag_capacity_disruption
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_rider_auth_sessions"
down_revision = "0003_bag_capacity_disruption"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE actor_type ADD VALUE IF NOT EXISTS 'RIDER'")
    user_role = sa.Enum("DISPATCHER", "RIDER", name="user_role")

    op.create_table(
        "auth_users",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("username", sa.String(length=200), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("role", user_role, nullable=False),
        sa.Column("rider_id", sa.String(length=36), nullable=True, unique=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["rider_id"], ["riders.id"], ondelete="SET NULL"),
    )

    op.create_table(
        "auth_sessions",
        sa.Column("token_hash", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["auth_users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])

    op.add_column("orders", sa.Column("completed_by_rider_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_orders_completed_by_rider_id_riders", "orders", "riders",
        ["completed_by_rider_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_orders_completed_by_rider_id", "orders", ["completed_by_rider_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_completed_by_rider_id", table_name="orders")
    op.drop_constraint("fk_orders_completed_by_rider_id_riders", "orders", type_="foreignkey")
    op.drop_column("orders", "completed_by_rider_id")
    op.drop_index("ix_auth_sessions_expires_at", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_table("auth_users")
    op.execute("DROP TYPE IF EXISTS user_role")
    # PostgreSQL cannot remove enum labels safely without rebuilding actor_type.
