"""Module 6 diagnostic flags on conversations and messages so benchmark evaluations can exclude diagnostics.

Revision ID: 0005_module6_diagnostic_labels
Revises: 0004_module5_state_task_barriers
Create Date: 2026-12-07 04:30:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_module6_diagnostic_labels"
down_revision: Union[str, Sequence[str], None] = "0004_module5_state_task_barriers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("is_diagnostic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "messages",
        sa.Column("is_diagnostic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("messages", "is_diagnostic")
    op.drop_column("conversations", "is_diagnostic")
