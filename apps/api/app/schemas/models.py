"""Typed schemas for Ollama model status, metadata, readiness, and bounded connection diagnostics."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class InstalledModelMetadataResponse(BaseModel):
    """Inspected metadata and capabilities for an installed Ollama model."""

    name: str
    digest: str | None = None
    size_bytes: int | None = None
    family: str | None = None
    families: list[str] = Field(default_factory=list)
    parameter_size: str | None = None
    quantization_level: str | None = None
    format: str | None = None
    context_length: int | None = None
    capabilities: list[str] = Field(default_factory=list)
    modified_at: str | None = None


class DiagnosticAttemptSummary(BaseModel):
    """Serialized per-invocation measurement stored on `model_calls`."""

    id: uuid.UUID
    purpose: str
    attempt_number: int
    is_retry: bool
    model_name: str
    model_digest: str | None = None
    schema_or_prompt_version: str | None = None
    status: Literal["completed", "failed", "timed_out", "cancelled"]
    done_reason: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    queue_wait_ms: int | None = None
    latency_ms: int | None = None
    ttft_ms: int | None = None
    ollama_total_duration_ms: float | None = None
    ollama_load_duration_ms: float | None = None
    ollama_prompt_eval_duration_ms: float | None = None
    ollama_eval_duration_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool
    token_source: Literal["measured", "unknown"]
    partial_output_chars: int = 0
    error_code: str | None = None
    error_message: str | None = None


class DiagnosticRunSummary(BaseModel):
    """Owner-scoped recorded diagnostic run summary (`system_type='diagnostic'`)."""

    run_id: uuid.UUID
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    model_name: str
    model_digest: str | None = None
    generation_config: dict[str, Any]
    queue_wait_ms: int | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    reply_preview: str | None = None
    attempts: list[DiagnosticAttemptSummary] = Field(default_factory=list)


class ModelStatusResponse(BaseModel):
    """Response contract for `GET /api/models/status` (authenticated, never triggers generation)."""

    service_reachable: bool
    ollama_base_url: str
    active_model: str
    dev_model: str
    experiment_model: str
    model_installed: bool
    dev_model_installed: bool
    experiment_model_installed: bool
    generation_verified: bool
    last_probe_at: datetime
    detail: str
    model_metadata: InstalledModelMetadataResponse | None = None
    installed_models: list[str] = Field(default_factory=list)
    last_diagnostic_run: DiagnosticRunSummary | None = None
    chat_ready: bool = False
    chat_availability_detail: str


class ModelConnectionTestRequest(BaseModel):
    """Optional overrides for the bounded Settings connection test (cannot supply upstream URLs)."""

    mode: Literal["complete", "stream"] = "complete"


class ModelConnectionTestResponse(BaseModel):
    """Typed response returned by `POST /api/models/test`."""

    label: Literal["Model connection test"] = "Model connection test"
    reply: str
    run: DiagnosticRunSummary
