"""Authenticated Module 6 extraction diagnostic preview & apply routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.db.coordination import (
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyRetryExhaustedError,
    begin_idempotent_operation,
    complete_idempotent_operation,
    fail_idempotent_operation,
)
from app.db.models import IdempotencyRecord
from app.db.session import get_db
from app.models.ollama_adapter import OllamaAdapter
from app.schemas.extraction import DiagnosticExtractionRequest, DiagnosticExtractionResponse
from app.services.auth import AuthContext, require_authenticated_csrf
from app.services.extraction_orchestrator import (
    apply_extraction_diagnostic,
    preview_extraction_diagnostic,
)

router = APIRouter(prefix="/extraction/diagnostic", tags=["extraction"])


def _get_adapter(request: Request) -> OllamaAdapter:
    return request.app.state.ollama_adapter


def _request_id(request: Request) -> str | None:
    val = request.headers.get("X-Request-ID")
    return val if val and len(val) <= 128 else None


@router.post(
    "/preview",
    response_model=DiagnosticExtractionResponse,
    summary="Extraction diagnostic preview without modifying saved state or chat history",
)
async def post_extraction_preview(
    payload: DiagnosticExtractionRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(_get_adapter),
) -> DiagnosticExtractionResponse:
    response.headers["Cache-Control"] = "no-store"
    bind_engine = db.get_bind()
    return await preview_extraction_diagnostic(
        bind_engine,
        user_id=auth.user.id,
        payload=payload,
        adapter=adapter,
        settings=settings,
    )


@router.post(
    "/apply",
    response_model=DiagnosticExtractionResponse,
    summary="Extraction diagnostic apply persisting labeled source message, run telemetry, and state updates",
)
async def post_extraction_apply(
    payload: DiagnosticExtractionRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(_get_adapter),
) -> DiagnosticExtractionResponse | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    bind_engine = db.get_bind()
    req_id = _request_id(request)

    if not idempotency_key:
        return await apply_extraction_diagnostic(
            bind_engine,
            user_id=auth.user.id,
            payload=payload,
            adapter=adapter,
            settings=settings,
            request_id=req_id,
        )

    cleaned_key = idempotency_key.strip()
    if not cleaned_key or len(cleaned_key) > 128:
        raise ApiError(
            status_code=422,
            code="INVALID_IDEMPOTENCY_KEY",
            message="Idempotency-Key must be between 1 and 128 characters.",
        )

    try:
        claim = begin_idempotent_operation(
            db,
            user_id=auth.user.id,
            operation="extraction.diagnostic.apply",
            idempotency_key=cleaned_key,
            payload=payload.model_dump(mode="json"),
        )
    except IdempotencyConflictError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_CONFLICT", message=str(exc)) from exc
    except IdempotencyInProgressError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_IN_PROGRESS", message=str(exc)) from exc
    except IdempotencyRetryExhaustedError as exc:
        db.rollback()
        raise ApiError(status_code=409, code="IDEMPOTENCY_RETRY_EXHAUSTED", message=str(exc)) from exc

    if claim.replayed:
        return JSONResponse(
            status_code=claim.record.response_status_code or 200,
            content=claim.record.response_payload,
            headers={"Cache-Control": "no-store"},
        )

    claim_id = claim.record.id
    db.commit()

    try:
        result = await apply_extraction_diagnostic(
            bind_engine,
            user_id=auth.user.id,
            payload=payload,
            adapter=adapter,
            settings=settings,
            request_id=req_id,
        )
        encoded = jsonable_encoder(result)
        with Session(bind_engine, autoflush=False, expire_on_commit=False) as idem_db:
            rec = idem_db.get(IdempotencyRecord, claim_id)
            if rec is not None:
                complete_idempotent_operation(
                    idem_db,
                    rec,
                    status_code=200,
                    response_payload=encoded,
                    resource_type="run",
                    resource_id=result.run.run_id if result.run else None,
                )
                idem_db.commit()
        return result
    except Exception as exc:
        with Session(bind_engine, autoflush=False, expire_on_commit=False) as idem_db:
            rec = idem_db.get(IdempotencyRecord, claim_id)
            if rec is not None:
                fail_idempotent_operation(idem_db, rec, error_message=str(exc)[:1000])
                idem_db.commit()
        raise
