"""Strict versioned contracts for Module 11 multi-turn research evaluation cases and fixtures."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.baselines.s4_profile import normalize_s4_profile
from app.core.errors import ApiError
from app.schemas.state import (
    StateFieldKey,
    StateOrigin,
    StateScope,
    normalize_and_validate_state_value,
)

EVAL_CASE_SCHEMA_VERSION = "eval-case-v1.0.0"
EVAL_MANIFEST_SCHEMA_VERSION = "eval-manifest-v1.0.0"

DatasetSplit = Literal["dev", "validation", "held_out_candidate"]

ALL_SPLITS: tuple[DatasetSplit, ...] = ("dev", "validation", "held_out_candidate")

PrimaryCategory = Literal[
    "stable_preferences",
    "explicit_preference_changes",
    "multi_step_evolution",
    "conflicts_overrides_expiry",
    "goal_task_changes",
    "tool_and_answerability",
    "noisy_distractors",
]

ALL_PRIMARY_CATEGORIES: tuple[PrimaryCategory, ...] = (
    "stable_preferences",
    "explicit_preference_changes",
    "multi_step_evolution",
    "conflicts_overrides_expiry",
    "goal_task_changes",
    "tool_and_answerability",
    "noisy_distractors",
)

ReviewStatus = Literal[
    "pending_review",
    "in_review",
    "approved",
    "needs_revision",
    "rejected",
]

ToolOption = Literal["direct", "calculator", "document_rag", "clarification"]
ExpectedStateOutcome = Literal["update", "no_op", "clarification_needed"]
AnswerabilityLabel = Literal["answerable", "unanswerable", "not_applicable"]
OriginType = Literal["synthetic", "curated_human"]


def _validate_state_pair(field_key: StateFieldKey, value: str) -> str:
    try:
        return normalize_and_validate_state_value(field_key, value)
    except ApiError as exc:
        raise ValueError(exc.message) from exc


class DocumentFixture(BaseModel):
    """Fictional, non-sensitive document fixture stored outside PostgreSQL runtime IDs."""

    model_config = ConfigDict(extra="forbid")

    fixture_id: str = Field(..., min_length=3, max_length=96, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    split: DatasetSplit
    filename: str = Field(..., min_length=3, max_length=180)
    mime_type: Literal["text/markdown", "text/plain"] = "text/markdown"
    title: str = Field(..., min_length=3, max_length=200)
    content: str = Field(..., min_length=20, max_length=100_000)
    contains_untrusted_instruction: bool = False
    distractor_for_unanswerable: bool = False
    notes: str = Field(default="", max_length=500)

    def content_sha256(self) -> str:
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()


class InitialStateEntry(BaseModel):
    """Initial AURA structured preference item seeded before Turn 1."""

    model_config = ConfigDict(extra="forbid")

    field_key: StateFieldKey
    value: str = Field(..., min_length=1, max_length=280)
    scope: StateScope = "persistent"
    origin: StateOrigin = "manual"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_value(self) -> InitialStateEntry:
        self.value = _validate_state_pair(self.field_key, self.value)
        return self


class S4InitialProfileSpec(BaseModel):
    """Fixed S4 profile initial values matching Module 9's canonical S4ProfileSnapshot."""

    model_config = ConfigDict(extra="forbid")

    answer_length: str = "balanced"
    knowledge_level: str = "intermediate"
    language: str = "en"
    example_style: str = "code_first"
    notes: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def _validate_core_fields(self) -> S4InitialProfileSpec:
        self.answer_length = _validate_state_pair("answer_length", self.answer_length)
        self.knowledge_level = _validate_state_pair("knowledge_level", self.knowledge_level)
        self.language = _validate_state_pair("language", self.language)
        self.example_style = _validate_state_pair("example_style", self.example_style)
        return self

    def normalized_dict(self) -> dict[str, Any]:
        return normalize_s4_profile(self.model_dump())


class SharedSetupMessage(BaseModel):
    """Optional pre-turn fixed history message when a setup specifically requires seeded prior dialogue."""

    model_config = ConfigDict(extra="forbid")

    setup_msg_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)
    memory_relevant: bool = False


class InitialConditionsSpec(BaseModel):
    """Explicit separation of AURA initial state, S4 fixed profile, and shared baseline preconditions."""

    model_config = ConfigDict(extra="forbid")

    aura_initial_state: list[InitialStateEntry] = Field(default_factory=list)
    s4_initial_profile: S4InitialProfileSpec | None = None
    require_s4_aura_parity: bool = False
    s1_to_s3_context_policy_note: str = Field(
        default=(
            "S1 receives current message only; S2 receives up to 20 prior conversation messages; "
            "S3 receives top-k vector-retrieved prior messages; none receive AURA state or S4 fixed profile."
        ),
        min_length=10,
        max_length=500,
    )
    shared_setup_messages: list[SharedSetupMessage] = Field(default_factory=list)
    available_fixture_ids: list[str] = Field(default_factory=list)
    default_selected_fixture_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_initial_conditions(self) -> InitialConditionsSpec:
        seen_keys: set[tuple[str, str]] = set()
        aura_persistent: dict[str, str] = {}
        for item in self.aura_initial_state:
            key_pair = (item.field_key, item.scope)
            if key_pair in seen_keys:
                raise ValueError(
                    f"Duplicate aura_initial_state entry for ({item.field_key}, {item.scope})."
                )
            seen_keys.add(key_pair)
            if item.scope == "persistent":
                aura_persistent[item.field_key] = item.value

        if self.require_s4_aura_parity:
            if self.s4_initial_profile is None:
                raise ValueError(
                    "require_s4_aura_parity=True requires s4_initial_profile to be specified."
                )
            for core_key in ("answer_length", "knowledge_level", "language", "example_style"):
                s4_val = getattr(self.s4_initial_profile, core_key)
                if core_key in aura_persistent and aura_persistent[core_key] != s4_val:
                    raise ValueError(
                        f"S4/AURA initial parity mismatch on '{core_key}': "
                        f"AURA={aura_persistent[core_key]!r} vs S4={s4_val!r}."
                    )

        avail_set = set(self.available_fixture_ids)
        if len(avail_set) != len(self.available_fixture_ids):
            raise ValueError("Duplicate entries in available_fixture_ids.")
        for sel_id in self.default_selected_fixture_ids:
            if sel_id not in avail_set:
                raise ValueError(
                    f"default_selected_fixture_ids '{sel_id}' must also appear in available_fixture_ids."
                )

        setup_ids = [m.setup_msg_id for m in self.shared_setup_messages]
        if len(set(setup_ids)) != len(setup_ids):
            raise ValueError("Duplicate setup_msg_id in shared_setup_messages.")
        return self


class TurnLifecycleAction(BaseModel):
    """Explicit setup or lifecycle mutation occurring immediately before a turn's user utterance."""

    model_config = ConfigDict(extra="forbid")

    action_type: Literal[
        "start_task",
        "end_task",
        "manual_preference_edit",
        "forget_preference",
        "clear_preferences",
    ]
    task_goal: str | None = Field(default=None, min_length=2, max_length=500)
    field_key: StateFieldKey | None = None
    value: str | None = Field(default=None, min_length=1, max_length=280)
    scope: StateScope | None = None

    @model_validator(mode="after")
    def _validate_action_args(self) -> TurnLifecycleAction:
        if self.action_type == "start_task" and not self.task_goal:
            raise ValueError("start_task lifecycle action requires task_goal.")
        if self.action_type == "manual_preference_edit":
            if self.field_key is None or self.value is None or self.scope is None:
                raise ValueError(
                    "manual_preference_edit requires field_key, value, and scope."
                )
            self.value = _validate_state_pair(self.field_key, self.value)
        if self.action_type == "forget_preference" and self.field_key is None:
            raise ValueError("forget_preference requires field_key.")
        return self


class ExpectedStateTarget(BaseModel):
    """Expected active structured preference value and scope on AURA for a turn."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(..., min_length=1, max_length=280)
    scope: StateScope
    origin: StateOrigin | None = None


class DocumentEvidenceExpectation(BaseModel):
    """Grounded evidence reference pointing to a fictional fixture and verbatim passage."""

    model_config = ConfigDict(extra="forbid")

    fixture_id: str = Field(..., min_length=3, max_length=96)
    verbatim_passage: str = Field(..., min_length=8, max_length=2000)
    section_or_line_ref: str = Field(..., min_length=1, max_length=128)
    page_number: int | None = Field(default=None, ge=1)


class ExplicitResponseConstraint(BaseModel):
    """Machine-checkable constraint ONLY when explicitly specified by the case (not generic style)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "contains_any",
        "not_contains_any",
        "max_words",
        "min_words",
        "must_abstain",
        "rubric_requirement",
    ]
    values: list[str] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=2000)
    description: str = Field(..., min_length=3, max_length=300)

    @model_validator(mode="after")
    def _check_constraint(self) -> ExplicitResponseConstraint:
        if self.kind in ("contains_any", "not_contains_any") and not self.values:
            raise ValueError(f"Constraint kind '{self.kind}' requires non-empty values.")
        if self.kind in ("max_words", "min_words") and self.limit is None:
            raise ValueError(f"Constraint kind '{self.kind}' requires integer limit.")
        return self


class TurnMetricEligibility(BaseModel):
    """Explicit metric applicability flags per turn so denominators remain exact and transparent."""

    model_config = ConfigDict(extra="forbid")

    state_accuracy: bool = True
    preference_evolution: bool = False
    conflict_resolution: bool = False
    tool_selection: bool = True
    calculator_exact: bool = False
    retrieval_quality: bool = False
    citation_validity: bool = False
    answer_rubric: bool = True


class EvaluationTurn(BaseModel):
    """Single evaluated user turn inside a multi-turn benchmark case."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(..., min_length=2, max_length=32, pattern=r"^t[0-9]+$")
    turn_number: int = Field(..., ge=1, le=6)
    user_message: str = Field(..., min_length=1, max_length=4000)
    setup_actions: list[TurnLifecycleAction] = Field(default_factory=list)
    selected_document_refs: list[str] = Field(default_factory=list)

    # Evaluator-only ground truth (NEVER model-visible)
    expected_effective_state: dict[StateFieldKey, ExpectedStateTarget] = Field(
        default_factory=dict
    )
    expected_overridden_persistent: dict[StateFieldKey, ExpectedStateTarget] = Field(
        default_factory=dict
    )
    expected_state_outcome: ExpectedStateOutcome = "no_op"
    allowed_tools: list[ToolOption] = Field(..., min_length=1)
    expected_calculator_expression: str | None = Field(default=None, max_length=256)
    expected_calculator_value: float | None = None
    answerability: AnswerabilityLabel = "not_applicable"
    missing_fact: str | None = Field(default=None, max_length=300)
    expected_answer_facts: list[str] = Field(default_factory=list)
    conversational_recall_facts: list[str] = Field(default_factory=list)
    required_properties: list[ExplicitResponseConstraint] = Field(default_factory=list)
    forbidden_properties: list[ExplicitResponseConstraint] = Field(default_factory=list)
    relevant_memory_turn_ids: list[str] = Field(default_factory=list)
    expected_document_evidence: list[DocumentEvidenceExpectation] = Field(default_factory=list)
    metric_eligibility: TurnMetricEligibility = Field(default_factory=TurnMetricEligibility)
    annotation_notes: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def _validate_turn_semantics(self) -> EvaluationTurn:
        for fk, target in self.expected_effective_state.items():
            target.value = _validate_state_pair(fk, target.value)
        for fk, target in self.expected_overridden_persistent.items():
            if target.scope != "persistent":
                raise ValueError(
                    f"expected_overridden_persistent['{fk}'] must use scope='persistent'."
                )
            target.value = _validate_state_pair(fk, target.value)

        if self.answerability == "unanswerable" and not (self.missing_fact and self.missing_fact.strip()):
            raise ValueError("Unanswerable turn must declare non-empty missing_fact.")
        if self.answerability == "answerable" and self.missing_fact is not None:
            raise ValueError("Answerable turn must not set missing_fact.")
        if self.metric_eligibility.calculator_exact and self.expected_calculator_value is None:
            raise ValueError("Turn eligible for calculator_exact requires expected_calculator_value.")
        if len(set(self.relevant_memory_turn_ids)) != len(self.relevant_memory_turn_ids):
            raise ValueError("Duplicate IDs in relevant_memory_turn_ids.")
        return self


class CaseProvenance(BaseModel):
    """Honest provenance metadata distinguishing synthetic drafts from human-reviewed cases."""

    model_config = ConfigDict(extra="forbid")

    origin: OriginType = "synthetic"
    generator_version: str = Field(..., min_length=3, max_length=64)
    created_at: datetime


class ReviewerRecord(BaseModel):
    """Independent human annotator decision record (never populated synthetically)."""

    model_config = ConfigDict(extra="forbid")

    reviewer_id: str = Field(..., min_length=2, max_length=128)
    reviewed_at: datetime
    decision: Literal["approved", "needs_revision", "rejected"]
    scope_correct: bool
    ground_truth_correct: bool
    tools_correct: bool
    evidence_correct: bool
    category_split_ok: bool
    duplicate_clearance: bool
    notes: str = Field(default="", max_length=1000)


class AdjudicationRecord(BaseModel):
    """Final adjudication resolving disagreements between Reviewer 1 and Reviewer 2."""

    model_config = ConfigDict(extra="forbid")

    adjudicator_id: str = Field(..., min_length=2, max_length=128)
    adjudicated_at: datetime
    final_decision: Literal["approved", "rejected"]
    resolved_fields: list[str] = Field(default_factory=list)
    resolution_notes: str = Field(..., min_length=5, max_length=1000)


class CaseReviewState(BaseModel):
    """Review lifecycle metadata; defaults honestly to unreviewed synthetic status."""

    model_config = ConfigDict(extra="forbid")

    human_reviewed: bool = False
    review_status: ReviewStatus = "pending_review"
    review_records: list[ReviewerRecord] = Field(default_factory=list)
    adjudication: AdjudicationRecord | None = None

    @model_validator(mode="after")
    def _validate_honesty(self) -> CaseReviewState:
        if self.human_reviewed and len(self.review_records) < 2:
            raise ValueError("human_reviewed=True requires two independent review_records.")
        return self


class EvaluationCase(BaseModel):
    """Complete multi-turn benchmark evaluation case contract (`eval-case-v1.0.0`)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["eval-case-v1.0.0"] = EVAL_CASE_SCHEMA_VERSION
    case_id: str = Field(..., min_length=4, max_length=96, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    scenario_family_id: str = Field(..., min_length=4, max_length=96, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    split: DatasetSplit
    primary_category: PrimaryCategory
    secondary_tags: list[str] = Field(default_factory=list)
    description: str = Field(..., min_length=10, max_length=500)
    initial_conditions: InitialConditionsSpec
    turns: list[EvaluationTurn] = Field(..., min_length=3, max_length=6)
    provenance: CaseProvenance
    review: CaseReviewState = Field(default_factory=CaseReviewState)

    @field_validator("secondary_tags")
    @classmethod
    def _clean_tags(cls, tags: list[str]) -> list[str]:
        cleaned = [t.strip().lower() for t in tags if t.strip()]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("Duplicate secondary_tags are not allowed.")
        return cleaned

    @model_validator(mode="after")
    def _validate_case_integrity(self) -> EvaluationCase:
        turn_ids_seen: set[str] = set()
        setup_msg_ids = {m.setup_msg_id for m in self.initial_conditions.shared_setup_messages}
        available_fixtures = set(self.initial_conditions.available_fixture_ids)

        for idx, turn in enumerate(self.turns, start=1):
            if turn.turn_number != idx:
                raise ValueError(
                    f"Case '{self.case_id}' turn {idx} has non-sequential turn_number={turn.turn_number}."
                )
            if turn.turn_id in turn_ids_seen:
                raise ValueError(
                    f"Case '{self.case_id}' contains duplicate turn_id '{turn.turn_id}'."
                )

            # Enforce strictly prior memory references (never current or future turns!)
            for ref_id in turn.relevant_memory_turn_ids:
                if ref_id not in turn_ids_seen and ref_id not in setup_msg_ids:
                    raise ValueError(
                        f"Case '{self.case_id}' turn '{turn.turn_id}' references non-prior "
                        f"memory turn '{ref_id}' (future-turn or missing reference rejected)."
                    )

            for doc_ref in turn.selected_document_refs:
                if doc_ref not in available_fixtures:
                    raise ValueError(
                        f"Case '{self.case_id}' turn '{turn.turn_id}' selects unavailable "
                        f"fixture '{doc_ref}'."
                    )

            for ev in turn.expected_document_evidence:
                if ev.fixture_id not in available_fixtures:
                    raise ValueError(
                        f"Case '{self.case_id}' turn '{turn.turn_id}' cites evidence fixture "
                        f"'{ev.fixture_id}' not declared in available_fixture_ids."
                    )

            turn_ids_seen.add(turn.turn_id)

        if self.provenance.origin == "synthetic" and self.review.human_reviewed:
            # Synthetically generated benchmarks may be human_reviewed only after dual reviews exist
            if len(self.review.review_records) < 2:
                raise ValueError("Invalid human_reviewed flag without dual reviewer records.")

        return self

    def content_sha256(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def extract_model_visible_case_payload(case: EvaluationCase) -> dict[str, Any]:
    """Strip ALL evaluator-only labels, rubrics, and review metadata before model execution."""
    return {
        "case_id": case.case_id,
        "initial_conditions": {
            "aura_initial_state": [
                item.model_dump(mode="json") for item in case.initial_conditions.aura_initial_state
            ],
            "s4_initial_profile": (
                case.initial_conditions.s4_initial_profile.normalized_dict()
                if case.initial_conditions.s4_initial_profile is not None
                else None
            ),
            "shared_setup_messages": [
                {"setup_msg_id": m.setup_msg_id, "role": m.role, "content": m.content}
                for m in case.initial_conditions.shared_setup_messages
            ],
            "available_fixture_ids": list(case.initial_conditions.available_fixture_ids),
            "default_selected_fixture_ids": list(
                case.initial_conditions.default_selected_fixture_ids
            ),
        },
        "turns": [
            {
                "turn_id": t.turn_id,
                "turn_number": t.turn_number,
                "user_message": t.user_message,
                "setup_actions": [a.model_dump(mode="json") for a in t.setup_actions],
                "selected_document_refs": list(t.selected_document_refs),
            }
            for t in case.turns
        ],
    }
