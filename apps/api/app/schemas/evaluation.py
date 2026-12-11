"""Typed Pydantic contracts for Module 12 dataset listing, experiment creation, control, and export."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.evaluation.answer_review import (
    ANSWER_REVIEW_RUBRIC_VERSION,
    CompletenessLabel,
    StyleAdherenceLabel,
)
from app.evaluation.dataset_contract import DatasetSplit
from app.evaluation.manifest import (
    CANDIDATE_DATASET_VERSION,
    SCORER_VERSION,
    SMOKE_MAX_CASES,
    ExperimentMode,
)
from app.evaluation.metrics import RubricVerdict, SystemName


class DatasetCatalogEntry(BaseModel):
    """Registered benchmark dataset or sealed release entry exposed without held-out content."""

    model_config = ConfigDict(extra="forbid")

    dataset_version: str
    release_version: str | None = None
    status: str
    human_reviewed: bool
    review_status: str
    allowed_modes: list[ExperimentMode]
    counts_by_split: dict[str, int] = Field(default_factory=dict)
    turns_by_split: dict[str, int] = Field(default_factory=dict)
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    created_at: str | None = None
    notes: str = ""


class AblationVariantCatalogItem(BaseModel):
    """Explicit documented specification of an AURA ablation variant."""

    model_config = ConfigDict(extra="forbid")

    system_type: SystemName
    spec_version: str
    ablation_axis: str
    display_name: str
    description: str
    kept_components: list[str] = Field(default_factory=list)
    removed_component: str
    state_applicable: bool = True


class DatasetCatalogResponse(BaseModel):
    datasets: list[DatasetCatalogEntry]
    supported_models: list[str] = Field(default_factory=list)
    default_model: str = "qwen2.5:1.5b"
    experiment_model: str = "qwen2.5:3b"
    default_generation_config: dict[str, Any] = Field(default_factory=dict)
    prompt_bundle_version: str = "prompt-bundle-v1.0.0"
    scorer_version: str = SCORER_VERSION
    smoke_max_cases: int = SMOKE_MAX_CASES
    ablation_variants: list[AblationVariantCatalogItem] = Field(default_factory=list)


class DatasetCaseSummary(BaseModel):
    """Non-sensitive case metadata for Create Experiment selection (never exposes labels)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    scenario_family_id: str
    split: DatasetSplit
    primary_category: str
    description: str
    turn_count: int
    has_documents: bool = False


class DatasetCasesResponse(BaseModel):
    dataset_version: str
    split: DatasetSplit
    cases: list[DatasetCaseSummary]


class ExperimentCreateRequest(BaseModel):
    """Request to create (and optionally enqueue) a reproducible AURA/baseline experiment."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=255)
    mode: ExperimentMode = "development_smoke"
    split: DatasetSplit = "dev"
    systems: list[SystemName] = Field(default_factory=lambda: ["aura", "s1", "s2", "s3", "s4"])
    repetitions: int = Field(default=1, ge=1, le=10)
    execution_seed: int = Field(default=42, ge=0, le=2_147_483_647)
    dataset_version: str = CANDIDATE_DATASET_VERSION
    dataset_release_version: str | None = None
    case_ids: list[str] | None = None
    max_cases: int | None = Field(default=None, ge=1, le=120)
    model_name: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    num_ctx: int | None = Field(default=None, ge=512, le=32768)
    num_predict: int | None = Field(default=None, ge=16, le=8192)
    seed: int | None = Field(default=None, ge=0)
    warmup_enabled: bool = True
    start_immediately: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ExperimentSummaryItem(BaseModel):
    """Summary metadata for an owned Experiment row."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    mode: ExperimentMode
    split: DatasetSplit
    dataset_version: str
    dataset_release_version: str | None = None
    dataset_hash: str
    config_hash: str
    prompt_bundle_version: str
    model_name: str
    model_digest: str | None = None
    execution_seed: int
    repetitions: int
    systems: list[SystemName]
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cancellation_requested_at: datetime | None = None
    coverage: dict[str, int] = Field(default_factory=dict)
    idempotent_replay: bool = False


class ExperimentListResponse(BaseModel):
    experiments: list[ExperimentSummaryItem]
    total: int


class ExperimentDetailResponse(ExperimentSummaryItem):
    """Full owner-scoped Experiment view including frozen manifest and aggregate metrics."""

    generation_config: dict[str, Any] = Field(default_factory=dict)
    manifest: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    active_execution: dict[str, Any] | None = None
    worker_warning: str | None = None


class CaseRunItem(BaseModel):
    """Single persisted per-turn CaseRun record with isolated run reference and turn score."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    experiment_id: uuid.UUID
    execution_order: int | None = None
    system_type: SystemName
    case_id: str
    primary_category: str | None = None
    repetition: int
    turn_number: int
    status: Literal["pending", "running", "completed", "failed", "blocked", "cancelled"]
    is_warmup: bool = False
    eval_principal_user_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    attempt_count: int = 0
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    results: dict[str, Any] | None = None


class ExperimentResultsPageResponse(BaseModel):
    experiment_id: uuid.UUID
    total: int
    offset: int
    limit: int
    items: list[CaseRunItem]


class CaseRunModelCallItem(BaseModel):
    """Sanitized per-stage ModelCall telemetry for case/turn inspection."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    purpose: str
    attempt_number: int
    model_name: str
    status: str
    duration_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool = True
    done_reason: str | None = None
    error_message: str | None = None


class CaseRunInspectionResponse(BaseModel):
    """Rich owner-scoped inspection payload for a single CaseRun turn."""

    model_config = ConfigDict(extra="forbid")

    case_run: CaseRunItem
    dataset_version: str
    split: DatasetSplit
    user_message_text: str | None = None
    assistant_message_text: str | None = None
    is_truncated: bool = False
    truncation_reason: str | None = None
    evaluation_annotations: dict[str, Any] | None = None
    model_calls: list[CaseRunModelCallItem] = Field(default_factory=list)


class EvaluationSourceResponse(BaseModel):
    """Safe passage and provenance for an evaluation-principal source chunk."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    document_id: uuid.UUID
    document_title: str
    mime_type: str
    chunk_id: uuid.UUID
    chunk_index: int
    chunk_text: str
    page_number: int | None = None
    printed_page_label: str | None = None
    section_title: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    token_count: int | None = None
    page_numbering_note: str


class AnswerReviewJudgmentSchema(BaseModel):
    """Typed single answer-review judgment or adjudication payload."""

    model_config = ConfigDict(extra="forbid")

    opaque_response_id: str = Field(..., min_length=6, max_length=64)
    response_content_sha256: str = Field(..., min_length=64, max_length=64)
    manifest_config_hash: str | None = Field(default=None, min_length=64, max_length=64)
    rubric_version: str = ANSWER_REVIEW_RUBRIC_VERSION
    role: Literal["reviewer", "adjudicator"] = "reviewer"
    reviewer_id: str = Field(..., min_length=2, max_length=120)
    reviewed_at: datetime
    revision: int = Field(default=1, ge=1, le=50)
    verdict: RubricVerdict
    preference_adhered: bool | None = None
    factually_grounded: bool | None = None
    correct_abstention: bool | None = None
    completeness: CompletenessLabel | None = None
    style_adherence: StyleAdherenceLabel | None = None
    notes: str = Field(default="", max_length=2000)
    is_synthetic_test: bool = False


class AnswerReviewImportRequest(BaseModel):
    """Validated batch import request for human reviewer or adjudicator judgments."""

    model_config = ConfigDict(extra="forbid")

    judgments: list[AnswerReviewJudgmentSchema] = Field(..., min_length=1, max_length=10_000)
    allow_synthetic_test: bool = False


class AnswerReviewImportResponse(BaseModel):
    experiment_id: uuid.UUID
    imported_count: int
    skipped_duplicates: int
    rubric_review_status: str
    adjudicated_count: int
    pending_count: int
    disagreement_count: int
    disagreements_pending_adjudication_count: int
    contains_synthetic_test_labels: bool = False


class AnswerReviewSummaryResponse(BaseModel):
    experiment_id: uuid.UUID
    rubric_version: str
    rubric_review_status: str
    eligible_responses: int
    dual_reviewed_count: int
    pending_count: int
    agreement_count: int
    disagreement_count: int
    disagreements_pending_adjudication_count: int
    adjudicated_count: int
    contains_synthetic_test_labels: bool = False
    disagreements: list[dict[str, Any]] = Field(default_factory=list)
    per_system: dict[str, Any] = Field(default_factory=dict)
    judgments_history: list[dict[str, Any]] = Field(default_factory=list)
