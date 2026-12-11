"""SQLAlchemy ORM models for AURA persistent storage (Module 2).

Notes on design decisions:
- Composite `(id, user_id)` unique constraints on parent tables combined with composite
  foreign keys on child tables enforce cross-owner isolation at the database level.
- Exact `pgvector` cosine/L2 search is used initially (no approximate HNSW/IVFFlat index)
  to keep recall exact and schema migrations lean for expected research dataset sizes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

EMBEDDING_DIM = 384


def _utc_now_default():
    return func.now()


class User(Base):
    """Root user principal owning conversations, state, documents, and experiments."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, unique=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    state_capture_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    memory_retention_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    memory_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    preferences_cleared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    s4_profile_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    is_evaluation_principal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    experiment_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    evaluation_scope: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("memory_generation >= 1", name="positive_memory_generation"),
        CheckConstraint(
            "(NOT is_evaluation_principal) OR (experiment_owner_id IS NOT NULL AND evaluation_scope IS NOT NULL)",
            name="eval_principal_requires_owner_scope",
        ),
        UniqueConstraint("id", "experiment_owner_id", name="uq_users_id_eval_owner"),
        Index("uq_users_username_lower", func.lower(username), unique=True),
        Index("ix_users_experiment_owner", "experiment_owner_id"),
    )


class Session(Base):
    """User session storing hashed tokens, idle/absolute expiry, and revocation metadata."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (Index("ix_sessions_user_active", "user_id", "expires_at"),)


class Conversation(Base):
    """Multi-turn session scoped to a single owner and system (`aura` or `s1`-`s4`)."""

    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    system_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_diagnostic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    s4_profile_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    s4_profile_version_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4', 'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')",
            name="valid_system_type",
        ),
        UniqueConstraint("id", "user_id", name="uq_conversations_id_user"),
        Index("ix_conversations_user_recent", "user_id", desc("updated_at")),
    )


class Task(Base):
    """Explicit goal/task inside a conversation owning task-scoped state overrides."""

    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("status IN ('active', 'completed', 'expired')", name="valid_task_status"),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="RESTRICT",
            name="fk_tasks_conv_user",
        ),
        UniqueConstraint("id", "user_id", name="uq_tasks_id_user"),
        Index("ix_tasks_conv_status", "conversation_id", "status"),
        Index(
            "uq_tasks_one_active_per_conv",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )


class Run(Base):
    """Execution trace for a single turn across interactive chat or benchmark evaluation."""

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    system_type: Mapped[str] = mapped_column(String(32), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    user_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    assistant_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selected_document_ids: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    effective_state_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    plan_record: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    tool_results: Mapped[list[dict[str, Any]] | dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    context_budget_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    extraction_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    retrieval_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    extraction_committed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    memory_generation_at_start: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    done_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_digest: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generation_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_bundle_version: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queue_wait_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    accounting_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4', 'diagnostic', 'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')",
            name="valid_run_system_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_run_status",
        ),
        CheckConstraint("queue_wait_ms IS NULL OR queue_wait_ms >= 0", name="nonneg_run_queue_wait"),
        CheckConstraint("attempt_count >= 1", name="positive_run_attempt_count"),
        CheckConstraint("memory_generation_at_start >= 1", name="positive_run_mem_gen"),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="nonneg_run_latency"),
        CheckConstraint("prompt_tokens IS NULL OR prompt_tokens >= 0", name="nonneg_run_prompt_tok"),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="nonneg_run_completion_tok",
        ),
        CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name="nonneg_run_total_tok"),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="RESTRICT",
            name="fk_runs_conv_user",
        ),
        ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            ondelete="SET NULL",
            name="fk_runs_task_user",
        ),
        UniqueConstraint("id", "user_id", name="uq_runs_id_user"),
        UniqueConstraint("id", "user_id", "conversation_id", name="uq_runs_id_user_conv"),
        Index(
            "uq_runs_user_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_runs_owner_conv_created", "user_id", "conversation_id", desc("created_at")),
    )


class ModelCall(Base):
    """Individual LLM invocation contributing to a Run's token and latency accounting."""

    __tablename__ = "model_calls"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_retry: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_digest: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generation_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    schema_or_prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    done_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queue_wait_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ollama_total_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ollama_load_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ollama_prompt_eval_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ollama_eval_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    accounting_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    token_source: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    partial_output_chars: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint(
            "purpose IN ('diagnostic', 'extraction', 'planning', 'answer', 'repair', "
            "'extract', 'plan', 'respond', 'tool_retry', 'other')",
            name="valid_model_call_purpose",
        ),
        CheckConstraint("attempt_number >= 1", name="positive_attempt_number"),
        CheckConstraint(
            "status IN ('completed', 'failed', 'timed_out', 'cancelled')",
            name="valid_model_call_status",
        ),
        CheckConstraint("queue_wait_ms IS NULL OR queue_wait_ms >= 0", name="nonneg_mc_queue_wait"),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="nonneg_mc_latency"),
        CheckConstraint("ttft_ms IS NULL OR ttft_ms >= 0", name="nonneg_mc_ttft"),
        CheckConstraint(
            "token_source IN ('measured', 'unknown')",
            name="valid_model_call_token_source",
        ),
        CheckConstraint("partial_output_chars >= 0", name="nonneg_mc_partial_chars"),
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="CASCADE",
            name="fk_model_calls_run_user",
        ),
        Index("ix_model_calls_run", "run_id", "attempt_number"),
    )


class Message(Base):
    """Ordered conversation message with optional run linkage and lifecycle status."""

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_num: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="completed", server_default=text("'completed'")
    )
    state_extraction_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_diagnostic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant', 'system', 'tool')", name="valid_msg_role"),
        CheckConstraint("sequence_num >= 1", name="positive_msg_sequence"),
        CheckConstraint(
            "status IN ('completed', 'pending', 'error', 'cancelled')",
            name="valid_msg_status",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
            name="fk_messages_conv_user",
        ),
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="SET NULL",
            name="fk_messages_run_user",
        ),
        UniqueConstraint("conversation_id", "sequence_num", name="uq_messages_conv_seq"),
        UniqueConstraint("id", "user_id", name="uq_messages_id_user"),
        Index("ix_messages_conv_seq", "conversation_id", "sequence_num"),
    )


class StateItem(Base):
    """Structured AURA user preference/state entry with provenance and revisioning."""

    __tablename__ = "state_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    field_key: Mapped[str] = mapped_column(String(32), nullable=False)
    value_json: Mapped[dict[str, Any] | list[Any] | str | int | float | bool] = mapped_column(
        JSONB, nullable=False
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    turn_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50, server_default=text("50"))
    active_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default=text("'active'")
    )
    expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    memory_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    key_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    source_sequence_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "field_key IN ('answer_length', 'language', 'example_style', 'knowledge_level', 'current_goal', 'urgency')",
            name="valid_state_field_key",
        ),
        CheckConstraint("scope IN ('persistent', 'task', 'turn')", name="valid_state_scope"),
        CheckConstraint(
            "(scope = 'persistent' AND task_id IS NULL AND turn_id IS NULL) "
            "OR (scope = 'task' AND task_id IS NOT NULL) "
            "OR (scope = 'turn' AND turn_id IS NOT NULL)",
            name="required_scope_reference",
        ),
        CheckConstraint("origin IN ('explicit', 'inferred', 'manual')", name="valid_state_origin"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
            name="valid_confidence_range",
        ),
        CheckConstraint(
            "active_status IN ('active', 'overridden', 'superseded', 'expired', 'disabled', 'deleted')",
            name="valid_state_active_status",
        ),
        CheckConstraint("revision >= 1", name="positive_state_revision"),
        CheckConstraint("memory_generation >= 1", name="positive_state_mem_gen"),
        CheckConstraint("key_generation >= 1", name="positive_state_key_gen"),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="SET NULL",
            name="fk_state_items_conv_user",
        ),
        ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            ondelete="RESTRICT",
            name="fk_state_items_task_user",
        ),
        ForeignKeyConstraint(
            ["turn_id", "user_id"],
            ["messages.id", "messages.user_id"],
            ondelete="RESTRICT",
            name="fk_state_items_turn_user",
        ),
        ForeignKeyConstraint(
            ["source_message_id", "user_id"],
            ["messages.id", "messages.user_id"],
            ondelete="SET NULL",
            name="fk_state_items_src_msg_user",
        ),
        ForeignKeyConstraint(
            ["superseded_by_id", "user_id"],
            ["state_items.id", "state_items.user_id"],
            ondelete="SET NULL",
            name="fk_state_items_superseded_user",
        ),
        UniqueConstraint("id", "user_id", name="uq_state_items_id_user"),
        Index(
            "ix_state_items_active_lookup",
            "user_id",
            "field_key",
            "scope",
            "active_status",
            postgresql_where=text("active_status = 'active'"),
        ),
        Index(
            "uq_state_active_persistent_key",
            "user_id",
            "field_key",
            unique=True,
            postgresql_where=text("scope = 'persistent' AND active_status = 'active'"),
        ),
        Index(
            "uq_state_active_task_key",
            "user_id",
            "task_id",
            "field_key",
            unique=True,
            postgresql_where=text("scope = 'task' AND active_status = 'active' AND task_id IS NOT NULL"),
        ),
        Index(
            "uq_state_active_turn_key",
            "user_id",
            "turn_id",
            "field_key",
            unique=True,
            postgresql_where=text("scope = 'turn' AND active_status = 'active' AND turn_id IS NOT NULL"),
        ),
        Index(
            "ix_state_items_source_ordering",
            "user_id",
            "field_key",
            "scope",
            "source_sequence_num",
            "created_at",
        ),
    )


class StateEvent(Base):
    """Immutable audit log entry for every StateItem creation, mutation, or outcome."""

    __tablename__ = "state_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    state_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    field_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    old_value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    operation: Mapped[str] = mapped_column(String(24), nullable=False)
    outcome: Mapped[str] = mapped_column(
        String(24), nullable=False, default="applied", server_default=text("'applied'")
    )
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    memory_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint(
            "operation IN ('create', 'update', 'override', 'supersede', 'expire', 'disable', 'restore', 'delete', 'ignore', 'reject', 'forget', 'complete_task')",
            name="valid_state_event_op",
        ),
        CheckConstraint(
            "outcome IN ('applied', 'superseded', 'ignored', 'rejected', 'expired', 'deleted')",
            name="valid_state_event_outcome",
        ),
        CheckConstraint(
            "source IN ('explicit', 'inferred', 'manual', 'system')",
            name="valid_state_event_source",
        ),
        CheckConstraint("memory_generation >= 1", name="positive_state_event_mem_gen"),
        ForeignKeyConstraint(
            ["state_item_id", "user_id"],
            ["state_items.id", "state_items.user_id"],
            ondelete="CASCADE",
            name="fk_state_events_item_user",
        ),
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="SET NULL",
            name="fk_state_events_run_user",
        ),
        Index("ix_state_events_item_created", "state_item_id", desc("created_at")),
        Index("ix_state_events_user_created", "user_id", desc("created_at")),
    )


class StateKeyBarrier(Base):
    """Per-key forgetting version barrier preventing superseded/delayed re-creation."""

    __tablename__ = "state_key_barriers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    field_key: Mapped[str] = mapped_column(String(32), nullable=False)
    key_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    forgotten_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "field_key IN ('answer_length', 'language', 'example_style', 'knowledge_level', 'current_goal', 'urgency')",
            name="valid_barrier_field_key",
        ),
        CheckConstraint("key_generation >= 1", name="positive_barrier_key_gen"),
        UniqueConstraint("user_id", "field_key", name="uq_state_key_barriers_user_field"),
    )


class Document(Base):
    """User-owned knowledge document for document_rag indexing."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_uri: Mapped[str] = mapped_column(String(1024), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="uploading", server_default=text("'uploading'")
    )
    active_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    target_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    chunking_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('uploading', 'processing', 'ready', 'failed', 'cancelled')",
            name="valid_document_status",
        ),
        CheckConstraint("size_bytes >= 0", name="nonneg_doc_size"),
        CheckConstraint("active_version >= 0", name="nonneg_doc_active_version"),
        CheckConstraint("target_version >= 1", name="pos_doc_target_version"),
        UniqueConstraint("id", "user_id", name="uq_documents_id_user"),
        Index("ix_documents_user_status", "user_id", "status"),
        Index("ix_documents_user_hash", "user_id", "content_hash"),
    )


class DocumentChunk(Base):
    """Segmented document span with provenance and pgvector embedding."""

    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ingestion_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunking_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint("chunk_index >= 0", name="nonneg_chunk_index"),
        CheckConstraint("ingestion_version >= 1", name="pos_chunk_ingestion_version"),
        ForeignKeyConstraint(
            ["document_id", "user_id"],
            ["documents.id", "documents.user_id"],
            ondelete="CASCADE",
            name="fk_doc_chunks_doc_user",
        ),
        UniqueConstraint(
            "document_id",
            "ingestion_version",
            "chunk_index",
            name="uq_doc_chunks_doc_ver_idx",
        ),
        Index("ix_doc_chunks_doc_ver_idx", "document_id", "ingestion_version", "chunk_index"),
    )


class Experiment(Base):
    """Reproducible evaluation experiment batch comparing AURA and S1-S4."""

    __tablename__ = "experiments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="development_smoke", server_default=text("'development_smoke'")
    )
    split: Mapped[str] = mapped_column(
        String(32), nullable=False, default="dev", server_default=text("'dev'")
    )
    dataset_release_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_bundle_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_digest: Mapped[str | None] = mapped_column(String(128), nullable=True)
    execution_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42, server_default=text("42"))
    repetitions: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    generation_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    systems_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    ablation_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    manifest_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_experiment_status",
        ),
        CheckConstraint(
            "mode IN ('development_smoke', 'validation', 'research')",
            name="valid_experiment_mode",
        ),
        CheckConstraint(
            "split IN ('dev', 'validation', 'held_out_candidate')",
            name="valid_experiment_split",
        ),
        CheckConstraint("repetitions >= 1", name="positive_experiment_repetitions"),
        UniqueConstraint("id", "user_id", name="uq_experiments_id_user"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_experiments_user_idem"),
        Index("ix_experiments_user_created", "user_id", desc("created_at")),
    )


class CaseRun(Base):
    """Individual benchmark case/repetition/turn execution inside an Experiment."""

    __tablename__ = "case_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    system_type: Mapped[str] = mapped_column(String(32), nullable=False)
    case_id: Mapped[str] = mapped_column(String(128), nullable=False)
    repetition: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    execution_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_warmup: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    eval_principal_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    results_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4', 'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')",
            name="valid_case_run_system",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'blocked', 'cancelled')",
            name="valid_case_run_status",
        ),
        CheckConstraint("repetition >= 1", name="positive_repetition"),
        CheckConstraint("turn_number >= 1", name="positive_turn_number"),
        CheckConstraint(
            "run_id IS NULL OR (eval_principal_user_id IS NOT NULL AND conversation_id IS NOT NULL)",
            name="caserun_run_requires_principal_conv",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            ondelete="CASCADE",
            name="fk_case_runs_exp_user",
        ),
        ForeignKeyConstraint(
            ["eval_principal_user_id", "user_id"],
            ["users.id", "users.experiment_owner_id"],
            ondelete="RESTRICT",
            name="fk_case_runs_principal_owner",
        ),
        ForeignKeyConstraint(
            ["run_id", "eval_principal_user_id", "conversation_id"],
            ["runs.id", "runs.user_id", "runs.conversation_id"],
            ondelete="RESTRICT",
            name="fk_case_runs_run_principal_conv",
        ),
        UniqueConstraint(
            "experiment_id",
            "system_type",
            "case_id",
            "repetition",
            "turn_number",
            name="uq_case_runs_identity",
        ),
        UniqueConstraint("id", "user_id", name="uq_case_runs_id_user"),
        Index("ix_case_runs_exp_sys_case", "experiment_id", "system_type", "case_id"),
        Index("ix_case_runs_exp_order", "experiment_id", "execution_order", "turn_number"),
    )


class MemoryEmbedding(Base):
    """Vector memory entry for conversation messages (isolated by owner & namespace)."""

    __tablename__ = "memory_embeddings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    system_type: Mapped[str] = mapped_column(String(32), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    case_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chunk_index: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    chunk_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunking_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    memory_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    is_diagnostic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embedding_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint(
            "system_type IN ('aura', 's1', 's2', 's3', 's4', 'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')",
            name="valid_memory_system_type",
        ),
        CheckConstraint("chunk_index >= 0", name="nonneg_mem_chunk_index"),
        CheckConstraint("memory_generation >= 1", name="positive_mem_generation"),
        ForeignKeyConstraint(
            ["source_message_id", "user_id"],
            ["messages.id", "messages.user_id"],
            ondelete="CASCADE",
            name="fk_mem_emb_msg_user",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
            name="fk_mem_emb_conv_user",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            ondelete="SET NULL",
            name="fk_mem_emb_exp_user",
        ),
        UniqueConstraint("source_message_id", "chunk_index", name="uq_mem_emb_msg_chunk"),
        Index(
            "ix_mem_emb_lookup",
            "user_id",
            "system_type",
            "conversation_id",
            postgresql_where=text("is_eligible = true AND deleted_at IS NULL"),
        ),
        Index(
            "ix_mem_emb_retrieval",
            "user_id",
            "system_type",
            "memory_generation",
            "is_diagnostic",
            postgresql_where=text("is_eligible = true AND deleted_at IS NULL"),
        ),
    )


class EvaluationLabel(Base):
    """Human/rubric review label attached to benchmark cases, turns, and metrics."""

    __tablename__ = "evaluation_labels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    case_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    case_id: Mapped[str] = mapped_column(String(128), nullable=False)
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    reviewed_value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    reviewer_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("turn_number >= 1", name="positive_eval_label_turn"),
        CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected', 'needs_revision')",
            name="valid_review_status",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "user_id"],
            ["experiments.id", "experiments.user_id"],
            ondelete="SET NULL",
            name="fk_eval_labels_exp_user",
        ),
        ForeignKeyConstraint(
            ["case_run_id", "user_id"],
            ["case_runs.id", "case_runs.user_id"],
            ondelete="CASCADE",
            name="fk_eval_labels_case_run_user",
        ),
        Index("ix_eval_labels_case_metric", "case_id", "turn_number", "metric_name"),
    )


class Job(Base):
    """Background worker job queue entry with lease/heartbeat tracking."""

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    fencing_token: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'leased', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_job_status",
        ),
        CheckConstraint("attempts >= 0", name="nonneg_job_attempts"),
        CheckConstraint("max_attempts >= 1", name="positive_job_max_attempts"),
        CheckConstraint("fencing_token >= 0", name="nonneg_job_fencing"),
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="CASCADE",
            name="fk_jobs_run_user",
        ),
        Index(
            "ix_jobs_pending",
            "status",
            "created_at",
            postgresql_where=text("status IN ('pending', 'leased')"),
        ),
        Index(
            "ix_jobs_claimable",
            "job_type",
            "status",
            "run_after",
            "created_at",
        ),
        Index("ix_jobs_document", "document_id"),
        Index("ix_jobs_run", "run_id"),
    )


class RunEvent(Base):
    """Monotonic per-run durable lifecycle and token-stream event log (Module 8+)."""

    __tablename__ = "run_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint("seq >= 1", name="positive_run_event_seq"),
        CheckConstraint("attempt_number >= 1", name="positive_run_event_attempt"),
        CheckConstraint(
            "event_type IN ('accepted', 'retry_started', 'stage_started', 'stage_completed', "
            "'state_updated', 'plan_ready', 'tool_result', 'text_delta', 'completed', 'failed', 'cancelled')",
            name="valid_run_event_type",
        ),
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["runs.id", "runs.user_id"],
            ondelete="CASCADE",
            name="fk_run_events_run_user",
        ),
        UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),
        Index("ix_run_events_run_seq", "run_id", "seq"),
    )


class StorageCleanup(Base):
    """Durable, retryable physical storage cleanup queue surviving document/account teardown."""

    __tablename__ = "storage_cleanups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    storage_uri: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'completed', 'failed')",
            name="valid_storage_cleanup_status",
        ),
        CheckConstraint("attempts >= 0", name="nonneg_cleanup_attempts"),
        Index("ix_storage_cleanups_status", "status", "created_at"),
    )


class IdempotencyRecord(Base):
    """Operation-scoped idempotency record for duplicate-request and retry handling."""

    __tablename__ = "idempotency_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="in_progress", server_default=text("'in_progress'")
    )
    response_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed')",
            name="valid_idempotency_status",
        ),
        CheckConstraint("attempt_count >= 1", name="positive_idempotency_attempts"),
        UniqueConstraint("user_id", "operation", "idempotency_key", name="uq_idempotency_scope"),
    )


class AuthRateLimit(Base):
    """Persisted multi-process rate-limit buckets for login and registration."""

    __tablename__ = "auth_rate_limits"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bucket_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="nonneg_rate_limit_attempts"),
        Index("ix_auth_rate_limits_blocked", "blocked_until"),
    )


class InferenceLease(Base):
    """PostgreSQL-backed bounded queue and active generation lease table (Module 4+)."""

    __tablename__ = "inference_leases"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    slot_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="ollama_generation", server_default=text("'ollama_generation'")
    )
    owner_instance: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'released', 'cancelled', 'timed_out', 'expired')",
            name="valid_inference_lease_status",
        ),
        Index("ix_inference_leases_slot_status", "slot_name", "status", "queued_at"),
        Index("ix_inference_leases_expires", "status", "lease_expires_at"),
    )


class WorkerHeartbeat(Base):
    """Lightweight worker process liveness heartbeat table for truthful readiness reporting."""

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="idle", server_default=text("'idle'")
    )
    active_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_utc_now_default()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('idle', 'busy', 'stopped')",
            name="valid_worker_heartbeat_status",
        ),
        Index("ix_worker_heartbeats_status_seen", "status", "last_seen_at"),
    )
