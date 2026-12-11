"""Module 8 follow-up: persist termination done_reason per ModelCall invocation.

Revision ID: 0008_module8_call_done_reason
Revises: 0007_module8_aura_runs_events
Create Date: 2026-12-09 00:35:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_module8_call_done_reason"
down_revision: Union[str, Sequence[str], None] = "0007_module8_aura_runs_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_calls", sa.Column("done_reason", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("model_calls", "done_reason")
