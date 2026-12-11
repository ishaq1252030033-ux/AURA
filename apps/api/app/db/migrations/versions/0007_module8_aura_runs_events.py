"""Module 8 AURA runs, monotonic run events, message truncation flag, and job run linkage.

Revision ID: 0007_module8_aura_runs_events
Revises: 0006_module7_retrieval_docs
Create Date: 2026-12-08 23:30:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_module8_aura_runs_events"
down_revision: Union[str, Sequence[str], None] = "0006_module7_retrieval_docs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- runs ---
    op.add_column("runs", sa.Column("user_message_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("runs", sa.Column("assistant_message_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column(
        "runs",
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "runs",
        sa.Column("selected_document_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("context_budget_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("extraction_result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("retrieval_result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("extraction_committed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "runs",
        sa.Column("memory_generation_at_start", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("runs", sa.Column("done_reason", sa.String(length=32), nullable=True))
    op.add_column("runs", sa.Column("cancellation_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("positive_run_attempt_count", "runs", "attempt_count >= 1")
    op.create_check_constraint("positive_run_mem_gen", "runs", "memory_generation_at_start >= 1")

    # --- messages ---
    op.add_column(
        "messages",
        sa.Column("is_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )

    # --- jobs ---
    op.add_column("jobs", sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_jobs_run_user",
        "jobs",
        "runs",
        ["run_id", "user_id"],
        ["id", "user_id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_jobs_run", "jobs", ["run_id"])

    # --- run_events ---
    op.create_table(
        "run_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("seq >= 1", name="positive_run_event_seq"),
        sa.CheckConstraint("attempt_number >= 1", name="positive_run_event_attempt"),
        sa.CheckConstraint(
            "event_type IN ('accepted', 'retry_started', 'stage_started', 'stage_completed', "
            "'state_updated', 'plan_ready', 'tool_result', 'text_delta', 'completed', 'failed', 'cancelled')",
            name="valid_run_event_type",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="CASCADE",
            name="fk_run_events_run_user",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),
    )
    op.create_index("ix_run_events_run_seq", "run_events", ["run_id", "seq"])


def downgrade() -> None:
    op.drop_index("ix_run_events_run_seq", table_name="run_events")
    op.drop_table("run_events")

    op.drop_index("ix_jobs_run", table_name="jobs")
    op.drop_constraint("fk_jobs_run_user", "jobs", type_="foreignkey")
    op.drop_column("jobs", "run_id")

    op.drop_column("messages", "is_truncated")

    op.drop_constraint("positive_run_mem_gen", "runs", type_="check")
    op.drop_constraint("positive_run_attempt_count", "runs", type_="check")
    op.drop_column("runs", "cancellation_requested_at")
    op.drop_column("runs", "done_reason")
    op.drop_column("runs", "memory_generation_at_start")
    op.drop_column("runs", "extraction_committed")
    op.drop_column("runs", "retrieval_result_json")
    op.drop_column("runs", "extraction_result_json")
    op.drop_column("runs", "context_budget_json")
    op.drop_column("runs", "selected_document_ids")
    op.drop_column("runs", "attempt_count")
    op.drop_column("runs", "assistant_message_id")
    op.drop_column("runs", "user_message_id")
