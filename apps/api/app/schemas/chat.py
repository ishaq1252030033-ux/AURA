"""Typed Pydantic contracts for Module 8 interactive AURA chat turns, run snapshots, and SSE events."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.conversations import ConversationSummary, MessageSummary
from app.schemas.models import DiagnosticAttemptSummary


class ChatTurnSubmitRequest(BaseModel):
    """Authenticated request body for submitting an AURA turn to a conversation."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=16000)
    selected_document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=25)
    task_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ChatTurnCreateRequest(ChatTurnSubmitRequest):
    """Atomic conversation creation + turn submission request for new AURA chats."""

    conversation_id: uuid.UUID | None = None
    system_type: Literal["aura", "s1", "s2", "s3", "s4"] = "aura"
    title: str | None = Field(default=None, max_length=255)


class ChatTurnAcceptedResponse(BaseModel):
    """Response confirming atomic user-turn + run + durable job creation (or idempotent replay)."""

    idempotent_replay: bool = False
    conversation: ConversationSummary
    user_message: MessageSummary
    run_id: uuid.UUID
    run_status: Literal["pending", "running", "completed", "failed", "cancelled"]
    attempt_count: int
    job_id: uuid.UUID | None = None
    last_event_seq: int = 1


class RunEventItem(BaseModel):
    """Single persisted monotonic event from `run_events`."""

    id: uuid.UUID
    run_id: uuid.UUID
    seq: int
    attempt_number: int
    event_type: str
    stage: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class RunSnapshotResponse(BaseModel):
    """Full owner-scoped execution snapshot of one AURA turn `Run`."""

    run_id: uuid.UUID
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    user_message_id: uuid.UUID | None = None
    assistant_message_id: uuid.UUID | None = None
    assistant_message: MessageSummary | None = None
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
    extraction_result: dict[str, Any] | None = None
    retrieval_result: dict[str, Any] | None = None
    model_name: str
    model_digest: str | None = None
    generation_config: dict[str, Any] = Field(default_factory=dict)
    prompt_bundle_version: str
    queue_wait_ms: int | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool = True
    error_code: str | None = None
    error_message: str | None = None
    cancellation_requested: bool = False
    attempts: list[DiagnosticAttemptSummary] = Field(default_factory=list)
    last_event_seq: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class RunCancelResponse(BaseModel):
    """Response confirming cooperative cancellation persistence or terminal run status."""

    run_id: uuid.UUID
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    cancellation_requested: bool
    message: str
