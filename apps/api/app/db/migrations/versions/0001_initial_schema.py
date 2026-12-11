"""Initial AURA PostgreSQL + pgvector schema (Module 2)

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-07 01:10:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_pgvector_extension() -> None:
    """Enable pgvector and surface an actionable privilege/availability error on failure."""
    try:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    except SQLAlchemyError as exc:
        raise RuntimeError(
            "Failed to enable PostgreSQL 'vector' extension. Ensure pgvector is installed on "
            "the PostgreSQL server and the configured database role has CREATE privilege on "
            "the target database (or pre-create the extension as a superuser)."
        ) from exc


def upgrade() -> None:
    _ensure_pgvector_extension()

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "state_capture_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "memory_retention_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("s4_profile_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )

    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_sessions_token_hash")),
    )
    op.create_index("ix_sessions_user_active", "sessions", ["user_id", "expires_at"], unique=False)

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("system_type", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4')",
            name=op.f("ck_conversations_valid_system_type"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_conversations_user_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("id", "user_id", name="uq_conversations_id_user"),
    )
    op.create_index(
        "ix_conversations_user_recent",
        "conversations",
        ["user_id", sa.literal_column("updated_at DESC")],
        unique=False,
    )

    op.create_table(
        "tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'active'"), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active', 'completed', 'expired')", name=op.f("ck_tasks_valid_task_status")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            name="fk_tasks_conv_user",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
        sa.UniqueConstraint("id", "user_id", name="uq_tasks_id_user"),
    )
    op.create_index("ix_tasks_conv_status", "tasks", ["conversation_id", "status"], unique=False)

    op.create_table(
        "runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("system_type", sa.String(length=16), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("effective_state_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("plan_record", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("tool_results", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("generation_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("prompt_bundle_version", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4')",
            name=op.f("ck_runs_valid_run_system_type"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_runs_valid_run_status"),
        ),
        sa.CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name=op.f("ck_runs_nonneg_run_latency")),
        sa.CheckConstraint("prompt_tokens IS NULL OR prompt_tokens >= 0", name=op.f("ck_runs_nonneg_run_prompt_tok")),
        sa.CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name=op.f("ck_runs_nonneg_run_completion_tok"),
        ),
        sa.CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name=op.f("ck_runs_nonneg_run_total_tok")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            name="fk_runs_conv_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            name="fk_runs_task_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_runs")),
        sa.UniqueConstraint("id", "user_id", name="uq_runs_id_user"),
    )
    op.create_index(
        "uq_runs_user_idempotency",
        "runs",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_runs_owner_conv_created",
        "runs",
        ["user_id", "conversation_id", sa.literal_column("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "model_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("is_retry", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "purpose IN ('extract', 'plan', 'respond', 'tool_retry', 'other')",
            name=op.f("ck_model_calls_valid_model_call_purpose"),
        ),
        sa.CheckConstraint("attempt_number >= 1", name=op.f("ck_model_calls_positive_attempt_number")),
        sa.CheckConstraint(
            "status IN ('completed', 'failed', 'timed_out')",
            name=op.f("ck_model_calls_valid_model_call_status"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            name="fk_model_calls_run_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_calls")),
    )
    op.create_index("ix_model_calls_run", "model_calls", ["run_id", "attempt_number"], unique=False)

    op.create_table(
        "messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sequence_num", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'completed'"), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('user', 'assistant', 'system', 'tool')", name=op.f("ck_messages_valid_msg_role")),
        sa.CheckConstraint("sequence_num >= 1", name=op.f("ck_messages_positive_msg_sequence")),
        sa.CheckConstraint(
            "status IN ('completed', 'pending', 'error', 'cancelled')",
            name=op.f("ck_messages_valid_msg_status"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            name="fk_messages_conv_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            name="fk_messages_run_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint("conversation_id", "sequence_num", name="uq_messages_conv_seq"),
        sa.UniqueConstraint("id", "user_id", name="uq_messages_id_user"),
    )
    op.create_index("ix_messages_conv_seq", "messages", ["conversation_id", "sequence_num"], unique=False)

    op.create_table(
        "state_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_key", sa.String(length=32), nullable=False),
        sa.Column("value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("turn_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("source_message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("50"), nullable=False),
        sa.Column("active_status", sa.String(length=16), server_default=sa.text("'active'"), nullable=False),
        sa.Column("expiry", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("superseded_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "field_key IN ('answer_length', 'language', 'example_style', 'knowledge_level', 'current_goal', 'urgency')",
            name=op.f("ck_state_items_valid_state_field_key"),
        ),
        sa.CheckConstraint("scope IN ('persistent', 'task', 'turn')", name=op.f("ck_state_items_valid_state_scope")),
        sa.CheckConstraint(
            "(scope = 'persistent' AND task_id IS NULL AND turn_id IS NULL) "
            "OR (scope = 'task' AND task_id IS NOT NULL) "
            "OR (scope = 'turn' AND turn_id IS NOT NULL)",
            name=op.f("ck_state_items_required_scope_reference"),
        ),
        sa.CheckConstraint("origin IN ('explicit', 'inferred', 'manual')", name=op.f("ck_state_items_valid_state_origin")),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
            name=op.f("ck_state_items_valid_confidence_range"),
        ),
        sa.CheckConstraint(
            "active_status IN ('active', 'overridden', 'superseded', 'expired', 'disabled', 'deleted')",
            name=op.f("ck_state_items_valid_state_active_status"),
        ),
        sa.CheckConstraint("revision >= 1", name=op.f("ck_state_items_positive_state_revision")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_state_items_user_id_users"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            name="fk_state_items_conv_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            name="fk_state_items_task_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["turn_id", "user_id"],
            ["messages.id", "messages.user_id"],
            name="fk_state_items_turn_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id", "user_id"],
            ["messages.id", "messages.user_id"],
            name="fk_state_items_src_msg_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_id", "user_id"],
            ["state_items.id", "state_items.user_id"],
            name="fk_state_items_superseded_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_items")),
        sa.UniqueConstraint("id", "user_id", name="uq_state_items_id_user"),
    )
    op.create_index(
        "ix_state_items_active_lookup",
        "state_items",
        ["user_id", "field_key", "scope", "active_status"],
        unique=False,
        postgresql_where=sa.text("active_status = 'active'"),
    )

    op.create_table(
        "state_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("old_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("operation", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "operation IN ('create', 'update', 'override', 'supersede', 'expire', 'disable', 'restore', 'delete')",
            name=op.f("ck_state_events_valid_state_event_op"),
        ),
        sa.CheckConstraint(
            "source IN ('explicit', 'inferred', 'manual', 'system')",
            name=op.f("ck_state_events_valid_state_event_source"),
        ),
        sa.ForeignKeyConstraint(
            ["state_item_id", "user_id"],
            ["state_items.id", "state_items.user_id"],
            name="fk_state_events_item_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            name="fk_state_events_run_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_events")),
    )
    op.create_index(
        "ix_state_events_item_created",
        "state_events",
        ["state_item_id", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_state_events_user_created",
        "state_events",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("storage_uri", sa.String(length=1024), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'uploading'"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('uploading', 'processing', 'ready', 'failed', 'cancelled')",
            name=op.f("ck_documents_valid_document_status"),
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_documents_nonneg_doc_size")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_documents_user_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("id", "user_id", name="uq_documents_id_user"),
    )
    op.create_index("ix_documents_user_status", "documents", ["user_id", "status"], unique=False)

    op.create_table(
        "document_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("section_title", sa.String(length=512), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_revision", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("chunk_index >= 0", name=op.f("ck_document_chunks_nonneg_chunk_index")),
        sa.ForeignKeyConstraint(
            ["document_id", "user_id"],
            ["documents.id", "documents.user_id"],
            name="fk_doc_chunks_doc_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_chunks")),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_doc_chunks_doc_idx"),
    )
    op.create_index("ix_doc_chunks_doc_idx", "document_chunks", ["document_id", "chunk_index"], unique=False)

    op.create_table(
        "experiments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("dataset_hash", sa.String(length=64), nullable=False),
        sa.Column("prompt_bundle_version", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("generation_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("systems_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ablation_config", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'pending'"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_experiments_valid_experiment_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_experiments_user_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiments")),
        sa.UniqueConstraint("id", "user_id", name="uq_experiments_id_user"),
    )
    op.create_index(
        "ix_experiments_user_created",
        "experiments",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "case_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("experiment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("system_type", sa.String(length=16), nullable=False),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("repetition", sa.Integer(), nullable=False),
        sa.Column("turn_number", sa.Integer(), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("results_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4')",
            name=op.f("ck_case_runs_valid_case_run_system"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name=op.f("ck_case_runs_valid_case_run_status"),
        ),
        sa.CheckConstraint("repetition >= 1", name=op.f("ck_case_runs_positive_repetition")),
        sa.CheckConstraint("turn_number >= 1", name=op.f("ck_case_runs_positive_turn_number")),
        sa.ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            name="fk_case_runs_exp_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            name="fk_case_runs_run_user",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_runs")),
        sa.UniqueConstraint("id", "user_id", name="uq_case_runs_id_user"),
        sa.UniqueConstraint(
            "experiment_id",
            "system_type",
            "case_id",
            "repetition",
            "turn_number",
            name="uq_case_runs_identity",
        ),
    )
    op.create_index(
        "ix_case_runs_exp_sys_case",
        "case_runs",
        ["experiment_id", "system_type", "case_id"],
        unique=False,
    )

    op.create_table(
        "memory_embeddings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("system_type", sa.String(length=16), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("experiment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("case_id", sa.String(length=128), nullable=True),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("embedding_revision", sa.String(length=64), nullable=True),
        sa.Column("is_eligible", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4')",
            name=op.f("ck_memory_embeddings_valid_memory_system_type"),
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id", "user_id"],
            ["messages.id", "messages.user_id"],
            name="fk_mem_emb_msg_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            name="fk_mem_emb_conv_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            name="fk_mem_emb_exp_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_embeddings")),
    )
    op.create_index(
        "ix_mem_emb_lookup",
        "memory_embeddings",
        ["user_id", "system_type", "conversation_id"],
        unique=False,
        postgresql_where=sa.text("is_eligible = true AND deleted_at IS NULL"),
    )

    op.create_table(
        "evaluation_labels",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("experiment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("case_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("turn_number", sa.Integer(), nullable=False),
        sa.Column("metric_name", sa.String(length=64), nullable=False),
        sa.Column("expected_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reviewed_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reviewer_ref", sa.String(length=128), nullable=False),
        sa.Column(
            "review_status", sa.String(length=24), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("turn_number >= 1", name=op.f("ck_evaluation_labels_positive_eval_label_turn")),
        sa.CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected', 'needs_revision')",
            name=op.f("ck_evaluation_labels_valid_review_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_evaluation_labels_user_id_users"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            name="fk_eval_labels_exp_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["case_run_id", "user_id"],
            ["case_runs.id", "case_runs.user_id"],
            name="fk_eval_labels_case_run_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_labels")),
    )
    op.create_index(
        "ix_eval_labels_case_metric",
        "evaluation_labels",
        ["case_id", "turn_number", "metric_name"],
        unique=False,
    )

    op.create_table(
        "jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'leased', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_jobs_valid_job_status"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_nonneg_job_attempts")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_jobs_positive_job_max_attempts")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_jobs_user_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index(
        "ix_jobs_pending",
        "jobs",
        ["status", "created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'leased')"),
    )

    op.create_table(
        "idempotency_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'in_progress'"), nullable=False),
        sa.Column("response_status_code", sa.Integer(), nullable=True),
        sa.Column("response_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("resource_type", sa.String(length=64), nullable=True),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed')",
            name=op.f("ck_idempotency_records_valid_idempotency_status"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 1", name=op.f("ck_idempotency_records_positive_idempotency_attempts")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_idempotency_records_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_records")),
        sa.UniqueConstraint("user_id", "operation", "idempotency_key", name="uq_idempotency_scope"),
    )


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_index("ix_jobs_pending", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("ix_eval_labels_case_metric", table_name="evaluation_labels")
    op.drop_table("evaluation_labels")
    op.drop_index("ix_mem_emb_lookup", table_name="memory_embeddings")
    op.drop_table("memory_embeddings")
    op.drop_index("ix_case_runs_exp_sys_case", table_name="case_runs")
    op.drop_table("case_runs")
    op.drop_index("ix_experiments_user_created", table_name="experiments")
    op.drop_table("experiments")
    op.drop_index("ix_doc_chunks_doc_idx", table_name="document_chunks")
    op.drop_table("document_chunks")
    op.drop_index("ix_documents_user_status", table_name="documents")
    op.drop_table("documents")
    op.drop_index("ix_state_events_user_created", table_name="state_events")
    op.drop_index("ix_state_events_item_created", table_name="state_events")
    op.drop_table("state_events")
    op.drop_index("ix_state_items_active_lookup", table_name="state_items")
    op.drop_table("state_items")
    op.drop_index("ix_messages_conv_seq", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_model_calls_run", table_name="model_calls")
    op.drop_table("model_calls")
    op.drop_index("ix_runs_owner_conv_created", table_name="runs")
    op.drop_index("uq_runs_user_idempotency", table_name="runs")
    op.drop_table("runs")
    op.drop_index("ix_tasks_conv_status", table_name="tasks")
    op.drop_table("tasks")
    op.drop_index("ix_conversations_user_recent", table_name="conversations")
    op.drop_table("conversations")
    op.drop_index("ix_sessions_user_active", table_name="sessions")
    op.drop_table("sessions")
    op.drop_table("users")
