"""Account controls: settings updates, export, preference erasure, and safe account/conversation deletion."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.security import verify_password
from app.db.coordination import acquire_user_state_lock
from app.db.models import (
    CaseRun,
    Conversation,
    Document,
    DocumentChunk,
    EvaluationLabel,
    Experiment,
    IdempotencyRecord,
    InferenceLease,
    Job,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    RunEvent,
    Session as AuthSession,
    StateEvent,
    StateItem,
    StateKeyBarrier,
    StorageCleanup,
    Task,
    User,
)
from app.services.document_storage import unlink_file_or_record_cleanup
from app.services.ownership import get_user_conversation_or_404
from app.services.rate_limit import reset_rate_limit


@dataclass(slots=True)
class ClearPreferencesSummary:
    """Counts of erased preference artifacts produced by Clear Saved Preferences."""

    state_items_deleted: int
    state_events_deleted: int
    memory_embeddings_deleted: int
    messages_marked_ineligible: int
    run_snapshots_cleared: int
    memory_generation: int
    preferences_cleared_at: datetime


@dataclass(slots=True)
class DeleteConversationSummary:
    """Counts of records removed or unlinked during single-conversation deletion."""

    conversation_id: uuid.UUID
    messages_deleted: int
    runs_deleted: int
    tasks_deleted: int
    scoped_state_items_deleted: int
    persistent_state_items_unlinked: int
    memory_embeddings_deleted: int


@dataclass(slots=True)
class DeleteAccountSummary:
    """Confirmation payload returned after full account erasure."""

    deleted_user_id: uuid.UUID
    deleted_username: str


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def update_user_controls(
    db: Session,
    *,
    user: User,
    state_capture_enabled: bool | None = None,
    memory_retention_enabled: bool | None = None,
    s4_profile_json: dict[str, Any] | None = None,
    update_s4_profile: bool = False,
) -> User:
    """Update authenticated user's privacy controls and/or S4 baseline profile."""
    if state_capture_enabled is not None:
        user.state_capture_enabled = state_capture_enabled
    if memory_retention_enabled is not None:
        user.memory_retention_enabled = memory_retention_enabled
    if update_s4_profile:
        user.s4_profile_json = s4_profile_json
    db.commit()
    db.refresh(user)
    return user


def export_user_information(
    db: Session, *, user: User, now: datetime | None = None
) -> dict[str, Any]:
    """Export all user-owned AURA records cleanly while excluding secrets, hashes, and host paths."""
    current = _utc_now(now)
    uid = user.id

    conversations = list(
        db.execute(
            select(Conversation).where(Conversation.user_id == uid).order_by(Conversation.created_at)
        ).scalars()
    )
    messages = list(
        db.execute(
            select(Message)
            .where(Message.user_id == uid)
            .order_by(Message.conversation_id, Message.sequence_num)
        ).scalars()
    )
    tasks = list(
        db.execute(select(Task).where(Task.user_id == uid).order_by(Task.created_at)).scalars()
    )
    state_items = list(
        db.execute(
            select(StateItem).where(StateItem.user_id == uid).order_by(StateItem.created_at)
        ).scalars()
    )
    state_events = list(
        db.execute(
            select(StateEvent).where(StateEvent.user_id == uid).order_by(StateEvent.created_at)
        ).scalars()
    )
    documents = list(
        db.execute(
            select(Document).where(Document.user_id == uid).order_by(Document.created_at)
        ).scalars()
    )
    document_chunks = list(
        db.execute(
            select(DocumentChunk)
            .where(DocumentChunk.user_id == uid)
            .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
        ).scalars()
    )
    runs = list(
        db.execute(select(Run).where(Run.user_id == uid).order_by(Run.created_at)).scalars()
    )
    model_calls = list(
        db.execute(
            select(ModelCall).where(ModelCall.user_id == uid).order_by(ModelCall.created_at)
        ).scalars()
    )
    experiments = list(
        db.execute(
            select(Experiment).where(Experiment.user_id == uid).order_by(Experiment.created_at)
        ).scalars()
    )
    case_runs = list(
        db.execute(
            select(CaseRun).where(CaseRun.user_id == uid).order_by(CaseRun.created_at)
        ).scalars()
    )
    evaluation_labels = list(
        db.execute(
            select(EvaluationLabel)
            .where(EvaluationLabel.user_id == uid)
            .order_by(EvaluationLabel.created_at)
        ).scalars()
    )
    memory_embeddings = list(
        db.execute(
            select(MemoryEmbedding)
            .where(MemoryEmbedding.user_id == uid)
            .order_by(MemoryEmbedding.created_at)
        ).scalars()
    )
    jobs = list(
        db.execute(
            select(Job).where(Job.user_id == uid).order_by(Job.created_at)
        ).scalars()
    )
    storage_cleanups = list(
        db.execute(
            select(StorageCleanup)
            .where(StorageCleanup.user_id == uid)
            .order_by(StorageCleanup.created_at)
        ).scalars()
    )
    run_events = list(
        db.execute(
            select(RunEvent)
            .where(RunEvent.user_id == uid)
            .order_by(RunEvent.created_at, RunEvent.seq)
        ).scalars()
    )

    return {
        "export_version": "1.0",
        "exported_at": _iso(current),
        "account": {
            "id": str(uid),
            "username": user.username,
            "state_capture_enabled": user.state_capture_enabled,
            "memory_retention_enabled": user.memory_retention_enabled,
            "memory_generation": user.memory_generation,
            "preferences_cleared_at": _iso(user.preferences_cleared_at),
            "s4_profile_json": user.s4_profile_json,
            "last_login_at": _iso(user.last_login_at),
            "created_at": _iso(user.created_at),
            "updated_at": _iso(user.updated_at),
        },
        "conversations": [
            {
                "id": str(item.id),
                "system_type": item.system_type,
                "title": item.title,
                "is_diagnostic": item.is_diagnostic,
                "s4_profile_snapshot": item.s4_profile_snapshot,
                "s4_profile_version_hash": item.s4_profile_version_hash,
                "archived_at": _iso(item.archived_at),
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item in conversations
        ],
        "messages": [
            {
                "id": str(item.id),
                "conversation_id": str(item.conversation_id),
                "run_id": str(item.run_id) if item.run_id else None,
                "role": item.role,
                "content": item.content,
                "sequence_num": item.sequence_num,
                "status": item.status,
                "state_extraction_eligible": item.state_extraction_eligible,
                "is_diagnostic": item.is_diagnostic,
                "error_code": item.error_code,
                "error_message": item.error_message,
                "created_at": _iso(item.created_at),
            }
            for item in messages
        ],
        "tasks": [
            {
                "id": str(item.id),
                "conversation_id": str(item.conversation_id),
                "goal": item.goal,
                "status": item.status,
                "started_at": _iso(item.started_at),
                "ended_at": _iso(item.ended_at),
                "created_at": _iso(item.created_at),
            }
            for item in tasks
        ],
        "state_items": [
            {
                "id": str(item.id),
                "field_key": item.field_key,
                "value_json": item.value_json,
                "scope": item.scope,
                "conversation_id": str(item.conversation_id) if item.conversation_id else None,
                "task_id": str(item.task_id) if item.task_id else None,
                "turn_id": str(item.turn_id) if item.turn_id else None,
                "origin": item.origin,
                "source_message_id": str(item.source_message_id)
                if item.source_message_id
                else None,
                "confidence": item.confidence,
                "priority": item.priority,
                "active_status": item.active_status,
                "expiry": _iso(item.expiry),
                "revision": item.revision,
                "memory_generation": item.memory_generation,
                "key_generation": item.key_generation,
                "change_reason": item.change_reason,
                "superseded_by_id": str(item.superseded_by_id) if item.superseded_by_id else None,
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item in state_items
        ],
        "state_events": [
            {
                "id": str(item.id),
                "state_item_id": str(item.state_item_id) if item.state_item_id else None,
                "field_key": item.field_key,
                "old_value_json": item.old_value_json,
                "new_value_json": item.new_value_json,
                "operation": item.operation,
                "outcome": item.outcome,
                "reason_code": item.reason_code,
                "reason": item.reason,
                "source": item.source,
                "memory_generation": item.memory_generation,
                "run_id": str(item.run_id) if item.run_id else None,
                "created_at": _iso(item.created_at),
            }
            for item in state_events
        ],
        "documents": [
            {
                "id": str(item.id),
                "filename": item.filename,
                "mime_type": item.mime_type,
                "size_bytes": item.size_bytes,
                "content_hash": item.content_hash,
                "status": item.status,
                "active_version": item.active_version,
                "target_version": item.target_version,
                "chunking_version": item.chunking_version,
                "embedding_model": item.embedding_model,
                "embedding_revision": item.embedding_revision,
                "metadata_json": item.metadata_json,
                "created_at": _iso(item.created_at),
            }
            for item in documents
        ],
        "document_chunks": [
            {
                "id": str(item.id),
                "document_id": str(item.document_id),
                "ingestion_version": item.ingestion_version,
                "chunk_index": item.chunk_index,
                "chunk_text": item.chunk_text,
                "page_number": item.page_number,
                "section_title": item.section_title,
                "token_count": item.token_count,
                "chunking_version": item.chunking_version,
                "metadata_json": item.metadata_json,
                "embedding_model": item.embedding_model,
                "embedding_revision": item.embedding_revision,
                "has_embedding": item.embedding is not None,
                "created_at": _iso(item.created_at),
            }
            for item in document_chunks
        ],
        "runs": [
            {
                "id": str(item.id),
                "system_type": item.system_type,
                "conversation_id": str(item.conversation_id) if item.conversation_id else None,
                "task_id": str(item.task_id) if item.task_id else None,
                "status": item.status,
                "user_message_id": str(item.user_message_id) if item.user_message_id else None,
                "assistant_message_id": str(item.assistant_message_id) if item.assistant_message_id else None,
                "attempt_count": item.attempt_count,
                "done_reason": item.done_reason,
                "selected_document_ids": item.selected_document_ids,
                "effective_state_snapshot": item.effective_state_snapshot,
                "plan_record": item.plan_record,
                "tool_results": item.tool_results,
                "context_budget_json": item.context_budget_json,
                "model_name": item.model_name,
                "model_digest": item.model_digest,
                "generation_config": item.generation_config,
                "prompt_bundle_version": item.prompt_bundle_version,
                "queue_wait_ms": item.queue_wait_ms,
                "latency_ms": item.latency_ms,
                "prompt_tokens": item.prompt_tokens,
                "completion_tokens": item.completion_tokens,
                "total_tokens": item.total_tokens,
                "accounting_complete": item.accounting_complete,
                "error_code": item.error_code,
                "error_message": item.error_message,
                "created_at": _iso(item.created_at),
            }
            for item in runs
        ],
        "model_calls": [
            {
                "id": str(item.id),
                "run_id": str(item.run_id),
                "purpose": item.purpose,
                "attempt_number": item.attempt_number,
                "is_retry": item.is_retry,
                "model_name": item.model_name,
                "model_digest": item.model_digest,
                "generation_config": item.generation_config,
                "schema_or_prompt_version": item.schema_or_prompt_version,
                "status": item.status,
                "started_at": _iso(item.started_at),
                "finished_at": _iso(item.finished_at),
                "queue_wait_ms": item.queue_wait_ms,
                "latency_ms": item.latency_ms,
                "ttft_ms": item.ttft_ms,
                "ollama_total_duration_ms": item.ollama_total_duration_ms,
                "ollama_load_duration_ms": item.ollama_load_duration_ms,
                "ollama_prompt_eval_duration_ms": item.ollama_prompt_eval_duration_ms,
                "ollama_eval_duration_ms": item.ollama_eval_duration_ms,
                "prompt_tokens": item.prompt_tokens,
                "completion_tokens": item.completion_tokens,
                "total_tokens": item.total_tokens,
                "accounting_complete": item.accounting_complete,
                "token_source": item.token_source,
                "partial_output_chars": item.partial_output_chars,
                "done_reason": item.done_reason,
                "error_code": item.error_code,
                "created_at": _iso(item.created_at),
            }
            for item in model_calls
        ],
        "experiments": [
            {
                "id": str(item.id),
                "name": item.name,
                "mode": item.mode,
                "split": item.split,
                "dataset_version": item.dataset_version,
                "dataset_release_version": item.dataset_release_version,
                "prompt_bundle_version": item.prompt_bundle_version,
                "model_name": item.model_name,
                "model_digest": item.model_digest,
                "execution_seed": item.execution_seed,
                "repetitions": item.repetitions,
                "generation_config": item.generation_config,
                "systems_config": item.systems_config,
                "ablation_config": item.ablation_config,
                "manifest_json": item.manifest_json,
                "summary_json": item.summary_json,
                "status": item.status,
                "created_at": _iso(item.created_at),
                "started_at": _iso(item.started_at),
                "finished_at": _iso(item.finished_at),
            }
            for item in experiments
        ],
        "case_runs": [
            {
                "id": str(item.id),
                "experiment_id": str(item.experiment_id),
                "system_type": item.system_type,
                "case_id": item.case_id,
                "repetition": item.repetition,
                "turn_number": item.turn_number,
                "run_id": str(item.run_id) if item.run_id else None,
                "status": item.status,
                "results_json": item.results_json,
                "created_at": _iso(item.created_at),
            }
            for item in case_runs
        ],
        "evaluation_labels": [
            {
                "id": str(item.id),
                "experiment_id": str(item.experiment_id) if item.experiment_id else None,
                "case_run_id": str(item.case_run_id) if item.case_run_id else None,
                "case_id": item.case_id,
                "turn_number": item.turn_number,
                "metric_name": item.metric_name,
                "expected_value_json": item.expected_value_json,
                "reviewed_value_json": item.reviewed_value_json,
                "review_status": item.review_status,
                "reviewed_at": _iso(item.reviewed_at),
                "created_at": _iso(item.created_at),
            }
            for item in evaluation_labels
        ],
        "memory_embeddings": [
            {
                "id": str(item.id),
                "source_message_id": str(item.source_message_id),
                "system_type": item.system_type,
                "conversation_id": str(item.conversation_id),
                "chunk_index": item.chunk_index,
                "chunk_text": item.chunk_text,
                "token_count": item.token_count,
                "chunking_version": item.chunking_version,
                "memory_generation": item.memory_generation,
                "is_diagnostic": item.is_diagnostic,
                "embedding_model": item.embedding_model,
                "embedding_revision": item.embedding_revision,
                "is_eligible": item.is_eligible,
                "deleted_at": _iso(item.deleted_at),
                "created_at": _iso(item.created_at),
            }
            for item in memory_embeddings
        ],
        "jobs": [
            {
                "id": str(item.id),
                "job_type": item.job_type,
                "document_id": str(item.document_id) if item.document_id else None,
                "status": item.status,
                "stage": item.stage,
                "attempts": item.attempts,
                "max_attempts": item.max_attempts,
                "error_message": item.error_message,
                "created_at": _iso(item.created_at),
                "started_at": _iso(item.started_at),
                "finished_at": _iso(item.finished_at),
            }
            for item in jobs
        ],
        "storage_cleanups": [
            {
                "id": str(item.id),
                "document_id": str(item.document_id) if item.document_id else None,
                "status": item.status,
                "attempts": item.attempts,
                "last_error": item.last_error,
                "created_at": _iso(item.created_at),
                "completed_at": _iso(item.completed_at),
            }
            for item in storage_cleanups
        ],
        "run_events": [
            {
                "id": str(item.id),
                "run_id": str(item.run_id),
                "seq": item.seq,
                "attempt_number": item.attempt_number,
                "event_type": item.event_type,
                "stage": item.stage,
                "payload_json": item.payload_json,
                "created_at": _iso(item.created_at),
            }
            for item in run_events
        ],
    }


def clear_saved_preferences(
    db: Session, *, user_id: uuid.UUID, now: datetime | None = None
) -> ClearPreferencesSummary:
    """Hard-delete learned AURA preferences/audit/memory vectors and block re-extraction from history."""
    current = _utc_now(now)
    locked_user = db.execute(
        select(User).where(User.id == user_id).with_for_update()
    ).scalar_one_or_none()
    if locked_user is None or not locked_user.is_active:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="User account was not found.",
        )

    acquire_user_state_lock(db, user_id)

    events_deleted = db.execute(
        delete(StateEvent).where(StateEvent.user_id == user_id)
    ).rowcount or 0
    db.execute(
        update(StateItem).where(StateItem.user_id == user_id).values(superseded_by_id=None)
    )
    items_deleted = db.execute(
        delete(StateItem).where(StateItem.user_id == user_id)
    ).rowcount or 0
    db.execute(delete(StateKeyBarrier).where(StateKeyBarrier.user_id == user_id))
    memories_deleted = db.execute(
        delete(MemoryEmbedding).where(MemoryEmbedding.user_id == user_id)
    ).rowcount or 0
    messages_marked = db.execute(
        update(Message)
        .where(Message.user_id == user_id, Message.state_extraction_eligible.is_(True))
        .values(state_extraction_eligible=False)
    ).rowcount or 0
    snapshots_cleared = db.execute(
        update(Run)
        .where(
            Run.user_id == user_id,
            (
                Run.effective_state_snapshot.is_not(None)
                | Run.plan_record.is_not(None)
                | Run.tool_results.is_not(None)
                | Run.context_budget_json.is_not(None)
                | Run.extraction_result_json.is_not(None)
                | Run.retrieval_result_json.is_not(None)
            ),
        )
        .values(
            effective_state_snapshot=None,
            plan_record=None,
            tool_results=None,
            context_budget_json=None,
            extraction_result_json=None,
            retrieval_result_json=None,
        )
    ).rowcount or 0
    # Scrub copied state/plan/tool/stage preference values from RunEvent logs & invalidate active runs/jobs
    db.execute(
        update(RunEvent)
        .where(
            RunEvent.user_id == user_id,
            RunEvent.event_type.in_(("state_updated", "plan_ready", "tool_result")),
        )
        .values(payload_json={"redacted_by_erasure": True})
    )
    db.execute(
        update(Run)
        .where(
            Run.user_id == user_id,
            Run.status.in_(("pending", "running")),
            Run.cancellation_requested_at.is_(None),
        )
        .values(cancellation_requested_at=current, extraction_committed=True)
    )
    db.execute(
        update(Job)
        .where(
            Job.user_id == user_id,
            Job.job_type.in_(("execute_aura_turn", "execute_baseline_turn", "index_messages")),
            Job.status.in_(("pending", "leased", "running")),
        )
        .values(
            status="cancelled",
            stage="cancelled",
            finished_at=current,
            lease_expires_at=None,
            error_message="Cancelled because saved preferences were cleared.",
        )
    )

    locked_user.memory_generation += 1
    locked_user.preferences_cleared_at = current
    db.commit()
    db.refresh(locked_user)

    return ClearPreferencesSummary(
        state_items_deleted=items_deleted,
        state_events_deleted=events_deleted,
        memory_embeddings_deleted=memories_deleted,
        messages_marked_ineligible=messages_marked,
        run_snapshots_cleared=snapshots_cleared,
        memory_generation=locked_user.memory_generation,
        preferences_cleared_at=locked_user.preferences_cleared_at or current,
    )


def delete_conversation_for_user(
    db: Session, *, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> DeleteConversationSummary:
    """Delete one conversation, its messages/tasks/runs/scoped state, while keeping persistent state."""
    acquire_user_state_lock(db, user_id)
    conv = get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)

    task_ids = list(
        db.execute(
            select(Task.id).where(
                Task.conversation_id == conv.id, Task.user_id == user_id
            )
        ).scalars()
    )
    message_ids = list(
        db.execute(
            select(Message.id).where(
                Message.conversation_id == conv.id, Message.user_id == user_id
            )
        ).scalars()
    )
    run_ids = list(
        db.execute(
            select(Run.id).where(Run.conversation_id == conv.id, Run.user_id == user_id)
        ).scalars()
    )

    # Delete task/turn-scoped state items & events tied to this conversation; preserve persistent items.
    scoped_item_ids_stmt = select(StateItem.id).where(
        StateItem.user_id == user_id,
        StateItem.scope.in_(("task", "turn")),
        (
            (StateItem.conversation_id == conv.id)
            | (StateItem.task_id.in_(task_ids) if task_ids else False)
            | (StateItem.turn_id.in_(message_ids) if message_ids else False)
        ),
    )
    scoped_item_ids = list(db.execute(scoped_item_ids_stmt).scalars())

    if run_ids:
        db.execute(
            update(StateEvent)
            .where(StateEvent.user_id == user_id, StateEvent.run_id.in_(run_ids))
            .values(run_id=None)
        )
        db.execute(
            update(CaseRun)
            .where(CaseRun.user_id == user_id, CaseRun.run_id.in_(run_ids))
            .values(run_id=None)
        )

    if scoped_item_ids:
        db.execute(
            update(StateItem)
            .where(
                StateItem.user_id == user_id,
                StateItem.superseded_by_id.in_(scoped_item_ids),
            )
            .values(superseded_by_id=None)
        )
        db.execute(
            delete(StateEvent).where(
                StateEvent.user_id == user_id,
                StateEvent.state_item_id.in_(scoped_item_ids),
            )
        )
        scoped_deleted = (
            db.execute(
                delete(StateItem).where(
                    StateItem.user_id == user_id,
                    StateItem.id.in_(scoped_item_ids),
                )
            ).rowcount
            or 0
        )
    else:
        scoped_deleted = 0

    persistent_unlinked_conv = (
        db.execute(
            update(StateItem)
            .where(
                StateItem.user_id == user_id,
                StateItem.scope == "persistent",
                StateItem.conversation_id == conv.id,
            )
            .values(conversation_id=None)
        ).rowcount
        or 0
    )
    if message_ids:
        persistent_unlinked_msg = (
            db.execute(
                update(StateItem)
                .where(
                    StateItem.user_id == user_id,
                    StateItem.scope == "persistent",
                    StateItem.source_message_id.in_(message_ids),
                )
                .values(source_message_id=None)
            ).rowcount
            or 0
        )
    else:
        persistent_unlinked_msg = 0

    mem_deleted = (
        db.execute(
            delete(MemoryEmbedding).where(
                MemoryEmbedding.user_id == user_id,
                MemoryEmbedding.conversation_id == conv.id,
            )
        ).rowcount
        or 0
    )
    msg_deleted = (
        db.execute(
            delete(Message).where(
                Message.user_id == user_id, Message.conversation_id == conv.id
            )
        ).rowcount
        or 0
    )
    if run_ids:
        db.execute(
            delete(RunEvent).where(
                RunEvent.user_id == user_id, RunEvent.run_id.in_(run_ids)
            )
        )
        db.execute(
            delete(Job).where(
                Job.user_id == user_id, Job.run_id.in_(run_ids)
            )
        )
        db.execute(
            delete(ModelCall).where(
                ModelCall.user_id == user_id, ModelCall.run_id.in_(run_ids)
            )
        )
    runs_deleted = (
        db.execute(
            delete(Run).where(Run.user_id == user_id, Run.conversation_id == conv.id)
        ).rowcount
        or 0
    )
    tasks_deleted = (
        db.execute(
            delete(Task).where(Task.user_id == user_id, Task.conversation_id == conv.id)
        ).rowcount
        or 0
    )
    db.execute(
        delete(Conversation).where(
            Conversation.user_id == user_id, Conversation.id == conv.id
        )
    )
    db.commit()

    return DeleteConversationSummary(
        conversation_id=conv.id,
        messages_deleted=msg_deleted,
        runs_deleted=runs_deleted,
        tasks_deleted=tasks_deleted,
        scoped_state_items_deleted=scoped_deleted,
        persistent_state_items_unlinked=max(persistent_unlinked_conv, persistent_unlinked_msg),
        memory_embeddings_deleted=mem_deleted,
    )


def delete_account_permanently(
    db: Session,
    *,
    user_id: uuid.UUID,
    password: str,
    settings: Settings,
) -> DeleteAccountSummary:
    """Verify password and atomically delete the user plus all child rows in FK-safe order."""
    locked_user = db.execute(
        select(User).where(User.id == user_id).with_for_update()
    ).scalar_one_or_none()
    if locked_user is None or not locked_user.is_active:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="User account was not found.",
        )

    is_valid, _ = verify_password(password, locked_user.password_hash, settings)
    if not is_valid:
        raise ApiError(
            status_code=403,
            code="INVALID_PASSWORD_CONFIRMATION",
            message="Password confirmation did not match your account password.",
        )

    acquire_user_state_lock(db, user_id)
    username = locked_user.username

    # Collect document binaries before DB deletion so physical files & retries stay coordinated
    from app.evaluation.isolation import cleanup_owner_evaluation_principals

    owned_files = list(
        db.execute(
            select(Document.id, Document.storage_uri).where(Document.user_id == user_id)
        ).all()
    )
    eval_principal_files = cleanup_owner_evaluation_principals(
        db, owner_user_id=user_id, settings=settings
    )
    owned_files.extend(eval_principal_files)

    # Immediately deactivate and revoke all sessions before child teardown.
    locked_user.is_active = False
    db.flush()

    db.execute(delete(EvaluationLabel).where(EvaluationLabel.user_id == user_id))
    db.execute(delete(CaseRun).where(CaseRun.user_id == user_id))
    db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.user_id == user_id))
    db.execute(delete(StateEvent).where(StateEvent.user_id == user_id))
    db.execute(delete(StateKeyBarrier).where(StateKeyBarrier.user_id == user_id))
    db.execute(update(StateItem).where(StateItem.user_id == user_id).values(superseded_by_id=None))
    db.execute(delete(StateItem).where(StateItem.user_id == user_id))
    db.execute(delete(Message).where(Message.user_id == user_id))
    db.execute(delete(RunEvent).where(RunEvent.user_id == user_id))
    db.execute(delete(ModelCall).where(ModelCall.user_id == user_id))
    db.execute(delete(Job).where(Job.user_id == user_id))
    db.execute(delete(Run).where(Run.user_id == user_id))
    db.execute(delete(Task).where(Task.user_id == user_id))
    db.execute(delete(Conversation).where(Conversation.user_id == user_id))
    db.execute(delete(DocumentChunk).where(DocumentChunk.user_id == user_id))
    db.execute(delete(Document).where(Document.user_id == user_id))
    db.execute(delete(Experiment).where(Experiment.user_id == user_id))
    db.execute(delete(InferenceLease).where(InferenceLease.user_id == user_id))
    db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.user_id == user_id))
    db.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
    db.execute(delete(User).where(User.id == user_id))
    db.commit()

    had_cleanup_record = False
    for doc_id, storage_uri in owned_files:
        ok, _ = unlink_file_or_record_cleanup(
            db,
            storage_uri=storage_uri,
            user_id=None,
            document_id=doc_id,
            settings=settings,
        )
        if not ok:
            had_cleanup_record = True
    if had_cleanup_record:
        db.commit()

    try:
        user_upload_dir = settings.resolved_document_storage_root / str(user_id)
        if user_upload_dir.is_dir() and not any(user_upload_dir.iterdir()):
            user_upload_dir.rmdir()
    except OSError:
        pass

    reset_rate_limit(db, bucket_key=f"login:acct:{username.lower()}")
    return DeleteAccountSummary(deleted_user_id=user_id, deleted_username=username)
