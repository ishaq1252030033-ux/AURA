"""Versioned Pydantic schemas and domain contracts for Module 6 preference extraction."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.ollama_adapter import OllamaCallTelemetry
from app.schemas.state import StateFieldKey, StateScope

EXTRACTION_PROMPT_VERSION = "extract-v2.0.1"
EXTRACTION_SCHEMA_VERSION = "extract-schema-v1.2.0"

ExtractionClassification = Literal["explicit", "inferred"]
ExtractionMethod = Literal["model", "repaired_model", "fallback", "no_op"]
ExtractionOutcome = Literal["proposed", "no_op", "clarification_needed", "skipped"]


class MinimalCorrectionContext(BaseModel):
    """Strict minimal prior context supplied solely for resolving feedback corrections."""

    model_config = ConfigDict(extra="forbid")

    has_prior_assistant_turn: bool = False
    previous_assistant_summary: str | None = Field(default=None, max_length=300)
    previous_turn_applied_preferences: dict[str, str] = Field(default_factory=dict)
    active_effective_state: dict[str, str] = Field(default_factory=dict)


class ExtractionInput(BaseModel):
    """Typed boundary contract passed to the AURA extractor."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    message_id: uuid.UUID
    message_text: str = Field(..., min_length=1, max_length=4000)
    conversation_id: uuid.UUID
    task_id: uuid.UUID | None = None
    active_task_goal: str | None = None
    turn_id: uuid.UUID | None = None
    source_sequence_num: int = Field(..., ge=1)
    source_created_at: datetime
    memory_generation: int = Field(..., ge=1)
    key_barriers: dict[StateFieldKey, int] = Field(default_factory=dict)
    prior_context: MinimalCorrectionContext | None = None


class RawExtractedProposal(BaseModel):
    """Single preference or goal proposal emitted by the structured LLM extractor."""

    model_config = ConfigDict(extra="forbid")

    field_key: StateFieldKey = Field(
        ...,
        description=(
            "One of: answer_length, language, example_style, knowledge_level, "
            "current_goal, urgency."
        ),
    )
    value: str = Field(
        ...,
        min_length=1,
        max_length=280,
        description=(
            "Normalized value matching the target domain: "
            "answer_length=[concise|balanced|detailed|step_by_step], "
            "example_style=[code_first|real_world|mathematical|minimal|stepwise], "
            "knowledge_level=[beginner|intermediate|advanced|expert], "
            "urgency=[low|normal|high|immediate], "
            "language=[en|ur|es|fr|de|ar|zh|hi|bilingual_en_ur|<tag>], "
            "current_goal=[short goal string]."
        ),
    )
    scope: StateScope = Field(
        ...,
        description="Scope lifetime: 'persistent', 'task', or 'turn'.",
    )
    classification: ExtractionClassification = Field(
        ...,
        description="'explicit' for clear directives or feedback; 'inferred' for indirect cues.",
    )
    source_span: str = Field(
        ...,
        min_length=1,
        max_length=400,
        description="Exact verbatim substring from the user message supporting this proposal.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Extractor confidence between 0.0 and 1.0.",
    )
    reason: str = Field(
        ...,
        min_length=2,
        max_length=280,
        description="Concise explanation grounded in the source span.",
    )

    @field_validator("value", "source_span", "reason", mode="before")
    @classmethod
    def _strip_text(cls, val: Any) -> Any:
        if isinstance(val, str):
            return val.strip()
        return val


class ModelExtractionOutput(BaseModel):
    """Pydantic JSON Schema passed directly to Ollama `/api/chat` `format`.

    `proposals` appears first so small instruction models extract grounded clauses before
    deciding clarification flags.
    """

    model_config = ConfigDict(extra="forbid")

    proposals: list[RawExtractedProposal] = Field(
        default_factory=list,
        description=(
            "Ordered list of grounded state updates requested by the speaker (empty [] if no "
            "updates apply or clarification is required)."
        ),
    )
    needs_clarification: bool = Field(
        default=False,
        description=(
            "True ONLY when proposals is empty due to unresolved contradictions or bare "
            "corrections lacking prior turn context."
        ),
    )
    clarification_question: str | None = Field(
        default=None,
        max_length=280,
        description="Short clarifying question only when needs_clarification is true.",
    )


class ValidatedExtractionProposal(BaseModel):
    """Deterministic validator-approved proposal ready for StateManager."""

    field_key: StateFieldKey
    value: str
    scope: StateScope
    classification: ExtractionClassification
    source_span: str
    span_start: int = Field(..., ge=0)
    span_end: int = Field(..., ge=1)
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str


class ExtractionStageTrace(BaseModel):
    """Explicit stage-by-stage trace separating raw LLM, repaired/validated, and deterministic fallback."""

    initial_raw_output: str | None = None
    initial_proposals_count: int = 0
    initial_validation_outcome: ExtractionOutcome | None = None
    initial_validation_warnings: list[str] = Field(default_factory=list)
    repaired_raw_output: str | None = None
    repair_attempted: bool = False
    repair_succeeded: bool = False
    validated_repaired_outcome: ExtractionOutcome | None = None
    validated_repaired_proposals: list[ValidatedExtractionProposal] = Field(default_factory=list)
    deterministic_fallback_used: bool = False
    deterministic_corrections_applied: list[str] = Field(default_factory=list)
    final_method: ExtractionMethod = "no_op"
    final_outcome: ExtractionOutcome = "no_op"


class ExtractionResult(BaseModel):
    """Complete typed output returned by AURA's Module 6 extractor."""

    outcome: ExtractionOutcome
    method: ExtractionMethod
    proposals: list[ValidatedExtractionProposal] = Field(default_factory=list)
    clarification_reason: str | None = None
    clarification_question: str | None = None
    validation_warnings: list[str] = Field(default_factory=list)
    prompt_version: str = EXTRACTION_PROMPT_VERSION
    schema_version: str = EXTRACTION_SCHEMA_VERSION
    frozen_model: str | None = None
    frozen_generation_config: dict[str, Any] = Field(default_factory=dict)
    attempts: list[OllamaCallTelemetry] = Field(default_factory=list)
    raw_model_output: str | None = None
    stage_trace: ExtractionStageTrace | None = None
