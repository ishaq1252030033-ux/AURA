"""Authenticated AURA turn creation, run snapshot, SSE stream, cancel, and retry routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.schemas.chat import (
    ChatTurnAcceptedResponse,
    ChatTurnCreateRequest,
    RunCancelResponse,
    RunSnapshotResponse,
)
from app.services.auth import AuthContext, get_current_auth_context, require_authenticated_csrf
from app.services.chat_orchestrator import (
    cancel_aura_run,
    get_run_snapshot,
    retry_aura_run,
    stream_run_events_sse,
    submit_aura_turn,
)

router = APIRouter(tags=["runs"])


@router.post(
    "/chat/turns",
    response_model=ChatTurnAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit an interactive AURA turn (using existing conversation_id or creating one atomically)",
)
def post_create_and_submit_turn(
    payload: ChatTurnCreateRequest,
    response: Response,
    idempotency_key_hdr: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ChatTurnAcceptedResponse:
    response.headers["Cache-Control"] = "no-store"
    key = (idempotency_key_hdr or payload.idempotency_key or "").strip() or None
    return submit_aura_turn(
        db,
        user=auth.user,
        settings=settings,
        content=payload.content,
        conversation_id=payload.conversation_id,
        system_type=payload.system_type,
        conversation_title=payload.title,
        selected_document_ids=payload.selected_document_ids,
        task_id=payload.task_id,
        idempotency_key=key,
    )


@router.get(
    "/runs/{run_id}",
    response_model=RunSnapshotResponse,
    summary="Fetch full owner-scoped run snapshot, stage artifacts, tool results, and telemetry",
)
def get_run(
    run_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> RunSnapshotResponse:
    response.headers["Cache-Control"] = "no-store"
    return get_run_snapshot(db, user_id=auth.user.id, run_id=run_id)


@router.get(
    "/runs/{run_id}/events",
    summary="Stream persisted monotonic run events via Server-Sent Events (never triggers model calls)",
)
async def stream_run_events(
    run_id: uuid.UUID,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    # Ownership check up front (404 on missing/foreign run)
    _ = get_run_snapshot(db, user_id=auth.user.id, run_id=run_id)
    cursor = after_seq
    if last_event_id is not None and last_event_id.strip().isdigit():
        cursor = max(cursor, int(last_event_id.strip()))

    bind_engine = db.get_bind()
    return StreamingResponse(
        stream_run_events_sse(
            bind_engine=bind_engine,
            user_id=auth.user.id,
            session_id=auth.session.id,
            run_id=run_id,
            after_seq=cursor,
            settings=settings,
            request_disconnected=request.is_disconnected,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/runs/{run_id}/cancel",
    response_model=RunCancelResponse,
    summary="Cooperatively cancel an active or queued run",
)
def post_cancel_run(
    run_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> RunCancelResponse:
    response.headers["Cache-Control"] = "no-store"
    return cancel_aura_run(db, user_id=auth.user.id, run_id=run_id)


@router.post(
    "/runs/{run_id}/retry",
    response_model=RunSnapshotResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Explicitly retry a failed or cancelled turn while preserving committed state and prior attempt costs",
)
def post_retry_run(
    run_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunSnapshotResponse:
    response.headers["Cache-Control"] = "no-store"
    return retry_aura_run(db, user=auth.user, run_id=run_id, settings=settings)
