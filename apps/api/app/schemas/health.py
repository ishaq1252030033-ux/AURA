"""Typed schemas for API liveness and readiness checks."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthChecks(BaseModel):
    """Component check status breakdown for liveness."""

    api: Literal["running"] = "running"
    database: Literal["not_checked"] = "not_checked"
    ollama: Literal["not_checked"] = "not_checked"


class HealthRuntimeConfig(BaseModel):
    """Non-secret runtime model configuration surfaced by health check."""

    default_model: str
    experiment_model: str
    active_model: str
    ollama_base_url: str


class HealthResponse(BaseModel):
    """Typed response for GET /api/health (liveness only)."""

    status: Literal["ok"] = "ok"
    liveness_only: Literal[True] = Field(
        default=True,
        description="Confirms this endpoint verifies API process liveness only, not DB or model readiness.",
    )
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: HealthChecks
    config: HealthRuntimeConfig


class ApiReadinessCheck(BaseModel):
    """API process readiness status."""

    status: Literal["ok"] = "ok"
    required: bool = True


class DatabaseReadinessCheck(BaseModel):
    """Structured database readiness without exposing credentials or raw exceptions."""

    status: Literal["ok", "degraded", "unavailable"]
    required: bool = True
    connectivity: Literal["ok", "unavailable"]
    pgvector: Literal["ok", "missing", "not_checked"]
    migrations: Literal["up_to_date", "pending", "uninitialized", "not_checked"]
    current_revision: str | None = None
    head_revision: str | None = None
    detail: str


class OptionalComponentReadinessCheck(BaseModel):
    """Readiness status for optional or later-module components."""

    status: Literal["not_checked", "not_configured", "ok", "degraded", "unavailable"]
    required: bool = False


class OllamaReadinessCheck(OptionalComponentReadinessCheck):
    """Truthful Ollama runtime & active model availability probe (never triggers generation)."""

    reachable: bool = False
    active_model: str
    model_installed: bool = False
    detail: str


class EmbeddingReadinessCheck(OptionalComponentReadinessCheck):
    """Embedding runtime status & pinned vector model metadata."""

    model_name: str
    revision: str | None = None
    dimension: int
    device: str = "cpu"
    chunking_version: str = "chunk-v1.0.0"
    detail: str = "Sentence Transformers CPU embedding runtime configured."


class WorkerReadinessCheck(OptionalComponentReadinessCheck):
    """Background worker liveness and queue backlog status."""

    active_workers: int = 0
    queued_jobs: int = 0
    stale_queued_jobs: int = 0
    oldest_queued_seconds: float | None = None
    detail: str = "Background worker heartbeat not checked."


class ReadinessChecks(BaseModel):
    """Component breakdown returned by GET /api/health/ready."""

    api: ApiReadinessCheck
    database: DatabaseReadinessCheck
    ollama: OllamaReadinessCheck
    embeddings: EmbeddingReadinessCheck
    worker: WorkerReadinessCheck = Field(default_factory=WorkerReadinessCheck)


class ReadinessResponse(BaseModel):
    """Typed response for GET /api/health/ready."""

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    chat_ready: bool = False
    chat_availability_detail: str
    checks: ReadinessChecks
