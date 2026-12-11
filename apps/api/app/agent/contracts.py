"""Typed contracts, versions, and LangGraph state schema for the Module 8 AURA pipeline."""

from __future__ import annotations

import uuid
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

AURA_GRAPH_VERSION = "aura-graph-v1.0.0"
AURA_PLAN_PROMPT_VERSION = "plan-v1.0.0"
AURA_PLAN_SCHEMA_VERSION = "plan-schema-v1.0.0"
AURA_RESPOND_PROMPT_VERSION = "respond-v1.0.2"

PlanActionType = Literal["direct", "calculator", "document_rag", "clarification"]
ToolChoiceType = Literal["calculator", "document_rag"]
TerminalRunStatus = Literal["running", "completed", "failed", "cancelled"]
GraphStageName = Literal[
    "extract",
    "update_state",
    "retrieve",
    "plan",
    "act",
    "respond",
    "finalize",
]


class AuraPlanSchema(BaseModel):
    """Constrained JSON output schema emitted by the LLM planner node."""

    model_config = ConfigDict(extra="forbid")

    action: PlanActionType
    tool_name: ToolChoiceType | None = None
    calculator_expression: str | None = Field(default=None, max_length=256)
    document_query: str | None = Field(default=None, max_length=500)
    clarification_question: str | None = Field(default=None, max_length=400)
    target_answer_length: Literal["concise", "balanced", "detailed", "step_by_step"] = "balanced"
    target_language: str = Field(default="en", min_length=2, max_length=32)
    target_example_style: str | None = Field(default=None, max_length=32)
    target_knowledge_level: str | None = Field(default=None, max_length=32)
    current_goal: str | None = Field(default=None, max_length=280)
    decision_summary: str = Field(..., min_length=4, max_length=320)


class AppliedPreferenceRef(BaseModel):
    """Serializable reference to an active structured preference applied during planning."""

    model_config = ConfigDict(extra="forbid")

    field_key: str
    value: str
    scope: str
    origin: str
    revision: int


class AuraValidatedPlan(BaseModel):
    """Validated, allowlisted Response Plan persisted onto `Run.plan_record`."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["aura_response_plan"] = "aura_response_plan"
    graph_version: str = AURA_GRAPH_VERSION
    plan_prompt_version: str = AURA_PLAN_PROMPT_VERSION
    plan_schema_version: str = AURA_PLAN_SCHEMA_VERSION
    respond_prompt_version: str = AURA_RESPOND_PROMPT_VERSION
    action: PlanActionType
    tool_name: ToolChoiceType | None = None
    validated_arguments: dict[str, Any] = Field(default_factory=dict)
    selected_document_ids: list[str] = Field(default_factory=list)
    applied_preferences: list[AppliedPreferenceRef] = Field(default_factory=list)
    response_style: dict[str, str | None] = Field(default_factory=dict)
    current_goal: str | None = None
    decision_summary: str
    planning_method: Literal["model", "repaired_model", "deterministic_fallback"] = "model"
    fallback_used: bool = False
    fallback_reason: str | None = None
    clarification_append_note: str | None = None


class RecentHistoryEntry(BaseModel):
    """Bounded prior conversational turn kept separately from semantic memory retrieval."""

    model_config = ConfigDict(extra="forbid")

    message_id: str
    role: str
    sequence_num: int
    content: str
    is_truncated: bool = False


class AuraGraphState(TypedDict, total=False):
    """Typed LangGraph state flowing through the 7-stage AURA workflow."""

    # Immutable run identity
    user_id: str
    conversation_id: str
    task_id: str | None
    user_message_id: str
    user_message_content: str
    user_sequence_num: int
    run_id: str
    attempt_number: int
    selected_document_ids: list[str]
    selected_document_titles: dict[str, str]
    memory_generation_at_start: int

    # Workflow control & terminal status
    terminal_status: TerminalRunStatus
    next_branch: str
    error_code: str | None
    error_message: str | None
    done_reason: str | None
    is_truncated: bool

    # Stage artifacts
    extraction_reused: bool
    extraction_result: dict[str, Any]
    state_updates: list[dict[str, Any]]
    effective_state_snapshot: dict[str, Any]
    recent_history: list[dict[str, Any]]
    retrieved_memory: list[dict[str, Any]]
    retrieval_meta: dict[str, Any]
    plan: dict[str, Any]
    tool_records: list[dict[str, Any]]
    rag_result: dict[str, Any] | None
    context_budget: dict[str, Any] | None
    assistant_text: str
    cited_source_ids: list[str]
    invalid_citations_detected: list[str]
    citation_repair_attempted: bool
    citation_repair_succeeded: bool
    rag_outcome: str | None
    failure_reason_code: str | None
    assistant_message_id: str | None
    stage_durations_ms: dict[str, int]
    finalized: bool


def uuid_str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None
