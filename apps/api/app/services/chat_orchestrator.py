"""Interactive AURA chat turn submission, idempotency, run snapshot, cancel, retry, and SSE stream."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agent.contracts import AURA_GRAPH_VERSION, AURA_RESPOND_PROMPT_VERSION
from app.agent.events import append_run_event
from app.baselines.s4_profile import snapshot_s4_profile_for_user
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.coordination import (
    acquire_user_state_lock,
    append_conversation_message,
    compute_request_hash,
)
from app.db.models import (
    Conversation,
    Document,
    IdempotencyRecord,
    Job,
    Message,
    ModelCall,
    Run,
    RunEvent,
    Session as AuthSession,
    Task,
    User,
)
from app.models.ollama_adapter import FrozenGenerationConfig
from app.schemas.chat import (
    ChatTurnAcceptedResponse,
    RunCancelResponse,
    RunSnapshotResponse,
)
from app.schemas.conversations import ConversationSummary, MessageSummary
from app.schemas.models import DiagnosticAttemptSummary
from app.services.ownership import (
    get_user_conversation_or_404,
    get_user_document_or_404,
    get_user_run_or_404,
    get_user_task_or_404,
)
from app.services.state_manager import expire_turn_scoped_items_for_turn


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_attempts(calls: list[ModelCall]) -> list[DiagnosticAttemptSummary]:
    return [
        DiagnosticAttemptSummary(
            id=call.id,
            purpose=call.purpose,
            attempt_number=call.attempt_number,
            is_retry=call.is_retry,
            model_name=call.model_name,
            model_digest=call.model_digest,
            schema_or_prompt_version=call.schema_or_prompt_version,
            status=call.status,  # type: ignore[arg-type]
            done_reason=call.done_reason,
            started_at=call.started_at,
            finished_at=call.finished_at,
            queue_wait_ms=call.queue_wait_ms,
            latency_ms=call.latency_ms,
            ttft_ms=call.ttft_ms,
            ollama_total_duration_ms=call.ollama_total_duration_ms,
            ollama_load_duration_ms=call.ollama_load_duration_ms,
            ollama_prompt_eval_duration_ms=call.ollama_prompt_eval_duration_ms,
            ollama_eval_duration_ms=call.ollama_eval_duration_ms,
            prompt_tokens=call.prompt_tokens,
            completion_tokens=call.completion_tokens,
            total_tokens=call.total_tokens,
            accounting_complete=call.accounting_complete,
            token_source=call.token_source,  # type: ignore[arg-type]
            partial_output_chars=call.partial_output_chars,
            error_code=call.error_code,
            error_message=call.error_message,
        )
        for call in calls
    ]


def submit_aura_turn(
    db: Session,
    *,
    user: User,
    settings: Settings,
    content: str,
    conversation_id: uuid.UUID | None = None,
    system_type: str = "aura",
    conversation_title: str | None = None,
    selected_document_ids: list[uuid.UUID] | None = None,
    task_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
) -> ChatTurnAcceptedResponse:
    """Validate inputs/ownership, check idempotency, and atomically create message, run, and durable job."""
    if system_type not in ("aura", "s1", "s2", "s3", "s4"):
        raise ApiError(
            status_code=422,
            code="INVALID_SYSTEM_TYPE",
            message=f"Unsupported system type '{system_type}'.",
        )

    trimmed_content = content.strip()
    if not trimmed_content:
        raise ApiError(
            status_code=422,
            code="EMPTY_CHAT_MESSAGE",
            message="Message content cannot be blank.",
        )
    if len(content) > settings.aura_chat_max_input_chars:
        raise ApiError(
            status_code=422,
            code="CHAT_MESSAGE_TOO_LONG",
            message=f"Message exceeds maximum allowed length of {settings.aura_chat_max_input_chars} characters.",
        )

    doc_ids = list(dict.fromkeys(selected_document_ids or []))
    req_hash = compute_request_hash(
        {
            "conversation_id": str(conversation_id) if conversation_id else None,
            "system_type": system_type,
            "content": content,
            "selected_document_ids": [str(d) for d in doc_ids],
            "task_id": str(task_id) if task_id else None,
            "conversation_title": conversation_title,
        }
    )

    if idempotency_key:
        existing_idem = db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user.id,
                IdempotencyRecord.operation == "chat_submit_turn",
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.request_hash != req_hash:
                raise ApiError(
                    status_code=409,
                    code="IDEMPOTENCY_KEY_CONFLICT",
                    message="Idempotency-Key was already used with a different request payload.",
                )
            if existing_idem.response_payload is not None:
                replay = ChatTurnAcceptedResponse.model_validate(existing_idem.response_payload)
                # Refresh current run status & last_event_seq accurately on replay
                live_run = db.execute(
                    select(Run).where(Run.id == replay.run_id, Run.user_id == user.id)
                ).scalar_one_or_none()
                last_seq = db.execute(
                    select(func.coalesce(func.max(RunEvent.seq), 1)).where(
                        RunEvent.run_id == replay.run_id, RunEvent.user_id == user.id
                    )
                ).scalar_one()
                return replay.model_copy(
                    update={
                        "idempotent_replay": True,
                        "run_status": live_run.status if live_run else replay.run_status,
                        "attempt_count": live_run.attempt_count if live_run else replay.attempt_count,
                        "last_event_seq": int(last_seq),
                    }
                )

    acquire_user_state_lock(db, user.id)

    # Re-check idempotency under user advisory lock for concurrent duplicate submissions
    if idempotency_key:
        existing_idem = db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user.id,
                IdempotencyRecord.operation == "chat_submit_turn",
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.request_hash != req_hash:
                raise ApiError(
                    status_code=409,
                    code="IDEMPOTENCY_KEY_CONFLICT",
                    message="Idempotency-Key was already used with a different request payload.",
                )
            if existing_idem.response_payload is not None:
                replay = ChatTurnAcceptedResponse.model_validate(existing_idem.response_payload)
                return replay.model_copy(update={"idempotent_replay": True})

    # Verify ownership & readiness of selected documents BEFORE inserting conversation/message
    for doc_id in doc_ids:
        doc = get_user_document_or_404(db, document_id=doc_id, user_id=user.id)
        if doc.status != "ready":
            raise ApiError(
                status_code=422,
                code="DOCUMENT_NOT_READY",
                message=f"Selected document '{doc.filename}' is not ready (status: {doc.status}).",
            )

    if conversation_id is not None:
        conv = get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user.id)
        if conv.system_type != system_type:
            raise ApiError(
                status_code=422,
                code="SYSTEM_TYPE_MISMATCH",
                message=f"Conversation belongs to '{conv.system_type}', not '{system_type}'.",
            )
    else:
        cleaned_title = (
            " ".join(conversation_title.strip().split())
            if conversation_title and conversation_title.strip()
            else " ".join(trimmed_content.split())[:72]
        )
        s4_snapshot = None
        s4_hash = None
        if system_type == "s4":
            s4_snapshot, s4_hash = snapshot_s4_profile_for_user(user, settings=settings)
        conv = Conversation(
            user_id=user.id,
            system_type=system_type,
            title=cleaned_title,
            s4_profile_snapshot=s4_snapshot,
            s4_profile_version_hash=s4_hash,
        )
        db.add(conv)
        db.flush()

    resolved_task: Task | None = None
    if conv.system_type != "aura":
        if task_id is not None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message=f"Task IDs are only supported for AURA conversations, not '{conv.system_type}'.",
            )
    elif task_id is not None:
        resolved_task = get_user_task_or_404(db, task_id=task_id, user_id=user.id)
        if resolved_task.conversation_id != conv.id:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="Task does not belong to this conversation.",
            )
        if resolved_task.status != "active":
            raise ApiError(
                status_code=422,
                code="TASK_NOT_ACTIVE",
                message="Selected task is no longer active.",
            )
    else:
        resolved_task = (
            db.execute(
                select(Task).where(
                    Task.user_id == user.id,
                    Task.conversation_id == conv.id,
                    Task.status == "active",
                )
            ).scalar_one_or_none()
            if conv.system_type == "aura"
            else None
        )

    # Check unique idempotency constraint on Run before flushing
    if idempotency_key:
        idem_run = db.execute(
            select(Run).where(Run.user_id == user.id, Run.idempotency_key == idempotency_key)
        ).scalar_one_or_none()
        if idem_run is not None:
            raise ApiError(
                status_code=409,
                code="IDEMPOTENCY_KEY_CONFLICT",
                message="Idempotency-Key was already consumed by another run.",
            )

    user_msg = append_conversation_message(
        db,
        user_id=user.id,
        conversation_id=conv.id,
        role="user",
        content=content,
        status="completed",
    )

    frozen_cfg = FrozenGenerationConfig.from_settings(
        settings,
        model_override=settings.ollama_active_model,
    )
    prompt_bundle = (
        f"{settings.aura_prompt_bundle_version}/{AURA_GRAPH_VERSION}"
        if conv.system_type == "aura"
        else f"{settings.baseline_prompt_bundle_version}/{conv.system_type}/{AURA_RESPOND_PROMPT_VERSION}"
    )
    job_type = "execute_aura_turn" if conv.system_type == "aura" else "execute_baseline_turn"

    run = Run(
        user_id=user.id,
        system_type=conv.system_type,
        conversation_id=conv.id,
        task_id=resolved_task.id if resolved_task else None,
        user_message_id=user_msg.id,
        status="pending",
        attempt_count=1,
        idempotency_key=idempotency_key,
        selected_document_ids=[str(d) for d in doc_ids],
        model_name=frozen_cfg.model,
        generation_config=frozen_cfg.to_dict(),
        prompt_bundle_version=prompt_bundle,
        memory_generation_at_start=user.memory_generation,
    )
    db.add(run)
    db.flush()

    user_msg.run_id = run.id
    if not conv.title:
        conv.title = " ".join(trimmed_content.split())[:72]
    conv.updated_at = _utc_now()

    job = Job(
        user_id=user.id,
        job_type=job_type,
        run_id=run.id,
        payload_json={
            "run_id": str(run.id),
            "conversation_id": str(conv.id),
            "user_message_id": str(user_msg.id),
        },
        status="pending",
        stage="accepted",
        attempts=0,
        max_attempts=settings.worker_max_attempts,
        fencing_token=0,
        run_after=_utc_now(),
    )
    db.add(job)
    db.flush()

    ev = RunEvent(
        user_id=user.id,
        run_id=run.id,
        seq=1,
        attempt_number=1,
        event_type="accepted",
        stage="accepted",
        payload_json={
            "run_id": str(run.id),
            "conversation_id": str(conv.id),
            "user_message_id": str(user_msg.id),
            "attempt_number": 1,
            "selected_document_ids": [str(d) for d in doc_ids],
        },
        created_at=_utc_now(),
    )
    db.add(ev)
    db.flush()

    response_obj = ChatTurnAcceptedResponse(
        idempotent_replay=False,
        conversation=ConversationSummary.model_validate(conv),
        user_message=MessageSummary.model_validate(user_msg),
        run_id=run.id,
        run_status="pending",
        attempt_count=1,
        job_id=job.id,
        last_event_seq=1,
    )

    if idempotency_key:
        db.add(
            IdempotencyRecord(
                user_id=user.id,
                operation="chat_submit_turn",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                status="completed",
                response_status_code=202,
                response_payload=response_obj.model_dump(mode="json"),
                resource_type="run",
                resource_id=run.id,
            )
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(
            status_code=409,
            code="TURN_SUBMISSION_CONFLICT",
            message="Conflicting concurrent turn submission or duplicate idempotency key.",
        ) from exc

    return response_obj


def get_run_snapshot(
    db: Session,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> RunSnapshotResponse:
    """Fetch complete owner-scoped snapshot of a `Run`, its `ModelCall`s, and assistant message."""
    run = get_user_run_or_404(db, run_id=run_id, user_id=user_id)
    calls = list(
        db.execute(
            select(ModelCall)
            .where(ModelCall.run_id == run.id, ModelCall.user_id == user_id)
            .order_by(ModelCall.attempt_number.asc(), ModelCall.created_at.asc())
        ).scalars()
    )
    asst_msg = (
        db.execute(
            select(Message).where(Message.id == run.assistant_message_id, Message.user_id == user_id)
        ).scalar_one_or_none()
        if run.assistant_message_id is not None
        else None
    )
    latest_job = db.execute(
        select(Job)
        .where(
            Job.run_id == run.id,
            Job.user_id == user_id,
            Job.job_type.in_(("execute_aura_turn", "execute_baseline_turn")),
        )
        .order_by(desc(Job.created_at))
        .limit(1)
    ).scalar_one_or_none()
    last_seq = db.execute(
        select(func.coalesce(func.max(RunEvent.seq), 0)).where(
            RunEvent.run_id == run.id, RunEvent.user_id == user_id
        )
    ).scalar_one()

    sel_uuids: list[uuid.UUID] = []
    for raw_id in run.selected_document_ids or []:
        try:
            sel_uuids.append(uuid.UUID(str(raw_id)))
        except ValueError:
            continue

    tool_list = (
        run.tool_results
        if isinstance(run.tool_results, list)
        else ([run.tool_results] if isinstance(run.tool_results, dict) else None)
    )
    return RunSnapshotResponse(
        run_id=run.id,
        conversation_id=run.conversation_id,
        task_id=run.task_id,
        user_message_id=run.user_message_id,
        assistant_message_id=run.assistant_message_id,
        assistant_message=MessageSummary.model_validate(asst_msg) if asst_msg else None,
        system_type=run.system_type,
        status=run.status,  # type: ignore[arg-type]
        done_reason=run.done_reason,
        is_truncated=bool(asst_msg.is_truncated) if asst_msg else (run.done_reason == "length"),
        current_stage=latest_job.stage if latest_job else None,
        attempt_count=run.attempt_count,
        selected_document_ids=sel_uuids,
        effective_state_snapshot=run.effective_state_snapshot,
        plan_record=run.plan_record,
        tool_results=tool_list,
        context_budget=run.context_budget_json,
        extraction_result=run.extraction_result_json,
        retrieval_result=run.retrieval_result_json,
        model_name=run.model_name,
        model_digest=run.model_digest,
        generation_config=run.generation_config or {},
        prompt_bundle_version=run.prompt_bundle_version,
        queue_wait_ms=run.queue_wait_ms,
        latency_ms=run.latency_ms,
        prompt_tokens=run.prompt_tokens,
        completion_tokens=run.completion_tokens,
        total_tokens=run.total_tokens,
        accounting_complete=run.accounting_complete,
        error_code=run.error_code,
        error_message=run.error_message,
        cancellation_requested=run.cancellation_requested_at is not None,
        attempts=_serialize_attempts(calls),
        last_event_seq=int(last_seq),
        started_at=run.started_at,
        finished_at=run.finished_at,
        created_at=run.created_at,
    )


def cancel_aura_run(
    db: Session,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> RunCancelResponse:
    """Persist cooperative cancellation and immediately finalize queued pending jobs."""
    run = get_user_run_or_404(db, run_id=run_id, user_id=user_id)
    now = _utc_now()

    if run.status in ("completed", "failed", "cancelled"):
        return RunCancelResponse(
            run_id=run.id,
            status=run.status,  # type: ignore[arg-type]
            cancellation_requested=run.cancellation_requested_at is not None,
            message=f"Run is already terminal ({run.status}).",
        )

    acquire_user_state_lock(db, user_id)
    locked_run = db.execute(
        select(Run).where(Run.id == run_id, Run.user_id == user_id).with_for_update()
    ).scalar_one()
    if locked_run.status in ("completed", "failed", "cancelled"):
        return RunCancelResponse(
            run_id=locked_run.id,
            status=locked_run.status,  # type: ignore[arg-type]
            cancellation_requested=locked_run.cancellation_requested_at is not None,
            message=f"Run is already terminal ({locked_run.status}).",
        )

    if locked_run.cancellation_requested_at is None:
        locked_run.cancellation_requested_at = now

    pending_job = db.execute(
        select(Job)
        .where(
            Job.run_id == locked_run.id,
            Job.user_id == user_id,
            Job.job_type.in_(("execute_aura_turn", "execute_baseline_turn")),
            Job.status == "pending",
        )
        .with_for_update()
    ).scalar_one_or_none()

    if pending_job is not None and locked_run.status == "pending":
        pending_job.status = "cancelled"
        pending_job.stage = "cancelled"
        pending_job.finished_at = now
        pending_job.lease_expires_at = None

        if locked_run.conversation_id is not None and locked_run.assistant_message_id is None:
            asst_msg = append_conversation_message(
                db,
                user_id=user_id,
                conversation_id=locked_run.conversation_id,
                role="assistant",
                content="Generation stopped before worker execution started.",
                run_id=locked_run.id,
                status="cancelled",
            )
            asst_msg.state_extraction_eligible = False
            locked_run.assistant_message_id = asst_msg.id

        if locked_run.system_type == "aura" and locked_run.user_message_id is not None:
            expire_turn_scoped_items_for_turn(
                db, user_id=user_id, turn_id=locked_run.user_message_id, now=now
            )

        locked_run.status = "cancelled"
        locked_run.done_reason = "cancelled"
        locked_run.finished_at = now
        if locked_run.prompt_tokens is None:
            locked_run.prompt_tokens = 0
            locked_run.completion_tokens = 0
            locked_run.total_tokens = 0
        append_run_event(
            db,
            user_id=user_id,
            run_id=locked_run.id,
            attempt_number=locked_run.attempt_count,
            event_type="cancelled",
            stage="finalize",
            payload={
                "status": "cancelled",
                "done_reason": "cancelled",
                "assistant_message_id": str(locked_run.assistant_message_id)
                if locked_run.assistant_message_id
                else None,
            },
            commit=False,
        )
        db.commit()
        return RunCancelResponse(
            run_id=locked_run.id,
            status="cancelled",
            cancellation_requested=True,
            message="Pending turn cancelled immediately before execution.",
        )

    db.commit()
    return RunCancelResponse(
        run_id=locked_run.id,
        status=locked_run.status,  # type: ignore[arg-type]
        cancellation_requested=True,
        message="Cancellation signal persisted; worker is stopping active execution.",
    )


def retry_aura_run(
    db: Session,
    *,
    user: User,
    run_id: uuid.UUID,
    settings: Settings,
) -> RunSnapshotResponse:
    """Explicitly retry a failed/cancelled AURA turn, preserving committed state & cumulative costs."""
    acquire_user_state_lock(db, user.id)
    run = db.execute(
        select(Run).where(Run.id == run_id, Run.user_id == user.id).with_for_update()
    ).scalar_one_or_none()
    if run is None:
        get_user_run_or_404(db, run_id=run_id, user_id=user.id)

    assert run is not None
    if run.system_type not in ("aura", "s1", "s2", "s3", "s4"):
        raise ApiError(
            status_code=422,
            code="RUN_NOT_RETRYABLE",
            message=f"System '{run.system_type}' runs do not support interactive retry.",
        )
    if run.status not in ("failed", "cancelled"):
        raise ApiError(
            status_code=409,
            code="RUN_NOT_RETRYABLE",
            message=f"Only failed or cancelled runs can be retried (current status: {run.status}).",
        )
    if run.conversation_id is None or run.user_message_id is None:
        raise ApiError(
            status_code=422,
            code="RUN_NOT_RETRYABLE",
            message="Run does not have a valid source conversation and message.",
        )

    get_user_conversation_or_404(db, conversation_id=run.conversation_id, user_id=user.id)

    now = _utc_now()
    # If Clear happened since initial run, update generation watermark and clear stale retrieval/plan
    if user.memory_generation != run.memory_generation_at_start:
        run.memory_generation_at_start = user.memory_generation
        if run.system_type == "aura":
            run.extraction_committed = True  # Never re-extract pre-clear message
            run.extraction_result_json = {
                "outcome": "skipped",
                "method": "no_op",
                "skipped_reason": "PREFERENCES_CLEARED_BEFORE_RETRY",
                "proposals": [],
            }
        run.effective_state_snapshot = None

    # Clear downstream stage caches so retry re-evaluates fresh plan/retrieval while keeping committed state!
    run.retrieval_result_json = None
    run.plan_record = None
    run.tool_results = None
    run.context_budget_json = None
    run.status = "pending"
    run.done_reason = None
    run.error_code = None
    run.error_message = None
    run.cancellation_requested_at = None
    run.finished_at = None
    run.attempt_count += 1

    # Supersede any lingering jobs for this run
    existing_jobs = db.execute(
        select(Job).where(
            Job.run_id == run.id,
            Job.user_id == user.id,
            Job.job_type.in_(("execute_aura_turn", "execute_baseline_turn")),
        )
    ).scalars()
    for ej in existing_jobs:
        if ej.status in ("pending", "leased", "running"):
            ej.status = "cancelled"
            ej.fencing_token += 1
            ej.finished_at = now

    job_type = "execute_aura_turn" if run.system_type == "aura" else "execute_baseline_turn"
    new_job = Job(
        user_id=user.id,
        job_type=job_type,
        run_id=run.id,
        payload_json={
            "run_id": str(run.id),
            "conversation_id": str(run.conversation_id),
            "user_message_id": str(run.user_message_id),
            "attempt_number": run.attempt_count,
        },
        status="pending",
        stage="accepted",
        attempts=0,
        max_attempts=settings.worker_max_attempts,
        fencing_token=0,
        run_after=now,
    )
    db.add(new_job)
    db.flush()

    append_run_event(
        db,
        user_id=user.id,
        run_id=run.id,
        attempt_number=run.attempt_count,
        event_type="retry_started",
        stage="accepted",
        payload={
            "run_id": str(run.id),
            "attempt_number": run.attempt_count,
            "extraction_reused": run.extraction_committed,
        },
        commit=False,
    )
    db.commit()
    return get_run_snapshot(db, user_id=user.id, run_id=run.id)


def _format_sse(event_type: str, seq: int, data: dict[str, Any]) -> str:
    return f"id: {seq}\nevent: {event_type}\ndata: {json.dumps(data, default=str)}\n\n"


async def stream_run_events_sse(
    *,
    bind_engine: Any,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    run_id: uuid.UUID,
    after_seq: int,
    settings: Settings,
    request_disconnected: Any,
) -> AsyncIterator[str]:
    """Read-only SSE stream replaying & tailing persisted `run_events` with session/deletion checks."""
    last_seq = max(0, after_seq)
    last_keepalive = time.monotonic()

    while True:
        if await request_disconnected():
            return

        emitted_batch: list[str] = []
        should_stop = False

        with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
            now = _utc_now()
            row = db.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.id == session_id, AuthSession.user_id == user_id)
            ).first()
            if row is None:
                yield f"event: control_error\ndata: {json.dumps({'code': 'AUTH_REQUIRED', 'message': 'Session is no longer active.'})}\n\n"
                return
            auth_session, usr = row
            if (
                not usr.is_active
                or auth_session.revoked_at is not None
                or auth_session.expires_at <= now
                or auth_session.idle_expires_at <= now
            ):
                yield f"event: control_error\ndata: {json.dumps({'code': 'AUTH_REQUIRED', 'message': 'Session expired or logged out.'})}\n\n"
                return

            run = db.execute(
                select(Run).where(Run.id == run_id, Run.user_id == user_id)
            ).scalar_one_or_none()
            if run is None or (
                run.conversation_id is not None
                and db.execute(
                    select(Conversation.id).where(
                        Conversation.id == run.conversation_id,
                        Conversation.user_id == user_id,
                    )
                ).scalar_one_or_none()
                is None
            ):
                yield f"event: control_error\ndata: {json.dumps({'code': 'RESOURCE_DELETED', 'message': 'Run or conversation was deleted.'})}\n\n"
                return

            events = list(
                db.execute(
                    select(RunEvent)
                    .where(
                        RunEvent.run_id == run_id,
                        RunEvent.user_id == user_id,
                        RunEvent.seq > last_seq,
                    )
                    .order_by(RunEvent.seq.asc())
                    .limit(100)
                ).scalars()
            )
            for ev in events:
                emitted_batch.append(
                    _format_sse(
                        ev.event_type,
                        ev.seq,
                        {
                            "id": str(ev.id),
                            "run_id": str(ev.run_id),
                            "seq": ev.seq,
                            "attempt_number": ev.attempt_number,
                            "event_type": ev.event_type,
                            "stage": ev.stage,
                            "payload": ev.payload_json,
                            "created_at": ev.created_at.isoformat(),
                        },
                    )
                )
                last_seq = ev.seq

            if run.status in ("completed", "failed", "cancelled") and not events:
                should_stop = True

        for chunk in emitted_batch:
            yield chunk
            last_keepalive = time.monotonic()

        if should_stop:
            return

        if (time.monotonic() - last_keepalive) >= settings.aura_sse_keepalive_seconds:
            yield ": keepalive\n\n"
            last_keepalive = time.monotonic()

        await asyncio.sleep(settings.aura_sse_poll_interval_seconds)
