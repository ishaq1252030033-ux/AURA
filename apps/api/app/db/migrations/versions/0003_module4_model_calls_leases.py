"""Module 4 Ollama adapter measurement columns, diagnostic runs, and inference leases.

Revision ID: 0003_module4_model_calls_leases
Revises: 0002_module3_auth_controls
Create Date: 2026-12-07 02:10:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_module4_model_calls_leases"
down_revision: Union[str, Sequence[str], None] = "0002_module3_auth_controls"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Runs: allow diagnostic system_type with nullable conversation_id while keeping FK to users
    op.alter_column(
        "runs",
        "conversation_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )
    op.create_foreign_key(
        op.f("fk_runs_user_id_users"),
        "runs",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(op.f("ck_runs_valid_run_system_type"), "runs", type_="check")
    op.create_check_constraint(
        op.f("ck_runs_valid_run_system_type"),
        "runs",
        "system_type IN ('aura', 's1', 's2', 's3', 's4', 'diagnostic')",
    )
    op.add_column("runs", sa.Column("model_digest", sa.String(length=128), nullable=True))
    op.add_column("runs", sa.Column("queue_wait_ms", sa.Integer(), nullable=True))
    op.add_column(
        "runs",
        sa.Column("accounting_complete", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_runs_nonneg_run_queue_wait"),
        "runs",
        "queue_wait_ms IS NULL OR queue_wait_ms >= 0",
    )

    # ModelCalls: granular per-call configuration, digest, streaming TTFT, Ollama ns->ms durations, and completeness
    op.drop_constraint(
        op.f("ck_model_calls_valid_model_call_purpose"), "model_calls", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_model_calls_valid_model_call_purpose"),
        "model_calls",
        "purpose IN ('diagnostic', 'extraction', 'planning', 'answer', 'repair', "
        "'extract', 'plan', 'respond', 'tool_retry', 'other')",
    )
    op.drop_constraint(
        op.f("ck_model_calls_valid_model_call_status"), "model_calls", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_model_calls_valid_model_call_status"),
        "model_calls",
        "status IN ('completed', 'failed', 'timed_out', 'cancelled')",
    )

    op.add_column("model_calls", sa.Column("model_digest", sa.String(length=128), nullable=True))
    op.add_column(
        "model_calls",
        sa.Column("generation_config", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "model_calls",
        sa.Column("schema_or_prompt_version", sa.String(length=64), nullable=True),
    )
    op.add_column("model_calls", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("model_calls", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("model_calls", sa.Column("queue_wait_ms", sa.Integer(), nullable=True))
    op.add_column("model_calls", sa.Column("ttft_ms", sa.Integer(), nullable=True))
    op.add_column("model_calls", sa.Column("ollama_total_duration_ms", sa.Float(), nullable=True))
    op.add_column("model_calls", sa.Column("ollama_load_duration_ms", sa.Float(), nullable=True))
    op.add_column(
        "model_calls", sa.Column("ollama_prompt_eval_duration_ms", sa.Float(), nullable=True)
    )
    op.add_column("model_calls", sa.Column("ollama_eval_duration_ms", sa.Float(), nullable=True))
    op.add_column(
        "model_calls",
        sa.Column("accounting_complete", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "model_calls",
        sa.Column(
            "token_source",
            sa.String(length=24),
            server_default=sa.text("'unknown'"),
            nullable=False,
        ),
    )
    op.add_column(
        "model_calls",
        sa.Column("partial_output_chars", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("model_calls", sa.Column("error_code", sa.String(length=64), nullable=True))

    op.create_check_constraint(
        op.f("ck_model_calls_nonneg_mc_queue_wait"),
        "model_calls",
        "queue_wait_ms IS NULL OR queue_wait_ms >= 0",
    )
    op.create_check_constraint(
        op.f("ck_model_calls_nonneg_mc_latency"),
        "model_calls",
        "latency_ms IS NULL OR latency_ms >= 0",
    )
    op.create_check_constraint(
        op.f("ck_model_calls_nonneg_mc_ttft"),
        "model_calls",
        "ttft_ms IS NULL OR ttft_ms >= 0",
    )
    op.create_check_constraint(
        op.f("ck_model_calls_valid_model_call_token_source"),
        "model_calls",
        "token_source IN ('measured', 'unknown')",
    )
    op.create_check_constraint(
        op.f("ck_model_calls_nonneg_mc_partial_chars"),
        "model_calls",
        "partial_output_chars >= 0",
    )

    # Inference Leases: bounded cross-process concurrency and queue coordination without holding open txns
    op.create_table(
        "inference_leases",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "slot_name",
            sa.String(length=64),
            server_default=sa.text("'ollama_generation'"),
            nullable=False,
        ),
        sa.Column("owner_instance", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'released', 'cancelled', 'timed_out', 'expired')",
            name=op.f("ck_inference_leases_valid_inference_lease_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_inference_leases_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inference_leases")),
    )
    op.create_index(
        "ix_inference_leases_slot_status",
        "inference_leases",
        ["slot_name", "status", "queued_at"],
        unique=False,
    )
    op.create_index(
        "ix_inference_leases_expires",
        "inference_leases",
        ["status", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_inference_leases_expires", table_name="inference_leases")
    op.drop_index("ix_inference_leases_slot_status", table_name="inference_leases")
    op.drop_table("inference_leases")

    op.drop_constraint(op.f("ck_model_calls_nonneg_mc_partial_chars"), "model_calls", type_="check")
    op.drop_constraint(
        op.f("ck_model_calls_valid_model_call_token_source"), "model_calls", type_="check"
    )
    op.drop_constraint(op.f("ck_model_calls_nonneg_mc_ttft"), "model_calls", type_="check")
    op.drop_constraint(op.f("ck_model_calls_nonneg_mc_latency"), "model_calls", type_="check")
    op.drop_constraint(op.f("ck_model_calls_nonneg_mc_queue_wait"), "model_calls", type_="check")

    op.drop_column("model_calls", "error_code")
    op.drop_column("model_calls", "partial_output_chars")
    op.drop_column("model_calls", "token_source")
    op.drop_column("model_calls", "accounting_complete")
    op.drop_column("model_calls", "ollama_eval_duration_ms")
    op.drop_column("model_calls", "ollama_prompt_eval_duration_ms")
    op.drop_column("model_calls", "ollama_load_duration_ms")
    op.drop_column("model_calls", "ollama_total_duration_ms")
    op.drop_column("model_calls", "ttft_ms")
    op.drop_column("model_calls", "queue_wait_ms")
    op.drop_column("model_calls", "finished_at")
    op.drop_column("model_calls", "started_at")
    op.drop_column("model_calls", "schema_or_prompt_version")
    op.drop_column("model_calls", "generation_config")
    op.drop_column("model_calls", "model_digest")

    op.execute(sa.text("DELETE FROM model_calls WHERE status = 'cancelled'"))
    op.drop_constraint(
        op.f("ck_model_calls_valid_model_call_status"), "model_calls", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_model_calls_valid_model_call_status"),
        "model_calls",
        "status IN ('completed', 'failed', 'timed_out')",
    )
    op.execute(
        sa.text(
            "UPDATE model_calls SET purpose = 'other' "
            "WHERE purpose IN ('diagnostic', 'extraction', 'planning', 'answer', 'repair')"
        )
    )
    op.drop_constraint(
        op.f("ck_model_calls_valid_model_call_purpose"), "model_calls", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_model_calls_valid_model_call_purpose"),
        "model_calls",
        "purpose IN ('extract', 'plan', 'respond', 'tool_retry', 'other')",
    )

    op.drop_constraint(op.f("ck_runs_nonneg_run_queue_wait"), "runs", type_="check")
    op.drop_column("runs", "accounting_complete")
    op.drop_column("runs", "queue_wait_ms")
    op.drop_column("runs", "model_digest")
    op.execute(sa.text("DELETE FROM runs WHERE system_type = 'diagnostic' OR conversation_id IS NULL"))
    op.drop_constraint(op.f("ck_runs_valid_run_system_type"), "runs", type_="check")
    op.create_check_constraint(
        op.f("ck_runs_valid_run_system_type"),
        "runs",
        "system_type IN ('aura', 's1', 's2', 's3', 's4')",
    )
    op.drop_constraint(op.f("fk_runs_user_id_users"), "runs", type_="foreignkey")
    op.alter_column(
        "runs",
        "conversation_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
