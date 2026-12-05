"""Initial baseline migration — empty schema.

Phase 1 creates no tables; this migration serves as the baseline so that
Alembic can track future migrations cleanly.
Domain tables will be added in Phase 2.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-09-30
"""
from __future__ import annotations

from typing import Sequence, Union

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # No tables yet; Phase 2 will add them.
    pass


def downgrade() -> None:
    pass
