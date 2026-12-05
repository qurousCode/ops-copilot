"""Phase 2 — domain tables: riders, pickup_locations, orders, disruptions,
proposals, audit_logs.

Revision ID: 0002_domain_tables
Revises: 0001_baseline
Create Date: 2026-10-01
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_domain_tables"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ENUM_TYPES = [
    "actor_type",
    "proposal_status",
    "proposal_type",
    "disruption_status",
    "disruption_type",
    "ocr_status",
    "priority",
    "order_status",
    "rider_status",
]


def upgrade() -> None:
    # Drop any pre-existing enum types to ensure idempotency on retries/stale DBs
    for type_name in ENUM_TYPES:
        op.execute(f"DROP TYPE IF EXISTS {type_name} CASCADE")

    # ── pickup_locations ───────────────────────────────────────────────────────
    op.create_table(
        "pickup_locations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lng", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # ── riders ─────────────────────────────────────────────────────────────────
    op.create_table(
        "riders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("capacity_g", sa.Integer(), nullable=False),
        sa.Column("current_load_g", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "status",
            sa.Enum(
                "AVAILABLE", "BUSY", "BROKEN", "OFFLINE",
                name="rider_status",
            ),
            nullable=False,
            server_default="AVAILABLE",
        ),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lng", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("capacity_g > 0", name="ck_rider_capacity_positive"),
        sa.CheckConstraint("current_load_g >= 0", name="ck_rider_load_nonnegative"),
        sa.CheckConstraint(
            "current_load_g <= capacity_g",
            name="ck_rider_load_le_capacity",
        ),
    )

    # ── orders ─────────────────────────────────────────────────────────────────
    op.create_table(
        "orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "pickup_location_id",
            sa.String(36),
            sa.ForeignKey("pickup_locations.id"),
            nullable=False,
        ),
        sa.Column("raw_address", sa.Text(), nullable=True),
        sa.Column("structured_address", sa.JSON(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("weight_g", sa.Integer(), nullable=False),
        sa.Column(
            "priority",
            sa.Enum("LOW", "NORMAL", "HIGH", name="priority"),
            nullable=False,
            server_default="NORMAL",
        ),
        sa.Column(
            "status",
            sa.Enum(
                "UNPLACED", "UNASSIGNED", "ASSIGNED",
                "IN_TRANSIT", "DELIVERED", "FAILED",
                name="order_status",
            ),
            nullable=False,
            server_default="UNASSIGNED",
        ),
        sa.Column(
            "assigned_rider_id",
            sa.String(36),
            sa.ForeignKey("riders.id"),
            nullable=True,
        ),
        sa.Column("source_image_path", sa.Text(), nullable=True),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("ocr_confidence", sa.Float(), nullable=True),
        sa.Column(
            "ocr_status",
            sa.Enum(
                "NOT_PROCESSED", "PROCESSING", "SUCCEEDED",
                "LOW_CONFIDENCE", "FAILED", "MANUAL",
                name="ocr_status",
            ),
            nullable=False,
            server_default="NOT_PROCESSED",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_orders_status", "orders", ["status"])
    op.create_index("ix_orders_pickup_location_id", "orders", ["pickup_location_id"])
    op.create_index("ix_orders_assigned_rider_id", "orders", ["assigned_rider_id"])

    # ── disruptions ────────────────────────────────────────────────────────────
    op.create_table(
        "disruptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "rider_id",
            sa.String(36),
            sa.ForeignKey("riders.id"),
            nullable=False,
        ),
        sa.Column(
            "type",
            sa.Enum(
                "VEHICLE_BREAKDOWN", "RIDER_UNAVAILABLE", "OTHER",
                name="disruption_type",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("OPEN", "RESOLVED", name="disruption_status"),
            nullable=False,
            server_default="OPEN",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_disruptions_rider_id", "disruptions", ["rider_id"])

    # ── proposals ──────────────────────────────────────────────────────────────
    op.create_table(
        "proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "type",
            sa.Enum("REASSIGNMENT", name="proposal_type"),
            nullable=False,
            server_default="REASSIGNMENT",
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING", "APPROVED", "REJECTED", "INVALID", "EXPIRED",
                name="proposal_status",
            ),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column(
            "source_rider_id",
            sa.String(36),
            sa.ForeignKey("riders.id"),
            nullable=False,
        ),
        sa.Column(
            "disruption_id",
            sa.String(36),
            sa.ForeignKey("disruptions.id"),
            nullable=True,
        ),
        sa.Column("affected_orders", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("proposed_changes", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("reasoning", sa.Text(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(200), nullable=True),
    )
    op.create_index("ix_proposals_status", "proposals", ["status"])
    op.create_index("ix_proposals_source_rider_id", "proposals", ["source_rider_id"])
    op.create_index("ix_proposals_disruption_id", "proposals", ["disruption_id"])

    # ── audit_logs ─────────────────────────────────────────────────────────────
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity_type", sa.String(50), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column(
            "actor_type",
            sa.Enum("SYSTEM", "AI", "DISPATCHER", name="actor_type"),
            nullable=False,
        ),
        sa.Column("details", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_audit_logs_entity_type", "audit_logs", ["entity_type"])
    op.create_index("ix_audit_logs_entity_id", "audit_logs", ["entity_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("proposals")
    op.drop_table("disruptions")
    op.drop_table("orders")
    op.drop_table("riders")
    op.drop_table("pickup_locations")

    for type_name in ENUM_TYPES:
        op.execute(f"DROP TYPE IF EXISTS {type_name} CASCADE")
