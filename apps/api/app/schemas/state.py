"""Typed schemas, enums, normalization, and validation for AURA's 6-field user state."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.errors import ApiError

StateFieldKey = Literal[
    "answer_length",
    "language",
    "example_style",
    "knowledge_level",
    "current_goal",
    "urgency",
]

VALID_STATE_FIELD_KEYS: tuple[StateFieldKey, ...] = (
    "answer_length",
    "language",
    "example_style",
    "knowledge_level",
    "current_goal",
    "urgency",
)

StateScope = Literal["persistent", "task", "turn"]
StateOrigin = Literal["explicit", "inferred", "manual"]
StateActiveStatus = Literal[
    "active",
    "overridden",
    "superseded",
    "expired",
    "disabled",
    "deleted",
]


class AnswerLengthValue(str, Enum):
    CONCISE = "concise"
    BALANCED = "balanced"
    DETAILED = "detailed"
    STEP_BY_STEP = "step_by_step"


class ExampleStyleValue(str, Enum):
    CODE_FIRST = "code_first"
    REAL_WORLD = "real_world"
    MATHEMATICAL = "mathematical"
    MINIMAL = "minimal"
    STEPWISE = "stepwise"


class KnowledgeLevelValue(str, Enum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"


class UrgencyValue(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    IMMEDIATE = "immediate"


_LANGUAGE_ALIASES: dict[str, str] = {
    "english": "en",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "urdu": "ur",
    "ur": "ur",
    "spanish": "es",
    "es": "es",
    "french": "fr",
    "fr": "fr",
    "german": "de",
    "de": "de",
    "arabic": "ar",
    "ar": "ar",
    "chinese": "zh",
    "zh": "zh",
    "hindi": "hi",
    "hi": "hi",
    "bilingual_en_ur": "bilingual_en_ur",
    "bilingual": "bilingual_en_ur",
}

_LANGUAGE_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")


def normalize_and_validate_state_value(field_key: str, raw_value: Any) -> str:
    """Validate and normalize values strictly per field_key; reject unknown keys/invalid values."""
    if field_key not in VALID_STATE_FIELD_KEYS:
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_FIELD",
            message=f"Unsupported state field '{field_key}'.",
            details={"allowed_keys": list(VALID_STATE_FIELD_KEYS)},
        )

    if not isinstance(raw_value, str):
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_VALUE",
            message=f"Value for '{field_key}' must be a string.",
        )

    trimmed = " ".join(raw_value.strip().split())
    if not trimmed:
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_VALUE",
            message=f"Value for '{field_key}' cannot be empty.",
        )

    if field_key == "answer_length":
        folded = trimmed.lower().replace("-", "_").replace(" ", "_")
        try:
            return AnswerLengthValue(folded).value
        except ValueError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_VALUE",
                message=(
                    "Invalid answer_length. Expected one of: concise, balanced, detailed, step_by_step."
                ),
            ) from exc

    if field_key == "example_style":
        folded = trimmed.lower().replace("-", "_").replace(" ", "_")
        try:
            return ExampleStyleValue(folded).value
        except ValueError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_VALUE",
                message=(
                    "Invalid example_style. Expected one of: code_first, real_world, "
                    "mathematical, minimal, stepwise."
                ),
            ) from exc

    if field_key == "knowledge_level":
        folded = trimmed.lower()
        try:
            return KnowledgeLevelValue(folded).value
        except ValueError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_VALUE",
                message=(
                    "Invalid knowledge_level. Expected one of: beginner, intermediate, advanced, expert."
                ),
            ) from exc

    if field_key == "urgency":
        folded = trimmed.lower()
        try:
            return UrgencyValue(folded).value
        except ValueError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_VALUE",
                message="Invalid urgency. Expected one of: low, normal, high, immediate.",
            ) from exc

    if field_key == "language":
        folded = trimmed.lower().replace(" ", "_")
        mapped = _LANGUAGE_ALIASES.get(folded, folded)
        if not _LANGUAGE_PATTERN.fullmatch(mapped):
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_VALUE",
                message=(
                    "Language must be a valid 2-32 character language tag (e.g., en, ur, es, bilingual_en_ur)."
                ),
            )
        return mapped

    # current_goal: bounded text
    if any(ord(ch) < 32 for ch in raw_value):
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_VALUE",
            message="current_goal cannot contain control characters.",
        )
    if len(trimmed) < 2 or len(trimmed) > 280:
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_VALUE",
            message="current_goal must be between 2 and 280 characters.",
        )
    return trimmed


def derive_server_priority(*, scope: StateScope, origin: StateOrigin) -> int:
    """Deterministically assign server precedence priority from trusted (scope, origin) only."""
    if origin in ("explicit", "manual"):
        if scope == "turn":
            return 100
        if scope == "task":
            return 80
        return 60
    # Inferred values ALWAYS rank below all explicit/manual tiers regardless of confidence
    if scope == "turn":
        return 35
    if scope == "task":
        return 32
    return 30


class StateItemResponse(BaseModel):
    """Typed user state item with full Module 5 provenance and override metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    field_key: StateFieldKey
    value: str
    scope: StateScope
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    origin: StateOrigin
    source_message_id: uuid.UUID | None = None
    confidence: float | None = None
    priority: int
    active_status: StateActiveStatus
    expiry: datetime | None = None
    revision: int
    memory_generation: int
    key_generation: int
    source_sequence_num: int | None = None
    change_reason: str | None = None
    superseded_by_id: uuid.UUID | None = None
    overridden_by_value: str | None = None
    overridden_by_scope: StateScope | None = None
    created_at: datetime
    updated_at: datetime


class OverriddenPersistentSummary(BaseModel):
    """Preserved persistent preference temporarily shadowed by task or turn scope."""

    state_item_id: uuid.UUID
    value: str
    revision: int
    scope: Literal["persistent"] = "persistent"
    origin: StateOrigin


class EffectiveFieldValue(BaseModel):
    """Resolved winning preference value and full provenance for one state key."""

    field_key: StateFieldKey
    value: str
    winning_item_id: uuid.UUID
    revision: int
    scope: StateScope
    origin: StateOrigin
    confidence: float | None = None
    priority: int
    decision_reason: str
    overridden_persistent: OverriddenPersistentSummary | None = None


class TaskResponse(BaseModel):
    """Owned AURA task record inside a conversation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    goal: str
    status: Literal["active", "completed", "expired"]
    started_at: datetime
    ended_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class StateOverviewResponse(BaseModel):
    """Response contract for `GET /api/state`."""

    resolved: dict[StateFieldKey, EffectiveFieldValue]
    items: list[StateItemResponse]
    active_task: TaskResponse | None = None
    memory_generation: int
    state_capture_enabled: bool
    memory_retention_enabled: bool


class StateEventResponse(BaseModel):
    """Immutable audit log item returned by `GET /api/state/events`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    state_item_id: uuid.UUID | None = None
    field_key: str | None = None
    old_value: Any | None = None
    new_value: Any | None = None
    operation: str
    outcome: str
    reason_code: str | None = None
    reason: str
    source: str
    memory_generation: int
    run_id: uuid.UUID | None = None
    request_id: str | None = None
    created_at: datetime


class StateEventsPageResponse(BaseModel):
    """Paginated audit history response."""

    items: list[StateEventResponse]
    total: int
    limit: int
    offset: int


class ManualPreferenceCreateRequest(BaseModel):
    """Authenticated user request to create or update a manual preference."""

    model_config = ConfigDict(extra="forbid")

    field_key: StateFieldKey
    value: str = Field(..., min_length=1, max_length=280)
    scope: StateScope = "persistent"
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    change_reason: str = Field(
        default="Manual preference added via AURA Inspector.",
        min_length=2,
        max_length=280,
    )
    expiry: datetime | None = None

    @field_validator("change_reason")
    @classmethod
    def clean_reason(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("change_reason must be at least 2 characters.")
        return cleaned

    @model_validator(mode="after")
    def validate_scope_links(self) -> "ManualPreferenceCreateRequest":
        if self.scope == "task" and self.task_id is None:
            raise ValueError("task_id is required when scope is 'task'.")
        if self.scope == "turn" and self.turn_id is None:
            raise ValueError("turn_id is required when scope is 'turn'.")
        if self.scope == "persistent" and (self.task_id is not None or self.turn_id is not None):
            raise ValueError("task_id and turn_id must be omitted when scope is 'persistent'.")
        return self


class ManualPreferenceUpdateRequest(BaseModel):
    """Optimistic-revision-checked update for an existing state item."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(..., ge=1)
    value: str | None = Field(default=None, min_length=1, max_length=280)
    scope: StateScope | None = None
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    change_reason: str = Field(
        default="Manual preference edited via AURA Inspector.",
        min_length=2,
        max_length=280,
    )


class ForgetPreferenceResponse(BaseModel):
    """Confirmation returned after forgetting a single preference key with barrier protection."""

    forgotten: bool = True
    field_key: StateFieldKey
    deleted_items_count: int
    runs_scrubbed_count: int
    key_generation: int
    memory_generation: int


class ConversationCreateRequest(BaseModel):
    """Minimal owner-scoped conversation creation payload (Modules 5/8)."""

    model_config = ConfigDict(extra="forbid")

    system_type: Literal["aura", "s1", "s2", "s3", "s4"] = "aura"
    title: str | None = Field(default=None, max_length=255)


class TaskStartRequest(BaseModel):
    """Create an active task inside an owned AURA conversation."""

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(..., min_length=2, max_length=500)


class EndTaskResponse(BaseModel):
    """Result of completing an active task and expiring its task-scoped preferences."""

    task: TaskResponse
    expired_items_count: int
