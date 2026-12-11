"""Typed request and response schemas for Module 6 extraction diagnostics."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.models import DiagnosticRunSummary
from app.schemas.state import StateFieldKey, StateOverviewResponse, StateScope


class DiagnosticExtractionRequest(BaseModel):
    """Bounded payload for previewing or explicitly applying diagnostic extraction."""

    model_config = ConfigDict(extra="forbid")

    message_text: str = Field(..., min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    has_prior_assistant_turn: bool | None = None
    previous_turn_applied_preferences: dict[str, str] | None = None

    @field_validator("message_text")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Diagnostic message_text cannot be empty.")
        return trimmed


class DiagnosticExtractionProposalOut(BaseModel):
    """Validated proposal preview or applied candidate with exact source span."""

    field_key: StateFieldKey
    value: str
    scope: StateScope
    classification: Literal["explicit", "inferred"]
    source_span: str
    span_start: int
    span_end: int
    confidence: float
    reason: str


class DiagnosticAppliedOutcomeOut(BaseModel):
    """State manager application outcome per candidate."""

    field_key: StateFieldKey
    outcome: Literal["applied", "superseded", "ignored", "rejected"]
    reason_code: str
    reason: str
    state_item_id: uuid.UUID | None = None


class ExtractionStageTraceOut(BaseModel):
    """Serialized trace separating initial model, validated/repaired, and fallback stages."""

    repair_attempted: bool = False
    repair_succeeded: bool = False
    validated_repaired_outcome: str | None = None
    validated_repaired_count: int = 0
    deterministic_fallback_used: bool = False
    deterministic_corrections_applied: list[str] = Field(default_factory=list)
    final_method: str
    final_outcome: str


class DiagnosticExtractionResponse(BaseModel):
    """Full response returned by `/api/extraction/diagnostic/preview` and `/apply`."""

    mode: Literal["preview", "apply"]
    outcome: Literal["proposed", "no_op", "clarification_needed", "skipped"]
    method: Literal["model", "repaired_model", "fallback", "no_op"]
    skipped_reason: str | None = None
    state_capture_enabled: bool
    would_skip_if_applied: bool = False
    prompt_version: str
    schema_version: str
    clarification_question: str | None = None
    validation_warnings: list[str] = Field(default_factory=list)
    proposals: list[DiagnosticExtractionProposalOut] = Field(default_factory=list)
    batch_outcomes: list[DiagnosticAppliedOutcomeOut] = Field(default_factory=list)
    conversation_id: uuid.UUID | None = None
    source_message_id: uuid.UUID | None = None
    run: DiagnosticRunSummary | None = None
    effective_state: StateOverviewResponse | None = None
    stage_trace: ExtractionStageTraceOut | None = None
