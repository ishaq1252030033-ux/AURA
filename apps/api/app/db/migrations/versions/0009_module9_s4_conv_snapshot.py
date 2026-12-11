"""Module 9: Persist frozen S4 profile snapshot and hash per S4 conversation.

Revision ID: 0009_module9_s4_conv_snapshot
Revises: 0008_module8_call_done_reason
Create Date: 2026-12-09 21:45:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_module9_s4_conv_snapshot"
down_revision: Union[str, Sequence[str], None] = "0008_module8_call_done_reason"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("s4_profile_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("s4_profile_version_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversations", "s4_profile_version_hash")
    op.drop_column("conversations", "s4_profile_snapshot")
