"""Owner-scoped conversation routes enforcing active authentication and user ownership."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import asc, func, or_, select
from sqlalchemy.orm import Session

from app.baselines.s4_profile import snapshot_s4_profile_for_user
from app.core.config import Settings, get_settings
from app.db.models import Conversation, Job, ModelCall, Run, RunEvent, User
from app.db.session import get_db
from app.schemas.chat import ChatTurnAcceptedResponse, ChatTurnSubmitRequest
from app.schemas.conversations import (
    ConversationDetailResponse,
    ConversationRunSummary,
    ConversationSummary,
    DeleteConversationResponse,
    MessageSummary,
)
from app.schemas.models import DiagnosticAttemptSummary
from app.schemas.state import ConversationCreateRequest
from app.services.account_controls import delete_conversation_for_user
from app.services.auth import AuthContext, get_current_user, require_authenticated_csrf
from app.services.chat_orchestrator import _serialize_attempts, submit_aura_turn
from app.services.ownership import (
    get_user_conversation_or_404,
    list_conversation_messages_paginated,
    list_user_conversations,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get(
    "",
    response_model=list[ConversationSummary],
    summary="List conversations owned by the authenticated account",
)
def get_conversations(
    response: Response,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConversationSummary]:
    response.headers["Cache-Control"] = "no-store"
    items = list_user_conversations(db, user_id=current_user.id, limit=limit, offset=offset)
    return [ConversationSummary.model_validate(item) for item in items]


@router.post(
    "",
    response_model=ConversationSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new conversation owned by the authenticated account",
)
def create_conversation(
    payload: ConversationCreateRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ConversationSummary:
    response.headers["Cache-Control"] = "no-store"
    cleaned_title = (
        " ".join(payload.title.strip().split())
        if payload.title is not None and payload.title.strip()
        else None
    )
    s4_snapshot = None
    s4_hash = None
    if payload.system_type == "s4":
        s4_snapshot, s4_hash = snapshot_s4_profile_for_user(auth.user, settings=settings)

    conv = Conversation(
        user_id=auth.user.id,
        system_type=payload.system_type,
        title=cleaned_title,
        s4_profile_snapshot=s4_snapshot,
        s4_profile_version_hash=s4_hash,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummary.model_validate(conv)


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Fetch a single owner-scoped conversation, its messages, and persisted run traces",
)
def get_conversation_detail(
    conversation_id: uuid.UUID,
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    before_seq: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    conv = get_user_conversation_or_404(
        db, conversation_id=conversation_id, user_id=current_user.id
    )
    messages, total_messages, has_older_messages = list_conversation_messages_paginated(
        db,
        conversation_id=conversation_id,
        user_id=current_user.id,
        limit=limit,
        before_seq=before_seq,
    )
    referenced_run_ids = {m.run_id for m in messages if m.run_id is not None}
    run_rows = list(
        db.execute(
            select(Run)
            .where(
                Run.conversation_id == conversation_id,
                Run.user_id == current_user.id,
                or_(
                    Run.id.in_(referenced_run_ids) if referenced_run_ids else False,
                    Run.status.in_(("pending", "running", "failed", "cancelled")),
                ),
            )
            .order_by(asc(Run.created_at))
        ).scalars()
    )
    run_ids = [r.id for r in run_rows]
    calls_by_run: dict[uuid.UUID, list[ModelCall]] = {}
    stage_by_run: dict[uuid.UUID, str | None] = {}
    max_seq_by_run: dict[uuid.UUID, int] = {}
    trunc_by_msg: dict[uuid.UUID, bool] = {m.id: bool(m.is_truncated) for m in messages}

    if run_ids:
        for call in db.execute(
            select(ModelCall)
            .where(ModelCall.run_id.in_(run_ids), ModelCall.user_id == current_user.id)
            .order_by(asc(ModelCall.attempt_number), asc(ModelCall.created_at))
        ).scalars():
            calls_by_run.setdefault(call.run_id, []).append(call)

        for j in db.execute(
            select(Job)
            .where(
                Job.run_id.in_(run_ids),
                Job.user_id == current_user.id,
                Job.job_type.in_(("execute_aura_turn", "execute_baseline_turn")),
            )
            .order_by(asc(Job.created_at))
        ).scalars():
            if j.run_id is not None:
                stage_by_run[j.run_id] = j.stage

        for rid, max_seq in db.execute(
            select(RunEvent.run_id, func.max(RunEvent.seq))
            .where(RunEvent.run_id.in_(run_ids), RunEvent.user_id == current_user.id)
            .group_by(RunEvent.run_id)
        ).all():
            max_seq_by_run[rid] = int(max_seq or 0)

    run_summaries: list[ConversationRunSummary] = []
    for r in run_rows:
        sel_uuids: list[uuid.UUID] = []
        for raw_id in r.selected_document_ids or []:
            try:
                sel_uuids.append(uuid.UUID(str(raw_id)))
            except ValueError:
                continue
        tool_list = (
            r.tool_results
            if isinstance(r.tool_results, list)
            else ([r.tool_results] if isinstance(r.tool_results, dict) else None)
        )
        run_calls = calls_by_run.get(r.id, [])
        is_trunc = (
            trunc_by_msg.get(r.assistant_message_id, False)
            if r.assistant_message_id is not None
            else (r.done_reason == "length")
        )
        run_summaries.append(
            ConversationRunSummary(
                run_id=r.id,
                task_id=r.task_id,
                user_message_id=r.user_message_id,
                assistant_message_id=r.assistant_message_id,
                system_type=r.system_type,
                status=r.status,  # type: ignore[arg-type]
                done_reason=r.done_reason,
                is_truncated=is_trunc,
                current_stage=stage_by_run.get(r.id),
                attempt_count=r.attempt_count,
                selected_document_ids=sel_uuids,
                effective_state_snapshot=r.effective_state_snapshot,
                plan_record=r.plan_record,
                tool_results=tool_list,
                context_budget=r.context_budget_json,
                retrieval_result=r.retrieval_result_json,
                model_name=r.model_name,
                model_digest=r.model_digest,
                prompt_bundle_version=r.prompt_bundle_version,
                prompt_tokens=r.prompt_tokens,
                completion_tokens=r.completion_tokens,
                total_tokens=r.total_tokens,
                accounting_complete=r.accounting_complete,
                latency_ms=r.latency_ms,
                error_code=r.error_code,
                error_message=r.error_message,
                last_event_seq=max_seq_by_run.get(r.id, 0),
                attempts=_serialize_attempts(run_calls),
                created_at=r.created_at,
                finished_at=r.finished_at,
            )
        )

    return ConversationDetailResponse(
        conversation=ConversationSummary.model_validate(conv),
        messages=[MessageSummary.model_validate(msg) for msg in messages],
        runs=run_summaries,
        total_messages=total_messages,
        has_older_messages=has_older_messages,
        oldest_loaded_seq=messages[0].sequence_num if messages else None,
        newest_loaded_seq=messages[-1].sequence_num if messages else None,
    )


@router.post(
    "/{conversation_id}/messages",
    response_model=ChatTurnAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit a user message to an owned conversation and schedule durable execution",
)
def post_conversation_message(
    conversation_id: uuid.UUID,
    payload: ChatTurnSubmitRequest,
    response: Response,
    idempotency_key_hdr: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ChatTurnAcceptedResponse:
    response.headers["Cache-Control"] = "no-store"
    conv = get_user_conversation_or_404(
        db, conversation_id=conversation_id, user_id=auth.user.id
    )
    key = (idempotency_key_hdr or payload.idempotency_key or "").strip() or None
    return submit_aura_turn(
        db,
        user=auth.user,
        settings=settings,
        content=payload.content,
        conversation_id=conversation_id,
        system_type=conv.system_type,
        selected_document_ids=payload.selected_document_ids,
        task_id=payload.task_id,
        idempotency_key=key,
    )


@router.delete(
    "/{conversation_id}",
    response_model=DeleteConversationResponse,
    summary="Delete a single conversation while preserving persistent user preferences",
)
def delete_conversation(
    conversation_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> DeleteConversationResponse:
    response.headers["Cache-Control"] = "no-store"
    summary = delete_conversation_for_user(
        db, user_id=auth.user.id, conversation_id=conversation_id
    )
    return DeleteConversationResponse(
        deleted=True,
        conversation_id=summary.conversation_id,
        messages_deleted=summary.messages_deleted,
        runs_deleted=summary.runs_deleted,
        tasks_deleted=summary.tasks_deleted,
        scoped_state_items_deleted=summary.scoped_state_items_deleted,
        persistent_state_items_unlinked=summary.persistent_state_items_unlinked,
        memory_embeddings_deleted=summary.memory_embeddings_deleted,
    )
