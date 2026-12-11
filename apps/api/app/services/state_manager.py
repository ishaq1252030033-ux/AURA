"""Deterministic Module 5 state manager, tier precedence, barriers, and task/turn lifecycle."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, desc, func, select, update
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.coordination import acquire_user_state_lock
from app.db.models import Message, Run, StateEvent, StateItem, StateKeyBarrier, Task, User
from app.schemas.state import (
    VALID_STATE_FIELD_KEYS,
    EffectiveFieldValue,
    OverriddenPersistentSummary,
    StateEventResponse,
    StateEventsPageResponse,
    StateFieldKey,
    StateItemResponse,
    StateOrigin,
    StateOverviewResponse,
    StateScope,
    TaskResponse,
    derive_server_priority,
    normalize_and_validate_state_value,
)
from app.services.ownership import (
    get_user_conversation_or_404,
    get_user_message_or_404,
    get_user_run_or_404,
    get_user_state_item_or_404,
    get_user_task_or_404,
)

# ---------------------------------------------------------------------------
# Internal batch update & outcome contracts (never exposed as arbitrary HTTP)
# ---------------------------------------------------------------------------


class StateUpdateCandidate(BaseModel):
    """Validated internal candidate submitted by extractor or deterministic manager."""

    model_config = ConfigDict(extra="forbid")

    field_key: StateFieldKey
    value: str = Field(..., min_length=1, max_length=280)
    scope: StateScope = "persistent"
    origin: StateOrigin = "explicit"
    conversation_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    source_message_id: uuid.UUID | None = None
    source_sequence_num: int | None = Field(default=None, ge=1)
    source_created_at: datetime | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str = Field(..., min_length=2, max_length=280)
    expected_memory_generation: int | None = Field(default=None, ge=1)
    expected_key_generation: int | None = Field(default=None, ge=1)
    expiry: datetime | None = None

    @model_validator(mode="after")
    def validate_candidate(self) -> "StateUpdateCandidate":
        self.value = normalize_and_validate_state_value(self.field_key, self.value)
        self.reason = " ".join(self.reason.strip().split())
        if len(self.reason) < 2:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_REASON",
                message="State update reason must be at least 2 characters.",
            )
        if self.scope == "task" and self.task_id is None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="task_id is required for task-scoped state updates.",
            )
        if self.scope == "turn" and self.turn_id is None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="turn_id is required for turn-scoped state updates.",
            )
        if self.scope == "persistent" and (self.task_id is not None or self.turn_id is not None):
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="task_id and turn_id must be null for persistent state updates.",
            )
        return self


class StateCandidateOutcome(BaseModel):
    """Per-candidate execution result recorded alongside immutable StateEvent."""

    field_key: StateFieldKey
    outcome: Literal["applied", "superseded", "ignored", "rejected"]
    reason_code: str
    reason: str
    state_item_id: uuid.UUID | None = None
    superseded_item_id: uuid.UUID | None = None
    event_id: uuid.UUID


class StateBatchResult(BaseModel):
    """Summary returned by `apply_state_update_batch`."""

    outcomes: list[StateCandidateOutcome]
    applied_count: int
    superseded_count: int
    ignored_count: int
    rejected_count: int


# ---------------------------------------------------------------------------
# Pure encoding, timestamp, and precedence helpers
# ---------------------------------------------------------------------------


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def extract_state_value(value_json: Any) -> str:
    """Decode stored JSONB value_json uniformly across dict or scalar payloads."""
    if isinstance(value_json, dict) and "value" in value_json:
        return str(value_json["value"])
    return str(value_json)


def encode_state_value(value: str) -> dict[str, str]:
    """Encode normalized string value as structured JSONB payload."""
    return {"value": value}


def _scope_tier_label(scope: str, origin: str) -> str:
    if origin in ("explicit", "manual"):
        if scope == "turn":
            return "turn explicit/manual override"
        if scope == "task":
            return "task explicit/manual override"
        return "persistent explicit/manual preference"
    return f"{scope} inferred preference"


def _resolution_sort_key(item: StateItem) -> tuple[int, int, int, int, datetime, datetime]:
    """Rank active eligible items deterministically: explicit/manual always > inferred."""
    is_explicit_or_manual = 1 if item.origin in ("explicit", "manual") else 0
    scope_rank = {"turn": 3, "task": 2, "persistent": 1}.get(item.scope, 0)
    seq = item.source_sequence_num or 0
    return (
        is_explicit_or_manual,
        item.priority,
        scope_rank,
        seq,
        item.updated_at,
        item.created_at,
    )


def _to_state_item_response(
    item: StateItem,
    *,
    effective_winner: EffectiveFieldValue | None = None,
) -> StateItemResponse:
    status_out = item.active_status
    overridden_by_value: str | None = None
    overridden_by_scope: StateScope | None = None
    if (
        item.active_status == "active"
        and effective_winner is not None
        and effective_winner.winning_item_id != item.id
    ):
        status_out = "overridden"
        overridden_by_value = effective_winner.value
        overridden_by_scope = effective_winner.scope

    return StateItemResponse(
        id=item.id,
        user_id=item.user_id,
        field_key=item.field_key,  # type: ignore[arg-type]
        value=extract_state_value(item.value_json),
        scope=item.scope,  # type: ignore[arg-type]
        conversation_id=item.conversation_id,
        task_id=item.task_id,
        turn_id=item.turn_id,
        origin=item.origin,  # type: ignore[arg-type]
        source_message_id=item.source_message_id,
        confidence=item.confidence,
        priority=item.priority,
        active_status=status_out,  # type: ignore[arg-type]
        expiry=item.expiry,
        revision=item.revision,
        memory_generation=item.memory_generation,
        key_generation=item.key_generation,
        source_sequence_num=item.source_sequence_num,
        change_reason=item.change_reason,
        superseded_by_id=item.superseded_by_id,
        overridden_by_value=overridden_by_value,
        overridden_by_scope=overridden_by_scope,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _to_state_event_response(ev: StateEvent) -> StateEventResponse:
    old_val = extract_state_value(ev.old_value_json) if ev.old_value_json is not None else None
    new_val = (
        extract_state_value(ev.new_value_json)
        if isinstance(ev.new_value_json, dict) and "value" in ev.new_value_json
        else ev.new_value_json
    )
    return StateEventResponse(
        id=ev.id,
        state_item_id=ev.state_item_id,
        field_key=ev.field_key,
        old_value=old_val,
        new_value=new_val,
        operation=ev.operation,
        outcome=ev.outcome,
        reason_code=ev.reason_code,
        reason=ev.reason,
        source=ev.source,
        memory_generation=ev.memory_generation,
        run_id=ev.run_id,
        request_id=ev.request_id,
        created_at=ev.created_at,
    )


def _scrub_field_from_payload(payload: Any, field_key: str) -> tuple[Any, bool]:
    """Surgically scrub copies of `field_key` inside Run JSONB payloads without touching other keys."""
    if isinstance(payload, dict):
        changed = False
        new_dict: dict[str, Any] = {}
        # Snapshot fields mapping `fields: {field_key: ...}` or top-level `{field_key: ...}`
        if payload.get("field_key") == field_key:
            return None, True
        for k, v in payload.items():
            if k == field_key:
                changed = True
                continue
            cleaned_v, child_changed = _scrub_field_from_payload(v, field_key)
            if child_changed:
                changed = True
            if cleaned_v is not None or k not in ("fields",):
                new_dict[k] = cleaned_v
        return new_dict, changed
    if isinstance(payload, list):
        changed = False
        new_list: list[Any] = []
        for elem in payload:
            cleaned_elem, child_changed = _scrub_field_from_payload(elem, field_key)
            if child_changed:
                changed = True
            if cleaned_elem is not None:
                new_list.append(cleaned_elem)
        return new_list, changed
    return payload, False


# ---------------------------------------------------------------------------
# Expiry & Task Lifecycle Helpers
# ---------------------------------------------------------------------------


def expire_scoped_items_in_tx(
    db: Session,
    *,
    user_id: uuid.UUID,
    now: datetime | None = None,
    request_id: str | None = None,
) -> int:
    """Expire overdue active state items and record immutable `'expire'` audit events."""
    current_now = _utc_now(now)
    user = db.get(User, user_id)
    mem_gen = user.memory_generation if user is not None else 1

    expired_items = list(
        db.execute(
            select(StateItem).where(
                StateItem.user_id == user_id,
                StateItem.active_status == "active",
                StateItem.expiry.is_not(None),
                StateItem.expiry <= current_now,
            )
        ).scalars()
    )
    if not expired_items:
        return 0

    for item in expired_items:
        old_json = item.value_json
        item.active_status = "expired"
        item.revision += 1
        item.updated_at = current_now
        db.add(
            StateEvent(
                user_id=user_id,
                state_item_id=item.id,
                field_key=item.field_key,
                old_value_json=old_json,
                new_value_json=None,
                operation="expire",
                outcome="expired",
                reason_code="TTL_EXPIRED",
                reason=f"{item.scope} preference for '{item.field_key}' reached expiry.",
                source="system",
                memory_generation=mem_gen,
                request_id=request_id,
                created_at=current_now,
            )
        )
    db.flush()
    return len(expired_items)


def expire_scoped_items(
    db: Session,
    *,
    user_id: uuid.UUID,
    now: datetime | None = None,
    request_id: str | None = None,
) -> int:
    """Public transactional wrapper for cleanup workers or timed expiry passes."""
    acquire_user_state_lock(db, user_id)
    count = expire_scoped_items_in_tx(db, user_id=user_id, now=now, request_id=request_id)
    db.commit()
    return count


def expire_turn_scoped_items_for_turn(
    db: Session,
    *,
    user_id: uuid.UUID,
    turn_id: uuid.UUID,
    now: datetime | None = None,
    request_id: str | None = None,
) -> int:
    """Expire active turn-scoped overrides cleanly when a turn completes."""
    current_now = _utc_now(now)
    acquire_user_state_lock(db, user_id)
    user = db.get(User, user_id)
    mem_gen = user.memory_generation if user is not None else 1

    turn_items = list(
        db.execute(
            select(StateItem).where(
                StateItem.user_id == user_id,
                StateItem.turn_id == turn_id,
                StateItem.scope == "turn",
                StateItem.active_status == "active",
            )
        ).scalars()
    )
    for item in turn_items:
        old_json = item.value_json
        item.active_status = "expired"
        item.expiry = current_now
        item.revision += 1
        item.updated_at = current_now
        db.add(
            StateEvent(
                user_id=user_id,
                state_item_id=item.id,
                field_key=item.field_key,
                old_value_json=old_json,
                new_value_json=None,
                operation="expire",
                outcome="expired",
                reason_code="TURN_ENDED_EXPIRED",
                reason=f"Turn override for '{item.field_key}' expired at end of turn.",
                source="system",
                memory_generation=mem_gen,
                request_id=request_id,
                created_at=current_now,
            )
        )
    db.commit()
    return len(turn_items)


def get_active_task_for_conversation(
    db: Session, *, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> Task | None:
    """Return the active task for an owned conversation, or None."""
    get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)
    return db.execute(
        select(Task).where(
            Task.user_id == user_id,
            Task.conversation_id == conversation_id,
            Task.status == "active",
        )
    ).scalar_one_or_none()


def list_conversation_tasks(
    db: Session, *, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> list[Task]:
    """List tasks for an owned conversation newest-first."""
    get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)
    return list(
        db.execute(
            select(Task)
            .where(Task.user_id == user_id, Task.conversation_id == conversation_id)
            .order_by(desc(Task.started_at), desc(Task.created_at))
        ).scalars()
    )


def start_task(
    db: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    goal: str,
    request_id: str | None = None,
    now: datetime | None = None,
) -> Task:
    """Create one active task inside an owned conversation, rejecting concurrent active tasks."""
    current_now = _utc_now(now)
    cleaned_goal = " ".join(goal.strip().split())
    if len(cleaned_goal) < 2 or len(cleaned_goal) > 500:
        raise ApiError(
            status_code=422,
            code="INVALID_TASK_GOAL",
            message="Task goal must be between 2 and 500 characters.",
        )

    acquire_user_state_lock(db, user_id)
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None or not user.is_active:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")
    get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)

    existing_active = db.execute(
        select(Task).where(
            Task.user_id == user_id,
            Task.conversation_id == conversation_id,
            Task.status == "active",
        )
    ).scalar_one_or_none()
    if existing_active is not None:
        raise ApiError(
            status_code=409,
            code="ACTIVE_TASK_EXISTS",
            message="An active task is already running in this conversation. End it before starting another.",
            details={"active_task_id": str(existing_active.id)},
        )

    task = Task(
        user_id=user_id,
        conversation_id=conversation_id,
        goal=cleaned_goal,
        status="active",
        started_at=current_now,
        created_at=current_now,
        updated_at=current_now,
    )
    db.add(task)
    db.flush()

    db.add(
        StateEvent(
            user_id=user_id,
            state_item_id=None,
            field_key=None,
            old_value_json=None,
            new_value_json={"task_id": str(task.id), "goal": cleaned_goal},
            operation="create",
            outcome="applied",
            reason_code="TASK_STARTED",
            reason=f"Started task: {cleaned_goal}",
            source="manual",
            memory_generation=user.memory_generation,
            request_id=request_id,
            created_at=current_now,
        )
    )
    db.commit()
    db.refresh(task)
    return task


def end_task(
    db: Session,
    *,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    next_status: Literal["completed", "expired"] = "completed",
    request_id: str | None = None,
    now: datetime | None = None,
) -> tuple[Task, int]:
    """Complete or expire an owned task and expire all its active task-scoped items."""
    current_now = _utc_now(now)
    acquire_user_state_lock(db, user_id)
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    mem_gen = user.memory_generation if user is not None else 1

    task = get_user_task_or_404(db, task_id=task_id, user_id=user_id)
    task_items = list(
        db.execute(
            select(StateItem).where(
                StateItem.user_id == user_id,
                StateItem.task_id == task.id,
                StateItem.scope == "task",
                StateItem.active_status == "active",
            )
        ).scalars()
    )

    was_active = task.status == "active"
    if was_active:
        task.status = next_status
        task.ended_at = current_now
        task.updated_at = current_now

    for item in task_items:
        old_json = item.value_json
        item.active_status = "expired"
        item.expiry = current_now
        item.revision += 1
        item.updated_at = current_now
        db.add(
            StateEvent(
                user_id=user_id,
                state_item_id=item.id,
                field_key=item.field_key,
                old_value_json=old_json,
                new_value_json=None,
                operation="expire",
                outcome="expired",
                reason_code="TASK_ENDED_EXPIRED",
                reason=f"Task-scoped preference '{item.field_key}' expired when task ended.",
                source="system",
                memory_generation=mem_gen,
                request_id=request_id,
                created_at=current_now,
            )
        )

    if was_active:
        db.add(
            StateEvent(
                user_id=user_id,
                state_item_id=None,
                field_key=None,
                old_value_json={"task_id": str(task.id), "goal": task.goal},
                new_value_json={"status": next_status},
                operation="complete_task",
                outcome="applied",
                reason_code="TASK_ENDED",
                reason=f"Ended task ({next_status}): {task.goal}",
                source="manual",
                memory_generation=mem_gen,
                request_id=request_id,
                created_at=current_now,
            )
        )

    db.commit()
    db.refresh(task)
    return task, len(task_items)


# ---------------------------------------------------------------------------
# Atomic Batch State Application & Barriers
# ---------------------------------------------------------------------------


def apply_state_update_batch(
    db: Session,
    *,
    user_id: uuid.UUID,
    candidates: list[StateUpdateCandidate | dict[str, Any]],
    run_id: uuid.UUID | None = None,
    request_id: str | None = None,
    now: datetime | None = None,
    conflict_resolution_mode: Literal["precedence", "flat_last_write_wins"] = "precedence",
) -> StateBatchResult:
    """Validate an entire batch all-or-nothing, enforce barriers & precedence, and apply atomically."""
    current_now = _utc_now(now)

    # 1. Validate EVERY candidate before touching the DB (partial bad payload => zero persistence)
    validated: list[StateUpdateCandidate] = [
        c if isinstance(c, StateUpdateCandidate) else StateUpdateCandidate.model_validate(c)
        for c in candidates
    ]

    acquire_user_state_lock(db, user_id)
    user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None or not user.is_active:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

    if run_id is not None:
        get_user_run_or_404(db, run_id=run_id, user_id=user_id)

    # 2. Validate ALL ownership & relational links up front (all-or-nothing)
    resolved_tasks: dict[uuid.UUID, Task] = {}
    resolved_messages: dict[uuid.UUID, Message] = {}
    resolved_turns: dict[uuid.UUID, Message] = {}

    for cand in validated:
        if cand.conversation_id is not None:
            get_user_conversation_or_404(db, conversation_id=cand.conversation_id, user_id=user_id)
        if cand.task_id is not None:
            task = resolved_tasks.get(cand.task_id)
            if task is None:
                task = get_user_task_or_404(db, task_id=cand.task_id, user_id=user_id)
                resolved_tasks[cand.task_id] = task
            if cand.conversation_id is not None and task.conversation_id != cand.conversation_id:
                raise ApiError(
                    status_code=422,
                    code="INVALID_SCOPE_REFERENCE",
                    message="Task does not belong to the specified conversation.",
                )
        if cand.turn_id is not None:
            turn_msg = resolved_turns.get(cand.turn_id)
            if turn_msg is None:
                turn_msg = get_user_message_or_404(db, message_id=cand.turn_id, user_id=user_id)
                resolved_turns[cand.turn_id] = turn_msg
            if cand.conversation_id is not None and turn_msg.conversation_id != cand.conversation_id:
                raise ApiError(
                    status_code=422,
                    code="INVALID_SCOPE_REFERENCE",
                    message="Turn message does not belong to the specified conversation.",
                )
        if cand.source_message_id is not None:
            src_msg = resolved_messages.get(cand.source_message_id)
            if src_msg is None:
                src_msg = get_user_message_or_404(
                    db, message_id=cand.source_message_id, user_id=user_id
                )
                resolved_messages[cand.source_message_id] = src_msg

    # Clean up overdue expirations first so partial unique slots are accurate
    expire_scoped_items_in_tx(db, user_id=user_id, now=current_now, request_id=request_id)

    outcomes: list[StateCandidateOutcome] = []
    applied_count = 0
    superseded_count = 0
    ignored_count = 0
    rejected_count = 0

    for cand in validated:
        conv_id = cand.conversation_id
        task_obj = resolved_tasks.get(cand.task_id) if cand.task_id else None
        turn_obj = resolved_turns.get(cand.turn_id) if cand.turn_id else None
        src_msg = resolved_messages.get(cand.source_message_id) if cand.source_message_id else None

        if conv_id is None and task_obj is not None:
            conv_id = task_obj.conversation_id
        if conv_id is None and turn_obj is not None:
            conv_id = turn_obj.conversation_id
        if conv_id is None and src_msg is not None:
            conv_id = src_msg.conversation_id

        barrier = db.execute(
            select(StateKeyBarrier).where(
                StateKeyBarrier.user_id == user_id,
                StateKeyBarrier.field_key == cand.field_key,
            )
        ).scalar_one_or_none()
        current_key_gen = barrier.key_generation if barrier is not None else 1

        def _record_non_write(
            *,
            operation: Literal["ignore", "reject"],
            outcome_val: Literal["ignored", "rejected"],
            reason_code: str,
            reason_text: str,
            state_item_id: uuid.UUID | None = None,
        ) -> StateCandidateOutcome:
            nonlocal ignored_count, rejected_count
            if outcome_val == "ignored":
                ignored_count += 1
            else:
                rejected_count += 1
            ev = StateEvent(
                user_id=user_id,
                state_item_id=state_item_id,
                field_key=cand.field_key,
                old_value_json=None,
                new_value_json=None,
                operation=operation,
                outcome=outcome_val,
                reason_code=reason_code,
                reason=reason_text,
                source=cand.origin,
                memory_generation=user.memory_generation,
                run_id=run_id,
                request_id=request_id,
                created_at=current_now,
            )
            db.add(ev)
            db.flush()
            return StateCandidateOutcome(
                field_key=cand.field_key,
                outcome=outcome_val,
                reason_code=reason_code,
                reason=reason_text,
                state_item_id=state_item_id,
                event_id=ev.id,
            )

        # Generation & key forgetting barrier checks
        if (
            cand.expected_memory_generation is not None
            and cand.expected_memory_generation != user.memory_generation
        ):
            outcomes.append(
                _record_non_write(
                    operation="reject",
                    outcome_val="rejected",
                    reason_code="REJECTED_STALE_MEMORY_GENERATION",
                    reason_text=(
                        f"Rejected '{cand.field_key}': candidate generation {cand.expected_memory_generation} "
                        f"precedes active generation {user.memory_generation}."
                    ),
                )
            )
            continue

        if (
            cand.expected_key_generation is not None
            and cand.expected_key_generation != current_key_gen
        ):
            outcomes.append(
                _record_non_write(
                    operation="reject",
                    outcome_val="rejected",
                    reason_code="REJECTED_KEY_FORGOTTEN_BARRIER",
                    reason_text=(
                        f"Rejected '{cand.field_key}': key generation {cand.expected_key_generation} "
                        f"was invalidated by forgetting barrier {current_key_gen}."
                    ),
                )
            )
            continue

        src_timestamp = cand.source_created_at or (src_msg.created_at if src_msg is not None else None)
        if cand.origin != "manual" and barrier is not None and src_timestamp is not None:
            if _utc_now(src_timestamp) <= _utc_now(barrier.forgotten_at):
                outcomes.append(
                    _record_non_write(
                        operation="reject",
                        outcome_val="rejected",
                        reason_code="REJECTED_KEY_FORGOTTEN_BARRIER",
                        reason_text=(
                            f"Rejected '{cand.field_key}': source predates key forget barrier."
                        ),
                    )
                )
                continue

        # Capture / retention toggles & cleared-transcript barriers for automatic updates
        if cand.origin in ("explicit", "inferred"):
            if not user.memory_retention_enabled:
                outcomes.append(
                    _record_non_write(
                        operation="reject",
                        outcome_val="rejected",
                        reason_code="REJECTED_MEMORY_RETENTION_DISABLED",
                        reason_text=(
                            f"Rejected automatic update for '{cand.field_key}': memory retention is disabled."
                        ),
                    )
                )
                continue
            if not user.state_capture_enabled:
                outcomes.append(
                    _record_non_write(
                        operation="reject",
                        outcome_val="rejected",
                        reason_code="REJECTED_STATE_CAPTURE_DISABLED",
                        reason_text=(
                            f"Rejected automatic update for '{cand.field_key}': state capture is disabled."
                        ),
                    )
                )
                continue
            if src_msg is not None and not src_msg.state_extraction_eligible:
                outcomes.append(
                    _record_non_write(
                        operation="reject",
                        outcome_val="rejected",
                        reason_code="REJECTED_INELIGIBLE_SOURCE",
                        reason_text=(
                            f"Rejected '{cand.field_key}': source message is marked ineligible for state extraction."
                        ),
                    )
                )
                continue
            if user.preferences_cleared_at is not None and src_timestamp is not None:
                if _utc_now(src_timestamp) <= _utc_now(user.preferences_cleared_at):
                    outcomes.append(
                        _record_non_write(
                            operation="reject",
                            outcome_val="rejected",
                            reason_code="REJECTED_PREFERENCES_CLEARED_BARRIER",
                            reason_text=(
                                f"Rejected '{cand.field_key}': source predates account preference erasure."
                            ),
                        )
                    )
                    continue

        if task_obj is not None and task_obj.status != "active":
            if cand.origin == "manual":
                raise ApiError(
                    status_code=409,
                    code="TASK_NOT_ACTIVE",
                    message="Cannot add or modify preferences on a completed or expired task.",
                )
            outcomes.append(
                _record_non_write(
                    operation="reject",
                    outcome_val="rejected",
                    reason_code="REJECTED_TASK_NOT_ACTIVE",
                    reason_text=f"Rejected '{cand.field_key}': target task is '{task_obj.status}'.",
                )
            )
            continue

        # Determine storage scope/task/turn (ablation flat_last_write_wins flattens to persistent LWW)
        eff_scope: Literal["persistent", "task", "turn"] = (
            "persistent" if conflict_resolution_mode == "flat_last_write_wins" else cand.scope
        )
        eff_task_id = None if eff_scope != "task" else cand.task_id
        eff_turn_id = None if eff_scope != "turn" else cand.turn_id

        # Lookup current active item in same bucket
        bucket_stmt = select(StateItem).where(
            StateItem.user_id == user_id,
            StateItem.field_key == cand.field_key,
            StateItem.scope == eff_scope,
            StateItem.active_status == "active",
        )
        if eff_scope == "task":
            bucket_stmt = bucket_stmt.where(StateItem.task_id == eff_task_id)
        elif eff_scope == "turn":
            bucket_stmt = bucket_stmt.where(StateItem.turn_id == eff_turn_id)

        existing = db.execute(bucket_stmt).scalar_one_or_none()

        # Explicit / manual always blocks inferred in precedence mode (skipped in flat LWW ablation)
        if conflict_resolution_mode != "flat_last_write_wins" and cand.origin == "inferred":
            if existing is not None and existing.origin in ("explicit", "manual"):
                outcomes.append(
                    _record_non_write(
                        operation="ignore",
                        outcome_val="ignored",
                        reason_code="IGNORED_LOWER_PRECEDENCE_THAN_EXPLICIT",
                        reason_text=(
                            f"Ignored inferred '{cand.field_key}={cand.value}': active {existing.origin} value takes precedence."
                        ),
                        state_item_id=existing.id,
                    )
                )
                continue

        # Trusted source order & concurrent-manual-edit guard for non-manual same-bucket arrivals
        incoming_seq = (
            cand.source_sequence_num
            if cand.source_sequence_num is not None
            else (src_msg.sequence_num if src_msg is not None else None)
        )
        if cand.origin != "manual" and existing is not None:
            if existing.origin == "manual":
                if src_timestamp is None or _utc_now(src_timestamp) <= _utc_now(existing.updated_at):
                    outcomes.append(
                        _record_non_write(
                            operation="ignore",
                            outcome_val="ignored",
                            reason_code="IGNORED_CONCURRENT_MANUAL_EDIT",
                            reason_text=(
                                f"Ignored extraction for '{cand.field_key}': manual edit remains authoritative."
                            ),
                            state_item_id=existing.id,
                        )
                    )
                    continue

            same_conv = (
                conv_id is not None
                and existing.conversation_id is not None
                and conv_id == existing.conversation_id
            )
            if (
                same_conv
                and incoming_seq is not None
                and existing.source_sequence_num is not None
                and incoming_seq < existing.source_sequence_num
            ):
                outcomes.append(
                    _record_non_write(
                        operation="ignore",
                        outcome_val="ignored",
                        reason_code="IGNORED_OLDER_SOURCE_ORDER",
                        reason_text=(
                            f"Ignored out-of-order '{cand.field_key}': sequence {incoming_seq} "
                            f"is older than active sequence {existing.source_sequence_num}."
                        ),
                        state_item_id=existing.id,
                    )
                )
                continue

            existing_src_msg = (
                db.get(Message, existing.source_message_id)
                if existing.source_message_id is not None
                else None
            )
            existing_trusted_ts = (
                existing_src_msg.created_at
                if (existing.origin != "manual" and existing_src_msg is not None)
                else existing.created_at
            )
            if (
                src_timestamp is not None
                and existing.origin != "manual"
                and _utc_now(src_timestamp) < _utc_now(existing_trusted_ts)
                and not (
                    same_conv
                    and incoming_seq is not None
                    and existing.source_sequence_num is not None
                    and incoming_seq > existing.source_sequence_num
                )
            ):
                outcomes.append(
                    _record_non_write(
                        operation="ignore",
                        outcome_val="ignored",
                        reason_code="IGNORED_OLDER_SOURCE_ORDER",
                        reason_text=(
                            f"Ignored older candidate for '{cand.field_key}' relative to active state item."
                        ),
                        state_item_id=existing.id,
                    )
                )
                continue

        # Avoid noisy churn when exact same value & origin/expiry already active
        if (
            existing is not None
            and extract_state_value(existing.value_json) == cand.value
            and existing.origin == cand.origin
            and existing.expiry == cand.expiry
        ):
            outcomes.append(
                _record_non_write(
                    operation="ignore",
                    outcome_val="ignored",
                    reason_code="IGNORED_UNCHANGED_VALUE",
                    reason_text=f"'{cand.field_key}' is already set to '{cand.value}'.",
                    state_item_id=existing.id,
                )
            )
            continue

        priority = (
            100
            if conflict_resolution_mode == "flat_last_write_wins"
            else derive_server_priority(scope=eff_scope, origin=cand.origin)
        )
        old_val_json: Any | None = None
        superseded_id: uuid.UUID | None = None
        if existing is not None:
            old_val_json = existing.value_json
            superseded_id = existing.id
            existing.active_status = "superseded"
            existing.updated_at = current_now
            db.flush()

        new_item = StateItem(
            user_id=user_id,
            field_key=cand.field_key,
            value_json=encode_state_value(cand.value),
            scope=eff_scope,
            conversation_id=conv_id,
            task_id=eff_task_id,
            turn_id=eff_turn_id,
            origin=cand.origin,
            source_message_id=cand.source_message_id,
            confidence=None if cand.origin == "manual" else cand.confidence,
            priority=priority,
            active_status="active",
            expiry=_utc_now(cand.expiry) if cand.expiry is not None else None,
            revision=1,
            memory_generation=user.memory_generation,
            key_generation=current_key_gen,
            source_sequence_num=incoming_seq,
            change_reason=cand.reason,
            created_at=current_now,
            updated_at=current_now,
        )
        db.add(new_item)
        db.flush()

        if existing is not None:
            existing.superseded_by_id = new_item.id
            op = "supersede"
            outcome_val: Literal["applied", "superseded"] = "superseded"
            reason_code = "SUPERSEDED_EXISTING_ITEM"
            superseded_count += 1
        else:
            op = "create"
            outcome_val = "applied"
            reason_code = "CREATED_STATE_ITEM"
            applied_count += 1

        ev = StateEvent(
            user_id=user_id,
            state_item_id=new_item.id,
            field_key=cand.field_key,
            old_value_json=old_val_json,
            new_value_json=new_item.value_json,
            operation=op,
            outcome=outcome_val,
            reason_code=reason_code,
            reason=cand.reason,
            source=cand.origin,
            memory_generation=user.memory_generation,
            run_id=run_id,
            request_id=request_id,
            created_at=current_now,
        )
        db.add(ev)
        db.flush()

        outcomes.append(
            StateCandidateOutcome(
                field_key=cand.field_key,
                outcome=outcome_val,
                reason_code=reason_code,
                reason=cand.reason,
                state_item_id=new_item.id,
                superseded_item_id=superseded_id,
                event_id=ev.id,
            )
        )

    db.commit()
    return StateBatchResult(
        outcomes=outcomes,
        applied_count=applied_count,
        superseded_count=superseded_count,
        ignored_count=ignored_count,
        rejected_count=rejected_count,
    )


# ---------------------------------------------------------------------------
# Manual Controls (Create, Edit with 409 Revision Check, Forget)
# ---------------------------------------------------------------------------


def create_or_update_manual_preference(
    db: Session,
    *,
    user_id: uuid.UUID,
    field_key: StateFieldKey,
    value: str,
    scope: StateScope = "persistent",
    conversation_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    change_reason: str = "Manual preference added via AURA Inspector.",
    expiry: datetime | None = None,
    request_id: str | None = None,
    now: datetime | None = None,
) -> StateItemResponse:
    """Create or manually supersede a preference via deterministic `origin='manual'` path."""
    candidate = StateUpdateCandidate(
        field_key=field_key,
        value=value,
        scope=scope,
        origin="manual",
        conversation_id=conversation_id,
        task_id=task_id,
        turn_id=turn_id,
        confidence=None,
        reason=change_reason,
        expiry=expiry,
    )
    result = apply_state_update_batch(
        db,
        user_id=user_id,
        candidates=[candidate],
        request_id=request_id,
        now=now,
    )
    outcome = result.outcomes[0]
    if outcome.state_item_id is None:
        raise ApiError(
            status_code=409,
            code=outcome.reason_code,
            message=outcome.reason,
        )
    item = get_user_state_item_or_404(db, state_item_id=outcome.state_item_id, user_id=user_id)
    return _to_state_item_response(item)


def edit_state_item(
    db: Session,
    *,
    user_id: uuid.UUID,
    state_item_id: uuid.UUID,
    expected_revision: int,
    value: str | None = None,
    scope: StateScope | None = None,
    conversation_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    change_reason: str = "Manual preference edited via AURA Inspector.",
    request_id: str | None = None,
    now: datetime | None = None,
) -> StateItemResponse:
    """Optimistic-revision-checked edit of an active StateItem's value and/or scope."""
    current_now = _utc_now(now)
    cleaned_reason = " ".join(change_reason.strip().split())
    if len(cleaned_reason) < 2:
        raise ApiError(
            status_code=422,
            code="INVALID_STATE_REASON",
            message="change_reason must be at least 2 characters.",
        )

    acquire_user_state_lock(db, user_id)
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None or not user.is_active:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

    item = get_user_state_item_or_404(db, state_item_id=state_item_id, user_id=user_id)

    # Check read-time expiry before allowing edits
    if item.active_status == "active" and item.expiry is not None and _utc_now(item.expiry) <= current_now:
        expire_scoped_items_in_tx(db, user_id=user_id, now=current_now, request_id=request_id)
        db.commit()
        raise ApiError(
            status_code=409,
            code="STATE_ITEM_EXPIRED",
            message="This preference has expired and can no longer be edited.",
        )

    if item.active_status != "active":
        raise ApiError(
            status_code=409,
            code="STATE_ITEM_NOT_ACTIVE",
            message=f"Preference in status '{item.active_status}' cannot be edited.",
        )

    if item.revision != expected_revision:
        raise ApiError(
            status_code=409,
            code="REVISION_CONFLICT",
            message="This preference was modified elsewhere. Reload latest before saving.",
            details={
                "state_item_id": str(item.id),
                "expected_revision": expected_revision,
                "current_revision": item.revision,
            },
        )

    new_value = (
        normalize_and_validate_state_value(item.field_key, value)
        if value is not None
        else extract_state_value(item.value_json)
    )
    new_scope: StateScope = scope or item.scope  # type: ignore[assignment]

    new_conv_id = conversation_id if conversation_id is not None else item.conversation_id
    new_task_id: uuid.UUID | None = None
    new_turn_id: uuid.UUID | None = None

    if new_scope == "persistent":
        if task_id is not None or turn_id is not None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="task_id and turn_id must be omitted when scope is 'persistent'.",
            )
    elif new_scope == "task":
        new_task_id = task_id or item.task_id
        if new_task_id is None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="task_id is required when changing scope to 'task'.",
            )
        task = get_user_task_or_404(db, task_id=new_task_id, user_id=user_id)
        if task.status != "active":
            raise ApiError(
                status_code=409,
                code="TASK_NOT_ACTIVE",
                message="Cannot assign preference to an ended task.",
            )
        new_conv_id = task.conversation_id
    else:
        new_turn_id = turn_id or item.turn_id
        if new_turn_id is None:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="turn_id is required when changing scope to 'turn'.",
            )
        turn_msg = get_user_message_or_404(db, message_id=new_turn_id, user_id=user_id)
        new_conv_id = turn_msg.conversation_id

    if new_conv_id is not None:
        get_user_conversation_or_404(db, conversation_id=new_conv_id, user_id=user_id)

    bucket_changed = (
        new_scope != item.scope
        or new_task_id != item.task_id
        or new_turn_id != item.turn_id
    )
    if bucket_changed:
        # Supersede any existing active item in the destination bucket to respect unique index
        dest_stmt = select(StateItem).where(
            StateItem.user_id == user_id,
            StateItem.field_key == item.field_key,
            StateItem.scope == new_scope,
            StateItem.active_status == "active",
            StateItem.id != item.id,
        )
        if new_scope == "task":
            dest_stmt = dest_stmt.where(StateItem.task_id == new_task_id)
        elif new_scope == "turn":
            dest_stmt = dest_stmt.where(StateItem.turn_id == new_turn_id)
        dest_existing = db.execute(dest_stmt).scalar_one_or_none()
        if dest_existing is not None:
            dest_existing.active_status = "superseded"
            dest_existing.superseded_by_id = item.id
            dest_existing.updated_at = current_now
            db.flush()

    old_val_json = item.value_json
    item.value_json = encode_state_value(new_value)
    item.scope = new_scope
    item.conversation_id = new_conv_id
    item.task_id = new_task_id
    item.turn_id = new_turn_id
    item.origin = "manual"
    item.confidence = None
    item.priority = derive_server_priority(scope=new_scope, origin="manual")
    item.revision = expected_revision + 1
    item.change_reason = cleaned_reason
    item.updated_at = current_now
    db.flush()

    db.add(
        StateEvent(
            user_id=user_id,
            state_item_id=item.id,
            field_key=item.field_key,
            old_value_json=old_val_json,
            new_value_json=item.value_json,
            operation="update",
            outcome="applied",
            reason_code="MANUAL_EDIT",
            reason=cleaned_reason,
            source="manual",
            memory_generation=user.memory_generation,
            request_id=request_id,
            created_at=current_now,
        )
    )
    db.commit()
    db.refresh(item)
    return _to_state_item_response(item)


def forget_preference(
    db: Session,
    *,
    user_id: uuid.UUID,
    field_key: str | None = None,
    state_item_id: uuid.UUID | None = None,
    expected_revision: int | None = None,
    request_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Forget one preference key, bump per-key barrier, scrub Run snapshots, keep transcripts/S4 intact."""
    current_now = _utc_now(now)
    acquire_user_state_lock(db, user_id)
    user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    if user is None or not user.is_active:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

    resolved_key: str
    if state_item_id is not None:
        item = get_user_state_item_or_404(db, state_item_id=state_item_id, user_id=user_id)
        if expected_revision is not None and item.revision != expected_revision:
            raise ApiError(
                status_code=409,
                code="REVISION_CONFLICT",
                message="This preference was updated elsewhere. Reload latest before forgetting.",
                details={
                    "state_item_id": str(item.id),
                    "expected_revision": expected_revision,
                    "current_revision": item.revision,
                },
            )
        resolved_key = item.field_key
    else:
        if field_key not in VALID_STATE_FIELD_KEYS:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_FIELD",
                message=f"Unsupported state field '{field_key}'.",
            )
        resolved_key = field_key

    # Increment per-key barrier so delayed pre-forget extractions are blocked
    barrier = db.execute(
        select(StateKeyBarrier)
        .where(StateKeyBarrier.user_id == user_id, StateKeyBarrier.field_key == resolved_key)
        .with_for_update()
    ).scalar_one_or_none()
    if barrier is None:
        barrier = StateKeyBarrier(
            user_id=user_id,
            field_key=resolved_key,
            key_generation=2,
            forgotten_at=current_now,
            updated_at=current_now,
        )
        db.add(barrier)
    else:
        barrier.key_generation += 1
        barrier.forgotten_at = current_now
        barrier.updated_at = current_now
    db.flush()

    # Unlink self-referential FKs then delete all StateItem rows for (user_id, resolved_key)
    db.execute(
        update(StateItem)
        .where(StateItem.user_id == user_id, StateItem.field_key == resolved_key)
        .values(superseded_by_id=None)
    )
    db.flush()

    del_result = db.execute(
        delete(StateItem).where(
            StateItem.user_id == user_id,
            StateItem.field_key == resolved_key,
        )
    )
    deleted_items_count = int(del_result.rowcount or 0)

    # Clear any unlinked un-cascaded event values for this key
    db.execute(
        update(StateEvent)
        .where(
            StateEvent.user_id == user_id,
            StateEvent.field_key == resolved_key,
            StateEvent.state_item_id.is_(None),
        )
        .values(old_value_json=None, new_value_json=None)
    )

    # Scrub only this field_key from historical Run JSONB snapshots while preserving other keys/logs
    runs_scrubbed_count = 0
    runs = list(db.execute(select(Run).where(Run.user_id == user_id)).scalars())
    for run in runs:
        run_changed = False
        if run.effective_state_snapshot is not None:
            cleaned, changed = _scrub_field_from_payload(run.effective_state_snapshot, resolved_key)
            if changed:
                run.effective_state_snapshot = cleaned
                run_changed = True
        if run.plan_record is not None:
            cleaned, changed = _scrub_field_from_payload(run.plan_record, resolved_key)
            if changed:
                run.plan_record = cleaned
                run_changed = True
        if run.tool_results is not None:
            cleaned, changed = _scrub_field_from_payload(run.tool_results, resolved_key)
            if changed:
                run.tool_results = cleaned
                run_changed = True
        if run_changed:
            runs_scrubbed_count += 1

    db.add(
        StateEvent(
            user_id=user_id,
            state_item_id=None,
            field_key=resolved_key,
            old_value_json=None,
            new_value_json=None,
            operation="forget",
            outcome="deleted",
            reason_code="USER_FORGOT_KEY",
            reason=f"User forgot preference '{resolved_key}'.",
            source="manual",
            memory_generation=user.memory_generation,
            request_id=request_id,
            created_at=current_now,
        )
    )
    db.commit()

    return {
        "forgotten": True,
        "field_key": resolved_key,
        "deleted_items_count": deleted_items_count,
        "runs_scrubbed_count": runs_scrubbed_count,
        "key_generation": barrier.key_generation,
        "memory_generation": user.memory_generation,
    }


# ---------------------------------------------------------------------------
# Effective State Resolution, Overview, Snapshots, and Audit Pagination
# ---------------------------------------------------------------------------


def resolve_effective_state(
    db: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    now: datetime | None = None,
    commit_expiry: bool = True,
) -> StateOverviewResponse:
    """Resolve authoritative 6-field effective state with strict precedence and read-time expiry."""
    current_now = _utc_now(now)
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None or not user.is_active:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

    if conversation_id is not None:
        get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)

    expired_count = expire_scoped_items_in_tx(db, user_id=user_id, now=current_now)
    if expired_count > 0 and commit_expiry:
        db.commit()

    active_task: Task | None = None
    if task_id is not None:
        candidate_task = get_user_task_or_404(db, task_id=task_id, user_id=user_id)
        if conversation_id is not None and candidate_task.conversation_id != conversation_id:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="Task does not belong to the specified conversation.",
            )
        if candidate_task.status == "active":
            active_task = candidate_task
    elif conversation_id is not None:
        active_task = db.execute(
            select(Task).where(
                Task.user_id == user_id,
                Task.conversation_id == conversation_id,
                Task.status == "active",
            )
        ).scalar_one_or_none()

    effective_task_id = active_task.id if active_task is not None else None

    if turn_id is not None:
        turn_msg = get_user_message_or_404(db, message_id=turn_id, user_id=user_id)
        if conversation_id is not None and turn_msg.conversation_id != conversation_id:
            raise ApiError(
                status_code=422,
                code="INVALID_SCOPE_REFERENCE",
                message="Turn message does not belong to the specified conversation.",
            )

    raw_items = list(
        db.execute(
            select(StateItem)
            .where(StateItem.user_id == user_id, StateItem.active_status == "active")
            .order_by(desc(StateItem.priority), desc(StateItem.updated_at))
        ).scalars()
    )

    applicable_by_key: dict[str, list[StateItem]] = {k: [] for k in VALID_STATE_FIELD_KEYS}
    visible_items: list[StateItem] = []

    for item in raw_items:
        # Read-time expiry safety guard
        if item.expiry is not None and _utc_now(item.expiry) <= current_now:
            continue
        if item.scope == "persistent":
            visible_items.append(item)
            applicable_by_key[item.field_key].append(item)
        elif item.scope == "task":
            if effective_task_id is not None and item.task_id == effective_task_id:
                visible_items.append(item)
                applicable_by_key[item.field_key].append(item)
        elif item.scope == "turn":
            if turn_id is not None and item.turn_id == turn_id:
                visible_items.append(item)
                applicable_by_key[item.field_key].append(item)

    resolved: dict[StateFieldKey, EffectiveFieldValue] = {}
    for key in VALID_STATE_FIELD_KEYS:
        candidates_for_key = applicable_by_key[key]
        if not candidates_for_key:
            continue
        ranked = sorted(candidates_for_key, key=_resolution_sort_key, reverse=True)
        winner = ranked[0]

        persistent_shadowed: OverriddenPersistentSummary | None = None
        if winner.scope != "persistent":
            pers = next((c for c in ranked[1:] if c.scope == "persistent"), None)
            if pers is not None:
                persistent_shadowed = OverriddenPersistentSummary(
                    state_item_id=pers.id,
                    value=extract_state_value(pers.value_json),
                    revision=pers.revision,
                    origin=pers.origin,  # type: ignore[arg-type]
                )

        reason = f"Resolved from {_scope_tier_label(winner.scope, winner.origin)}"
        if persistent_shadowed is not None:
            reason += f" (temporarily overrides persistent value '{persistent_shadowed.value}')"
        reason += "."

        resolved[key] = EffectiveFieldValue(
            field_key=key,
            value=extract_state_value(winner.value_json),
            winning_item_id=winner.id,
            revision=winner.revision,
            scope=winner.scope,  # type: ignore[arg-type]
            origin=winner.origin,  # type: ignore[arg-type]
            confidence=winner.confidence,
            priority=winner.priority,
            decision_reason=reason,
            overridden_persistent=persistent_shadowed,
        )

    item_responses = [
        _to_state_item_response(item, effective_winner=resolved.get(item.field_key))  # type: ignore[arg-type]
        for item in sorted(visible_items, key=_resolution_sort_key, reverse=True)
    ]

    return StateOverviewResponse(
        resolved=resolved,
        items=item_responses,
        active_task=TaskResponse.model_validate(active_task) if active_task is not None else None,
        memory_generation=user.memory_generation,
        state_capture_enabled=bool(user.state_capture_enabled),
        memory_retention_enabled=bool(user.memory_retention_enabled),
    )


def capture_effective_state_snapshot(
    db: Session,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    conversation_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Freeze the current effective state snapshot onto an owned Run without blocking future edits."""
    current_now = _utc_now(now)
    run = get_user_run_or_404(db, run_id=run_id, user_id=user_id)
    overview = resolve_effective_state(
        db,
        user_id=user_id,
        conversation_id=conversation_id if conversation_id is not None else run.conversation_id,
        task_id=task_id if task_id is not None else run.task_id,
        turn_id=turn_id,
        now=current_now,
        commit_expiry=False,
    )
    snapshot: dict[str, Any] = {
        "captured_at": current_now.isoformat(),
        "memory_generation": overview.memory_generation,
        "conversation_id": str(conversation_id or run.conversation_id)
        if (conversation_id or run.conversation_id)
        else None,
        "task_id": str(overview.active_task.id) if overview.active_task else None,
        "turn_id": str(turn_id) if turn_id else None,
        "fields": {
            key: {
                "value": eff.value,
                "winning_item_id": str(eff.winning_item_id),
                "revision": eff.revision,
                "scope": eff.scope,
                "origin": eff.origin,
                "confidence": eff.confidence,
                "priority": eff.priority,
                "decision_reason": eff.decision_reason,
                "overridden_persistent": (
                    {
                        "state_item_id": str(eff.overridden_persistent.state_item_id),
                        "value": eff.overridden_persistent.value,
                        "revision": eff.overridden_persistent.revision,
                    }
                    if eff.overridden_persistent is not None
                    else None
                ),
            }
            for key, eff in overview.resolved.items()
        },
    }
    run.effective_state_snapshot = snapshot
    db.commit()
    return snapshot


def list_state_events(
    db: Session,
    *,
    user_id: uuid.UUID,
    field_key: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> StateEventsPageResponse:
    """List paginated immutable StateEvent rows scoped strictly to `user_id`."""
    base_where = [StateEvent.user_id == user_id]
    if field_key is not None:
        if field_key not in VALID_STATE_FIELD_KEYS:
            raise ApiError(
                status_code=422,
                code="INVALID_STATE_FIELD",
                message=f"Unsupported state field '{field_key}'.",
            )
        base_where.append(StateEvent.field_key == field_key)

    total = int(
        db.execute(select(func.count(StateEvent.id)).where(*base_where)).scalar_one()
    )
    rows = list(
        db.execute(
            select(StateEvent)
            .where(*base_where)
            .order_by(desc(StateEvent.created_at), desc(StateEvent.id))
            .limit(limit)
            .offset(offset)
        ).scalars()
    )
    return StateEventsPageResponse(
        items=[_to_state_event_response(ev) for ev in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
