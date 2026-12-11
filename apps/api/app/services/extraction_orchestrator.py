"""Orchestration layer connecting extraction outside DB locks to deterministic StateManager commits."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.db.coordination import acquire_user_state_lock
from app.db.models import Conversation, Message, Run, StateKeyBarrier, Task, User
from app.extraction.contracts import (
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractionInput,
    ExtractionResult,
    MinimalCorrectionContext,
)
from app.extraction.service import extract_preferences
from app.models.ollama_adapter import FrozenGenerationConfig, OllamaAdapter, OllamaAdapterError
from app.schemas.extraction import (
    DiagnosticAppliedOutcomeOut,
    DiagnosticExtractionProposalOut,
    DiagnosticExtractionRequest,
    DiagnosticExtractionResponse,
    ExtractionStageTraceOut,
)
from app.schemas.state import StateFieldKey
from app.services.memory_eligibility import (
    evaluate_user_capture_eligibility,
    is_message_eligible_for_state_extraction,
)
from app.services.model_runs import enforce_diagnostic_rate_limit, persist_measured_run
from app.services.ownership import (
    get_user_conversation_or_404,
    get_user_message_or_404,
    get_user_task_or_404,
)
from app.services.state_manager import (
    StateBatchResult,
    StateUpdateCandidate,
    apply_state_update_batch,
    resolve_effective_state,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _build_minimal_prior_context(
    db: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    before_sequence_num: int | None = None,
    has_prior_override: bool | None = None,
    prior_prefs_override: dict[str, str] | None = None,
) -> MinimalCorrectionContext:
    """Assemble strictly bounded prior context without scanning full chat history or S4 profile."""
    has_prior = False
    prev_summary: str | None = None
    prev_applied: dict[str, str] = {}

    if conversation_id is not None:
        stmt = (
            select(Message)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
                Message.status == "completed",
            )
            .order_by(desc(Message.sequence_num))
            .limit(1)
        )
        if before_sequence_num is not None:
            stmt = stmt.where(Message.sequence_num < before_sequence_num)
        prior_msg = db.execute(stmt).scalar_one_or_none()
        if prior_msg is not None:
            has_prior = True
            prev_summary = prior_msg.content[:240]
            if prior_msg.run_id is not None:
                prior_run = db.get(Run, prior_msg.run_id)
                if prior_run is not None and isinstance(prior_run.effective_state_snapshot, dict):
                    fields = prior_run.effective_state_snapshot.get("fields", {})
                    if isinstance(fields, dict):
                        for k, v in fields.items():
                            if isinstance(v, dict) and "value" in v:
                                prev_applied[str(k)] = str(v["value"])

    active_state = resolve_effective_state(
        db,
        user_id=user_id,
        conversation_id=conversation_id,
        commit_expiry=False,
    )
    active_map = {k: v.value for k, v in active_state.resolved.items()}

    if has_prior_override is not None:
        has_prior = has_prior_override
    if prior_prefs_override is not None:
        prev_applied = dict(prior_prefs_override)

    return MinimalCorrectionContext(
        has_prior_assistant_turn=has_prior,
        previous_assistant_summary=prev_summary,
        previous_turn_applied_preferences=prev_applied,
        active_effective_state=active_map,
    )


def _skip_reason_for_eligibility(user: User, msg: Message | None = None) -> str | None:
    elig = evaluate_user_capture_eligibility(user)
    if not user.memory_retention_enabled:
        return "MEMORY_RETENTION_DISABLED"
    if not elig.can_extract_persistent_state:
        return "STATE_CAPTURE_DISABLED"
    if msg is not None:
        if not msg.state_extraction_eligible:
            return "INELIGIBLE_SOURCE_MESSAGE"
        if user.preferences_cleared_at is not None and msg.created_at <= user.preferences_cleared_at:
            return "PREFERENCES_CLEARED_BARRIER"
    return None


async def extract_and_apply_for_message(
    bind_engine: Any,
    *,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    adapter: OllamaAdapter,
    settings: Settings,
    run_system_type: Literal["aura", "diagnostic"] = "aura",
    task_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    prior_context_override: MinimalCorrectionContext | None = None,
    request_id: str | None = None,
    now: datetime | None = None,
) -> DiagnosticExtractionResponse:
    """Snapshot generation barriers, extract outside DB locks, revalidate eligibility, and commit."""
    started_at = _utc_now()
    start_mono = time.monotonic()

    # Phase 1: short read transaction capturing generation barriers and eligibility
    with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
        user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
        if user is None or not user.is_active:
            raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

        msg = get_user_message_or_404(db, message_id=message_id, user_id=user_id)
        conv = get_user_conversation_or_404(
            db, conversation_id=msg.conversation_id, user_id=user_id
        )

        resolved_task: Task | None = None
        if task_id is not None:
            resolved_task = get_user_task_or_404(db, task_id=task_id, user_id=user_id)
            if resolved_task.conversation_id != conv.id:
                raise ApiError(
                    status_code=422,
                    code="INVALID_SCOPE_REFERENCE",
                    message="Task does not belong to this conversation.",
                )
        else:
            resolved_task = db.execute(
                select(Task).where(
                    Task.user_id == user_id,
                    Task.conversation_id == conv.id,
                    Task.status == "active",
                )
            ).scalar_one_or_none()

        skip_reason = _skip_reason_for_eligibility(user, msg)
        if skip_reason is not None:
            frozen = FrozenGenerationConfig.from_settings(
                settings,
                model_override=settings.ollama_dev_model,
                max_tokens_override=min(settings.ollama_max_tokens, 512),
                temperature_override=0.0,
            )
            run_summary = persist_measured_run(
                db,
                user_id=user_id,
                system_type=run_system_type,
                conversation_id=conv.id,
                task_id=resolved_task.id if resolved_task else None,
                config=frozen,
                prompt_bundle_version=f"{EXTRACTION_PROMPT_VERSION}/{EXTRACTION_SCHEMA_VERSION}",
                attempts=[],
                final_status="completed",
                started_at=started_at,
                finished_at=_utc_now(),
                wall_latency_ms=max(0, int((time.monotonic() - start_mono) * 1000)),
            )
            # Tag plan_record with explicit skip reason for inspection
            run_row = db.get(Run, run_summary.run_id)
            if run_row is not None:
                run_row.plan_record = {
                    "kind": "extraction_diagnostic" if run_system_type == "diagnostic" else "extraction",
                    "outcome": "skipped",
                    "skipped_reason": skip_reason,
                }
                db.commit()

            overview = resolve_effective_state(
                db,
                user_id=user_id,
                conversation_id=conv.id,
                task_id=resolved_task.id if resolved_task else None,
                now=now,
                commit_expiry=False,
            )
            return DiagnosticExtractionResponse(
                mode="apply",
                outcome="skipped",
                method="no_op",
                skipped_reason=skip_reason,
                state_capture_enabled=bool(user.state_capture_enabled),
                prompt_version=EXTRACTION_PROMPT_VERSION,
                schema_version=EXTRACTION_SCHEMA_VERSION,
                conversation_id=conv.id,
                source_message_id=msg.id,
                run=run_summary,
                effective_state=overview,
            )

        barriers = {
            row.field_key: row.key_generation
            for row in db.execute(
                select(StateKeyBarrier).where(StateKeyBarrier.user_id == user_id)
            ).scalars()
        }
        prior_ctx = prior_context_override or _build_minimal_prior_context(
            db,
            user_id=user_id,
            conversation_id=conv.id,
            before_sequence_num=msg.sequence_num,
        )

        extraction_input = ExtractionInput(
            user_id=user_id,
            message_id=msg.id,
            message_text=msg.content,
            conversation_id=conv.id,
            task_id=resolved_task.id if (resolved_task and resolved_task.status == "active") else None,
            active_task_goal=resolved_task.goal if (resolved_task and resolved_task.status == "active") else None,
            turn_id=turn_id or msg.id,
            source_sequence_num=msg.sequence_num,
            source_created_at=msg.created_at,
            memory_generation=user.memory_generation,
            key_barriers=barriers,  # type: ignore[arg-type]
            prior_context=prior_ctx,
        )
        captured_capture_flag = bool(user.state_capture_enabled)

    # Phase 2: async LLM extraction OUTSIDE DB transaction
    frozen_cfg = FrozenGenerationConfig.from_settings(
        settings,
        model_override=settings.ollama_dev_model,
        max_tokens_override=min(settings.ollama_max_tokens, 512),
        temperature_override=0.0,
    )
    try:
        ext_result: ExtractionResult = await extract_preferences(
            extraction_input=extraction_input,
            adapter=adapter,
            settings=settings,
            config_override=frozen_cfg,
            require_bound_task=True,
        )
    except OllamaAdapterError as exc:
        with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
            user = db.get(User, user_id)
            if user is not None and user.is_active:
                persist_measured_run(
                    db,
                    user_id=user_id,
                    system_type=run_system_type,
                    conversation_id=extraction_input.conversation_id,
                    task_id=extraction_input.task_id,
                    config=frozen_cfg,
                    prompt_bundle_version=f"{EXTRACTION_PROMPT_VERSION}/{EXTRACTION_SCHEMA_VERSION}",
                    attempts=exc.attempts,
                    final_status="failed",
                    started_at=started_at,
                    finished_at=_utc_now(),
                    wall_latency_ms=max(0, int((time.monotonic() - start_mono) * 1000)),
                    error_code=exc.code,
                    error_message=exc.message,
                )
        raise

    wall_ms = max(0, int((time.monotonic() - start_mono) * 1000))

    # Phase 3: revalidate user + message + barriers inside state lock and commit atomically
    with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
        acquire_user_state_lock(db, user_id)
        user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
        if user is None or not user.is_active:
            # Concurrent account deletion occurred while Ollama ran: never recreate any rows!
            return DiagnosticExtractionResponse(
                mode="apply",
                outcome="skipped",
                method=ext_result.method,
                skipped_reason="ACCOUNT_DELETED_OR_INACTIVE",
                state_capture_enabled=False,
                prompt_version=ext_result.prompt_version,
                schema_version=ext_result.schema_version,
                validation_warnings=["Account became inactive before commit; zero state rows written."],
            )

        msg = db.execute(
            select(Message).where(Message.id == message_id, Message.user_id == user_id)
        ).scalar_one_or_none()
        if msg is None:
            return DiagnosticExtractionResponse(
                mode="apply",
                outcome="skipped",
                method=ext_result.method,
                skipped_reason="SOURCE_MESSAGE_DELETED",
                state_capture_enabled=bool(user.state_capture_enabled),
                prompt_version=ext_result.prompt_version,
                schema_version=ext_result.schema_version,
                validation_warnings=["Source message was deleted during extraction."],
            )

        run_summary = persist_measured_run(
            db,
            user_id=user_id,
            system_type=run_system_type,
            conversation_id=extraction_input.conversation_id,
            task_id=extraction_input.task_id,
            config=frozen_cfg,
            prompt_bundle_version=f"{ext_result.prompt_version}/{ext_result.schema_version}",
            attempts=ext_result.attempts,
            final_status="completed",
            started_at=started_at,
            finished_at=_utc_now(),
            wall_latency_ms=wall_ms,
        )
        run_row = db.get(Run, run_summary.run_id)
        if run_row is not None:
            run_row.plan_record = {
                "kind": "extraction_diagnostic" if run_system_type == "diagnostic" else "extraction",
                "outcome": ext_result.outcome,
                "method": ext_result.method,
                "proposal_count": len(ext_result.proposals),
                "clarification_question": ext_result.clarification_question,
                "stage_trace": (
                    {
                        "repair_attempted": ext_result.stage_trace.repair_attempted,
                        "repair_succeeded": ext_result.stage_trace.repair_succeeded,
                        "validated_repaired_outcome": ext_result.stage_trace.validated_repaired_outcome,
                        "validated_repaired_count": len(ext_result.stage_trace.validated_repaired_proposals),
                        "deterministic_fallback_used": ext_result.stage_trace.deterministic_fallback_used,
                        "deterministic_corrections_applied": ext_result.stage_trace.deterministic_corrections_applied,
                    }
                    if ext_result.stage_trace
                    else None
                ),
            }
            db.commit()

        batch_result: StateBatchResult | None = None
        if ext_result.outcome == "proposed" and ext_result.proposals:
            candidates = [
                StateUpdateCandidate(
                    field_key=p.field_key,
                    value=p.value,
                    scope=p.scope,
                    origin=p.classification,
                    conversation_id=extraction_input.conversation_id,
                    task_id=extraction_input.task_id if p.scope == "task" else None,
                    turn_id=extraction_input.turn_id if p.scope == "turn" else None,
                    source_message_id=extraction_input.message_id,
                    source_sequence_num=extraction_input.source_sequence_num,
                    source_created_at=extraction_input.source_created_at,
                    confidence=p.confidence,
                    reason=p.reason,
                    expected_memory_generation=extraction_input.memory_generation,
                    expected_key_generation=extraction_input.key_barriers.get(p.field_key, 1),
                )
                for p in ext_result.proposals
            ]
            batch_result = apply_state_update_batch(
                db,
                user_id=user_id,
                candidates=candidates,
                run_id=run_summary.run_id,
                request_id=request_id,
                now=now,
            )

        has_turn_item = any(p.scope == "turn" for p in ext_result.proposals)
        overview = resolve_effective_state(
            db,
            user_id=user_id,
            conversation_id=extraction_input.conversation_id,
            task_id=extraction_input.task_id,
            turn_id=extraction_input.turn_id if has_turn_item else None,
            now=now,
            commit_expiry=False,
        )

        # Keep response capture flag faithful to post-commit state
        captured_capture_flag = bool(user.state_capture_enabled)

    return DiagnosticExtractionResponse(
        mode="apply",
        outcome=ext_result.outcome,
        method=ext_result.method,
        state_capture_enabled=captured_capture_flag,
        prompt_version=ext_result.prompt_version,
        schema_version=ext_result.schema_version,
        clarification_question=ext_result.clarification_question,
        validation_warnings=ext_result.validation_warnings,
        proposals=[
            DiagnosticExtractionProposalOut(
                field_key=p.field_key,
                value=p.value,
                scope=p.scope,
                classification=p.classification,
                source_span=p.source_span,
                span_start=p.span_start,
                span_end=p.span_end,
                confidence=p.confidence,
                reason=p.reason,
            )
            for p in ext_result.proposals
        ],
        batch_outcomes=[
            DiagnosticAppliedOutcomeOut(
                field_key=o.field_key,
                outcome=o.outcome,
                reason_code=o.reason_code,
                reason=o.reason,
                state_item_id=o.state_item_id,
            )
            for o in (batch_result.outcomes if batch_result else [])
        ],
        conversation_id=extraction_input.conversation_id,
        source_message_id=extraction_input.message_id,
        run=run_summary,
        effective_state=overview,
        stage_trace=(
            ExtractionStageTraceOut(
                repair_attempted=ext_result.stage_trace.repair_attempted,
                repair_succeeded=ext_result.stage_trace.repair_succeeded,
                validated_repaired_outcome=ext_result.stage_trace.validated_repaired_outcome,
                validated_repaired_count=len(ext_result.stage_trace.validated_repaired_proposals),
                deterministic_fallback_used=ext_result.stage_trace.deterministic_fallback_used,
                deterministic_corrections_applied=ext_result.stage_trace.deterministic_corrections_applied,
                final_method=ext_result.stage_trace.final_method,
                final_outcome=ext_result.stage_trace.final_outcome,
            )
            if ext_result.stage_trace
            else None
        ),
    )


async def preview_extraction_diagnostic(
    bind_engine: Any,
    *,
    user_id: uuid.UUID,
    payload: DiagnosticExtractionRequest,
    adapter: OllamaAdapter,
    settings: Settings,
) -> DiagnosticExtractionResponse:
    """Preview extraction without creating conversations/messages or mutating any state rows."""
    started_at = _utc_now()
    start_mono = time.monotonic()

    with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
        enforce_diagnostic_rate_limit(db, user_id=user_id, settings=settings)
        user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
        if user is None or not user.is_active:
            raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

        conv_id: uuid.UUID | None = payload.conversation_id
        resolved_task: Task | None = None
        if conv_id is not None:
            get_user_conversation_or_404(db, conversation_id=conv_id, user_id=user_id)
        if payload.task_id is not None:
            resolved_task = get_user_task_or_404(db, task_id=payload.task_id, user_id=user_id)
            if conv_id is not None and resolved_task.conversation_id != conv_id:
                raise ApiError(
                    status_code=422,
                    code="INVALID_SCOPE_REFERENCE",
                    message="Task does not belong to the selected conversation.",
                )
            conv_id = resolved_task.conversation_id
        elif conv_id is not None:
            resolved_task = db.execute(
                select(Task).where(
                    Task.user_id == user_id,
                    Task.conversation_id == conv_id,
                    Task.status == "active",
                )
            ).scalar_one_or_none()

        prior_ctx = _build_minimal_prior_context(
            db,
            user_id=user_id,
            conversation_id=conv_id,
            has_prior_override=payload.has_prior_assistant_turn,
            prior_prefs_override=payload.previous_turn_applied_preferences,
        )
        barriers = {
            row.field_key: row.key_generation
            for row in db.execute(
                select(StateKeyBarrier).where(StateKeyBarrier.user_id == user_id)
            ).scalars()
        }
        would_skip = not evaluate_user_capture_eligibility(user).can_extract_persistent_state
        state_capture_flag = bool(user.state_capture_enabled)

        extraction_input = ExtractionInput(
            user_id=user_id,
            message_id=uuid.uuid4(),
            message_text=payload.message_text,
            conversation_id=conv_id or uuid.uuid4(),
            task_id=resolved_task.id if (resolved_task and resolved_task.status == "active") else None,
            active_task_goal=resolved_task.goal if (resolved_task and resolved_task.status == "active") else None,
            turn_id=None,
            source_sequence_num=1,
            source_created_at=started_at,
            memory_generation=user.memory_generation,
            key_barriers=barriers,  # type: ignore[arg-type]
            prior_context=prior_ctx,
        )

    frozen_cfg = FrozenGenerationConfig.from_settings(
        settings,
        model_override=settings.ollama_dev_model,
        max_tokens_override=min(settings.ollama_max_tokens, 512),
        temperature_override=0.0,
    )
    try:
        ext_result = await extract_preferences(
            extraction_input=extraction_input,
            adapter=adapter,
            settings=settings,
            config_override=frozen_cfg,
            require_bound_task=False,
        )
    except OllamaAdapterError as exc:
        with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
            persist_measured_run(
                db,
                user_id=user_id,
                system_type="diagnostic",
                conversation_id=None,
                task_id=None,
                config=frozen_cfg,
                prompt_bundle_version=f"{EXTRACTION_PROMPT_VERSION}/{EXTRACTION_SCHEMA_VERSION}",
                attempts=exc.attempts,
                final_status="failed",
                started_at=started_at,
                finished_at=_utc_now(),
                wall_latency_ms=max(0, int((time.monotonic() - start_mono) * 1000)),
                error_code=exc.code,
                error_message=exc.message,
            )
        raise

    wall_ms = max(0, int((time.monotonic() - start_mono) * 1000))
    with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
        run_summary = persist_measured_run(
            db,
            user_id=user_id,
            system_type="diagnostic",
            conversation_id=None,
            task_id=None,
            config=frozen_cfg,
            prompt_bundle_version=f"{ext_result.prompt_version}/{ext_result.schema_version}",
            attempts=ext_result.attempts,
            final_status="completed",
            started_at=started_at,
            finished_at=_utc_now(),
            wall_latency_ms=wall_ms,
        )
        overview = resolve_effective_state(
            db,
            user_id=user_id,
            conversation_id=payload.conversation_id,
            task_id=resolved_task.id if resolved_task else None,
            commit_expiry=False,
        )

    return DiagnosticExtractionResponse(
        mode="preview",
        outcome=ext_result.outcome,
        method=ext_result.method,
        state_capture_enabled=state_capture_flag,
        would_skip_if_applied=would_skip,
        prompt_version=ext_result.prompt_version,
        schema_version=ext_result.schema_version,
        clarification_question=ext_result.clarification_question,
        validation_warnings=ext_result.validation_warnings,
        proposals=[
            DiagnosticExtractionProposalOut(
                field_key=p.field_key,
                value=p.value,
                scope=p.scope,
                classification=p.classification,
                source_span=p.source_span,
                span_start=p.span_start,
                span_end=p.span_end,
                confidence=p.confidence,
                reason=p.reason,
            )
            for p in ext_result.proposals
        ],
        batch_outcomes=[],
        conversation_id=payload.conversation_id,
        source_message_id=None,
        run=run_summary,
        effective_state=overview,
        stage_trace=(
            ExtractionStageTraceOut(
                repair_attempted=ext_result.stage_trace.repair_attempted,
                repair_succeeded=ext_result.stage_trace.repair_succeeded,
                validated_repaired_outcome=ext_result.stage_trace.validated_repaired_outcome,
                validated_repaired_count=len(ext_result.stage_trace.validated_repaired_proposals),
                deterministic_fallback_used=ext_result.stage_trace.deterministic_fallback_used,
                deterministic_corrections_applied=ext_result.stage_trace.deterministic_corrections_applied,
                final_method=ext_result.stage_trace.final_method,
                final_outcome=ext_result.stage_trace.final_outcome,
            )
            if ext_result.stage_trace
            else None
        ),
    )


async def apply_extraction_diagnostic(
    bind_engine: Any,
    *,
    user_id: uuid.UUID,
    payload: DiagnosticExtractionRequest,
    adapter: OllamaAdapter,
    settings: Settings,
    request_id: str | None = None,
) -> DiagnosticExtractionResponse:
    """Persist labeled diagnostic conversation/message and run the normal extraction orchestrator."""
    with Session(bind_engine, autoflush=False, expire_on_commit=False) as db:
        enforce_diagnostic_rate_limit(db, user_id=user_id, settings=settings)
        acquire_user_state_lock(db, user_id)

        user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
        if user is None or not user.is_active:
            raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="User was not found.")

        conv: Conversation | None = None
        if payload.conversation_id is not None:
            conv = get_user_conversation_or_404(
                db, conversation_id=payload.conversation_id, user_id=user_id
            )
        else:
            conv = db.execute(
                select(Conversation)
                .where(
                    Conversation.user_id == user_id,
                    Conversation.system_type == "aura",
                    Conversation.is_diagnostic.is_(True),
                )
                .order_by(desc(Conversation.updated_at))
                .limit(1)
            ).scalar_one_or_none()
            if conv is None:
                conv = Conversation(
                    user_id=user_id,
                    system_type="aura",
                    title="Extraction diagnostic",
                    is_diagnostic=True,
                )
                db.add(conv)
                db.flush()

        target_task_id: uuid.UUID | None = payload.task_id
        if target_task_id is not None:
            task = get_user_task_or_404(db, task_id=target_task_id, user_id=user_id)
            if task.conversation_id != conv.id:
                raise ApiError(
                    status_code=422,
                    code="INVALID_SCOPE_REFERENCE",
                    message="Task does not belong to the selected conversation.",
                )

        max_seq = int(
            db.execute(
                select(func.coalesce(func.max(Message.sequence_num), 0)).where(
                    Message.conversation_id == conv.id
                )
            ).scalar_one()
        )
        diag_msg = Message(
            user_id=user_id,
            conversation_id=conv.id,
            role="user",
            content=payload.message_text,
            sequence_num=max_seq + 1,
            status="completed",
            state_extraction_eligible=True,
            is_diagnostic=True,
        )
        db.add(diag_msg)
        db.commit()
        db.refresh(diag_msg)

        prior_ctx_override: MinimalCorrectionContext | None = None
        if (
            payload.has_prior_assistant_turn is not None
            or payload.previous_turn_applied_preferences is not None
        ):
            prior_ctx_override = _build_minimal_prior_context(
                db,
                user_id=user_id,
                conversation_id=conv.id,
                before_sequence_num=diag_msg.sequence_num,
                has_prior_override=payload.has_prior_assistant_turn,
                prior_prefs_override=payload.previous_turn_applied_preferences,
            )

    return await extract_and_apply_for_message(
        bind_engine,
        user_id=user_id,
        message_id=diag_msg.id,
        adapter=adapter,
        settings=settings,
        run_system_type="diagnostic",
        task_id=target_task_id,
        turn_id=diag_msg.id,
        prior_context_override=prior_ctx_override,
        request_id=request_id,
    )
