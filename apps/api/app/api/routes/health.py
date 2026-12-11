"""Liveness and readiness health endpoints."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.schemas.health import (
    ApiReadinessCheck,
    HealthChecks,
    HealthResponse,
    HealthRuntimeConfig,
    ReadinessChecks,
    ReadinessResponse,
)
from app.services.readiness import (
    check_database_readiness,
    check_embedding_readiness,
    check_ollama_readiness,
    check_worker_readiness,
)

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="API liveness check",
    description=(
        "Returns process liveness status and non-secret model configuration. "
        "This endpoint checks API liveness only and does not require PostgreSQL or Ollama."
    ),
)
def get_health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return API liveness status without probing database or model services."""
    return HealthResponse(
        status="ok",
        liveness_only=True,
        service="aura-api",
        version=settings.aura_app_version,
        environment=settings.aura_env,
        timestamp=datetime.now(timezone.utc),
        checks=HealthChecks(),
        config=HealthRuntimeConfig(
            default_model=settings.ollama_dev_model,
            experiment_model=settings.ollama_experiment_model,
            active_model=settings.ollama_active_model,
            ollama_base_url=settings.ollama_base_url,
        ),
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={
        503: {
            "model": ReadinessResponse,
            "description": "Required database prerequisite is unavailable, unmigrated, or missing pgvector.",
        }
    },
    summary="Service readiness check",
    description=(
        "Verifies required PostgreSQL + pgvector + Alembic prerequisites and truthfully probes "
        "local Ollama availability without initiating inference. Embeddings arrive in Module 7."
    ),
)
def get_readiness(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> ReadinessResponse:
    """Return component readiness and chat availability without triggering generation."""
    db_check = check_database_readiness(settings)
    ollama_check = check_ollama_readiness(settings)
    emb_check = check_embedding_readiness(settings)
    is_ready = db_check.status == "ok"
    worker_check = check_worker_readiness(settings, db_ready=is_ready)
    chat_is_ready = (
        db_check.status == "ok"
        and ollama_check.status == "ok"
        and emb_check.status == "ok"
    )

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    if not is_ready:
        chat_detail = "Chat is unavailable because required PostgreSQL prerequisites are not ready."
    elif ollama_check.status != "ok":
        chat_detail = (
            f"Infrastructure is ready, but model inference is unavailable: {ollama_check.detail}"
        )
    elif emb_check.status != "ok":
        chat_detail = (
            f"Database and Ollama are ready, but local embeddings are unavailable: {emb_check.detail}"
        )
    else:
        chat_detail = (
            f"AURA and baseline systems (S1–S4) are ready on '{ollama_check.active_model}' "
            "with CPU embeddings active."
        )

    return ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        service="aura-api",
        version=settings.aura_app_version,
        environment=settings.aura_env,
        timestamp=datetime.now(timezone.utc),
        chat_ready=chat_is_ready,
        chat_availability_detail=chat_detail,
        checks=ReadinessChecks(
            api=ApiReadinessCheck(),
            database=db_check,
            ollama=ollama_check,
            embeddings=emb_check,
            worker=worker_check,
        ),
    )
