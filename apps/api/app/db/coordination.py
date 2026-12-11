"""Database-backed concurrency, locking, revision, and idempotency primitives.

All coordination uses PostgreSQL locks and unique constraints so multiple backend
worker processes coordinate safely without in-memory single-process state.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Conversation, IdempotencyRecord, Message, StateEvent, StateItem


class PersistenceError(Exception):
    """Base error for persistence and concurrency coordination."""


class OptimisticConflictError(PersistenceError):
    """Raised when a state update observes a stale revision."""


class IdempotencyConflictError(PersistenceError):
    """Raised when an idempotency key is reused with a different request payload."""


class IdempotencyInProgressError(PersistenceError):
    """Raised when an identical idempotent request is currently executing."""


class IdempotencyRetryExhaustedError(PersistenceError):
    """Raised when a failed idempotent operation exceeds max retry attempts."""


class CrossOwnerReferenceError(PersistenceError):
    """Raised when a requested parent entity does not exist for the given user."""


def compute_request_hash(payload: Any) -> str:
    """Return deterministic SHA-256 hex digest of a JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def acquire_user_state_lock(session: Session, user_id: uuid.UUID) -> None:
    """Acquire a transaction-scoped PostgreSQL advisory lock for per-user state ordering.

    Uses two signed 32-bit integers derived from the user UUID so locking works across
    multiple backend processes and releases automatically on commit or rollback.
    """
    raw = user_id.bytes
    key_hi = int.from_bytes(raw[:4], byteorder="big", signed=True)
    key_lo = int.from_bytes(raw[4:8], byteorder="big", signed=True)
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key_hi, :key_lo)"),
        {"key_hi": key_hi, "key_lo": key_lo},
    )


def append_conversation_message(
    session: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    run_id: uuid.UUID | None = None,
    status: str = "completed",
) -> Message:
    """Append a message with gap-free concurrent ordering inside the active transaction."""
    locked_conv = session.execute(
        select(Conversation.id)
        .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        .with_for_update()
    ).scalar_one_or_none()

    if locked_conv is None:
        raise CrossOwnerReferenceError(
            "Conversation does not exist for the specified owner."
        )

    max_seq = session.execute(
        select(func.coalesce(func.max(Message.sequence_num), 0)).where(
            Message.conversation_id == conversation_id
        )
    ).scalar_one()

    message = Message(
        user_id=user_id,
        conversation_id=conversation_id,
        run_id=run_id,
        role=role,
        content=content,
        sequence_num=int(max_seq) + 1,
        status=status,
    )
    session.add(message)
    session.flush()
    return message


def create_state_item_atomic(
    session: Session,
    *,
    user_id: uuid.UUID,
    field_key: str,
    value_json: Any,
    scope: str,
    origin: str,
    reason: str,
    conversation_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    source_message_id: uuid.UUID | None = None,
    confidence: float | None = 1.0,
    priority: int = 50,
    run_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> tuple[StateItem, StateEvent]:
    """Atomically insert a StateItem (revision 1) and its initial StateEvent."""
    acquire_user_state_lock(session, user_id)

    item = StateItem(
        user_id=user_id,
        field_key=field_key,
        value_json=value_json,
        scope=scope,
        conversation_id=conversation_id,
        task_id=task_id,
        turn_id=turn_id,
        origin=origin,
        source_message_id=source_message_id,
        confidence=confidence,
        priority=priority,
        active_status="active",
        revision=1,
    )
    session.add(item)
    session.flush()

    event_source = origin if origin in {"explicit", "inferred", "manual"} else "system"
    event = StateEvent(
        user_id=user_id,
        state_item_id=item.id,
        old_value_json=None,
        new_value_json=value_json,
        operation="create",
        reason=reason,
        source=event_source,
        run_id=run_id,
        request_id=request_id,
    )
    session.add(event)
    session.flush()
    return item, event


def update_state_item_atomic(
    session: Session,
    *,
    user_id: uuid.UUID,
    state_item_id: uuid.UUID,
    expected_revision: int,
    new_value_json: Any,
    reason: str,
    source: str = "manual",
    operation: str = "update",
    active_status: str | None = None,
    run_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> tuple[StateItem, StateEvent]:
    """Atomically update a StateItem with optimistic revision check and audit StateEvent."""
    acquire_user_state_lock(session, user_id)

    current = session.execute(
        select(StateItem)
        .where(StateItem.id == state_item_id, StateItem.user_id == user_id)
        .with_for_update()
    ).scalar_one_or_none()

    if current is None:
        raise CrossOwnerReferenceError("State item does not exist for the specified owner.")

    if current.revision != expected_revision:
        raise OptimisticConflictError(
            f"Revision conflict for state item {state_item_id}: "
            f"expected {expected_revision}, found {current.revision}."
        )

    old_value = current.value_json
    next_status = active_status if active_status is not None else current.active_status

    updated = session.execute(
        update(StateItem)
        .where(
            StateItem.id == state_item_id,
            StateItem.user_id == user_id,
            StateItem.revision == expected_revision,
        )
        .values(
            value_json=new_value_json,
            active_status=next_status,
            revision=expected_revision + 1,
        )
        .returning(StateItem)
    ).scalar_one_or_none()

    if updated is None:
        raise OptimisticConflictError(
            f"Concurrent revision update detected for state item {state_item_id}."
        )

    event = StateEvent(
        user_id=user_id,
        state_item_id=updated.id,
        old_value_json=old_value,
        new_value_json=new_value_json,
        operation=operation,
        reason=reason,
        source=source,
        run_id=run_id,
        request_id=request_id,
    )
    session.add(event)
    session.flush()
    return updated, event


@dataclass(frozen=True)
class IdempotencyClaim:
    """Outcome of claiming an idempotency key for an owner/operation."""

    record: IdempotencyRecord
    replayed: bool


def begin_idempotent_operation(
    session: Session,
    *,
    user_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    payload: Any,
    max_failed_retries: int = 3,
) -> IdempotencyClaim:
    """Claim or replay an idempotent operation inside a short database transaction.

    Retry policy:
    - Same key + same payload + completed -> returns existing record (`replayed=True`).
    - Same key + same payload + in_progress -> raises `IdempotencyInProgressError`.
    - Same key + different payload -> raises `IdempotencyConflictError`.
    - Same key + same payload + failed -> allows retry up to `max_failed_retries`.
    """
    req_hash = compute_request_hash(payload)

    def _inspect_existing(rec: IdempotencyRecord) -> IdempotencyClaim:
        if rec.request_hash != req_hash:
            raise IdempotencyConflictError(
                f"Idempotency key '{idempotency_key}' already used with different request payload."
            )
        if rec.status == "completed":
            return IdempotencyClaim(record=rec, replayed=True)
        if rec.status == "in_progress":
            raise IdempotencyInProgressError(
                f"Operation '{operation}' with key '{idempotency_key}' is currently in progress."
            )
        # Failed previous attempt: enforce bounded retry policy
        if rec.attempt_count >= max_failed_retries:
            raise IdempotencyRetryExhaustedError(
                f"Maximum retries ({max_failed_retries}) exhausted for key '{idempotency_key}'."
            )
        rec.status = "in_progress"
        rec.attempt_count += 1
        rec.last_error = None
        session.flush()
        return IdempotencyClaim(record=rec, replayed=False)

    existing = session.execute(
        select(IdempotencyRecord)
        .where(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
        .with_for_update()
    ).scalar_one_or_none()

    if existing is not None:
        return _inspect_existing(existing)

    record = IdempotencyRecord(
        user_id=user_id,
        operation=operation,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
        status="in_progress",
        attempt_count=1,
    )
    try:
        with session.begin_nested():
            session.add(record)
            session.flush()
        return IdempotencyClaim(record=record, replayed=False)
    except IntegrityError:
        # Concurrent racer inserted the row between SELECT and INSERT
        raced = session.execute(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
            .with_for_update()
        ).scalar_one()
        return _inspect_existing(raced)


def complete_idempotent_operation(
    session: Session,
    record: IdempotencyRecord,
    *,
    status_code: int,
    response_payload: dict[str, Any],
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
) -> IdempotencyRecord:
    """Mark an in-progress idempotency record as completed."""
    record.status = "completed"
    record.response_status_code = status_code
    record.response_payload = response_payload
    record.resource_type = resource_type
    record.resource_id = resource_id
    record.last_error = None
    session.flush()
    return record


def fail_idempotent_operation(
    session: Session,
    record: IdempotencyRecord,
    *,
    error_message: str,
) -> IdempotencyRecord:
    """Mark an idempotency record as failed so eligible retries may re-attempt it."""
    record.status = "failed"
    record.last_error = error_message
    session.flush()
    return record
