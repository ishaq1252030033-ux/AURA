"""Typed Pydantic contracts for owner-scoped conversation endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.models import DiagnosticAttemptSummary


class ConversationSummary(BaseModel):
    """Conversation metadata item visible to its authenticated owner."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    system_type: Literal["aura", "s1", "s2", "s3", "s4"]
    title: str | None
    s4_profile_snapshot: dict[str, Any] | None = None
    s4_profile_version_hash: str | None = None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MessageSummary(BaseModel):
    """Ordered conversation message summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    run_id: uuid.UUID | None = None
    role: Literal["user", "assistant", "system", "tool"]
    content: str
    sequence_num: int
    status: Literal["completed", "pending", "error", "cancelled"]
    state_extraction_eligible: bool
    is_truncated: bool = False
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime


class ConversationRunSummary(BaseModel):
    """Persisted run summary attached to loaded conversation history."""

    run_id: uuid.UUID
    task_id: uuid.UUID | None = None
    user_message_id: uuid.UUID | None = None
    assistant_message_id: uuid.UUID | None = None
    system_type: str
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    done_reason: str | None = None
    is_truncated: bool = False
    current_stage: str | None = None
    attempt_count: int = 1
    selected_document_ids: list[uuid.UUID] = Field(default_factory=list)
    effective_state_snapshot: dict[str, Any] | None = None
    plan_record: dict[str, Any] | None = None
    tool_results: list[dict[str, Any]] | None = None
    context_budget: dict[str, Any] | None = None
    retrieval_result: dict[str, Any] | None = None
    model_name: str
    model_digest: str | None = None
    prompt_bundle_version: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool = True
    latency_ms: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    last_event_seq: int = 0
    attempts: list[DiagnosticAttemptSummary] = Field(default_factory=list)
    created_at: datetime
    finished_at: datetime | None = None


class ConversationDetailResponse(BaseModel):
    """Owner-scoped conversation with ordered messages and associated run telemetry."""

    conversation: ConversationSummary
    messages: list[MessageSummary]
    runs: list[ConversationRunSummary] = Field(default_factory=list)
    total_messages: int = 0
    has_older_messages: bool = False
    oldest_loaded_seq: int | None = None
    newest_loaded_seq: int | None = None


class DeleteConversationResponse(BaseModel):
    """Summary of conversation removal while preserving persistent state items."""

    deleted: bool = True
    conversation_id: uuid.UUID
    messages_deleted: int
    runs_deleted: int
    tasks_deleted: int
    scoped_state_items_deleted: int
    persistent_state_items_unlinked: int
    memory_embeddings_deleted: int
