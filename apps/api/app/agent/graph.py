"""Module 8 AURA 7-stage LangGraph workflow (`extract -> update_state -> retrieve -> plan -> act -> respond -> finalize`)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.contracts import (
    AURA_GRAPH_VERSION,
    AURA_RESPOND_PROMPT_VERSION,
    AuraGraphState,
    AuraValidatedPlan,
)
from app.agent.events import append_run_event
from app.agent.planner import generate_validated_aura_plan
from app.agent.prompts import (
    build_aura_system_instructions,
    build_grounded_rag_messages,
    build_response_messages,
)
from app.core.config import Settings
from app.db.coordination import acquire_user_state_lock
from app.db.models import (
    Conversation,
    Document,
    Job,
    Message,
    ModelCall,
    Run,
    StateKeyBarrier,
    Task,
    User,
)
from app.evaluation.ablations import get_ablation_spec
from app.extraction.contracts import EXTRACTION_PROMPT_VERSION, ExtractionInput, ExtractionResult
from app.extraction.service import extract_preferences
from app.models.context_budget import ContextSegment, apply_context_budget
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaAdapterError,
    OllamaCallTelemetry,
    OllamaCancelledError,
)
from app.retrieval.config import RetrievalConfig
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service
from app.retrieval.memory import index_message_for_memory, search_conversation_memory
from app.services.extraction_orchestrator import _build_minimal_prior_context, _skip_reason_for_eligibility
from app.services.memory_eligibility import evaluate_user_capture_eligibility
from app.services.state_manager import (
    StateUpdateCandidate,
    apply_state_update_batch,
    expire_turn_scoped_items_for_turn,
    resolve_effective_state,
)
from app.tools.calculator import evaluate_calculator
from app.tools.document_rag import (
    DocumentRagMatch,
    DocumentRagResult,
    build_no_evidence_rag_outcome,
    format_document_evidence,
    retrieve_document_chunks,
    synthesize_and_verify_grounded_rag_answer,
)

TERMINAL_OR_CONTROL_STOP = {"failed", "cancelled"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StaleWorkerFencedError(Exception):
    """Raised cleanly when another worker superseded this job's lease/fencing token."""


class ResourceGoneError(Exception):
    """Raised cleanly when user or conversation was deleted while turn executed."""


def _serialize_effective_overview(overview: Any) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {}
    for key, resolved_item in sorted(overview.resolved.items()):
        fields[key] = {
            "id": str(resolved_item.winning_item_id),
            "value": resolved_item.value,
            "scope": resolved_item.scope,
            "origin": resolved_item.origin,
            "confidence": resolved_item.confidence,
            "priority": resolved_item.priority,
            "revision": resolved_item.revision,
            "decision_reason": resolved_item.decision_reason,
            "overridden_persistent_value": (
                resolved_item.overridden_persistent.value
                if resolved_item.overridden_persistent is not None
                else None
            ),
        }
    return {
        "captured_at": _utc_now().isoformat(),
        "state_capture_enabled": overview.state_capture_enabled,
        "memory_retention_enabled": overview.memory_retention_enabled,
        "memory_generation": overview.memory_generation,
        "active_task_id": str(overview.active_task.id) if overview.active_task else None,
        "active_task_goal": overview.active_task.goal if overview.active_task else None,
        "fields": fields,
    }


def _persist_telemetry_calls(
    db: Session,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    attempts: list[OllamaCallTelemetry],
    attempt_offset: int,
) -> int:
    if not attempts:
        return attempt_offset
    existing_max = db.execute(
        select(func.coalesce(func.max(ModelCall.attempt_number), 0)).where(
            ModelCall.run_id == run_id,
            ModelCall.user_id == user_id,
        )
    ).scalar_one()
    base = max(attempt_offset, int(existing_max))
    for idx, tele in enumerate(attempts, start=1):
        db.add(
            ModelCall(
                user_id=user_id,
                run_id=run_id,
                purpose=tele.purpose,
                attempt_number=base + idx,
                is_retry=tele.is_retry or (base > 0 and idx > 1),
                model_name=tele.model_name,
                model_digest=tele.model_digest,
                generation_config=tele.config.to_dict(),
                schema_or_prompt_version=tele.schema_or_prompt_version,
                status=tele.status,
                done_reason=tele.done_reason,
                started_at=tele.started_at,
                finished_at=tele.finished_at,
                queue_wait_ms=tele.queue_wait_ms,
                latency_ms=tele.latency_ms,
                ttft_ms=tele.ttft_ms,
                ollama_total_duration_ms=tele.ollama_total_duration_ms,
                ollama_load_duration_ms=tele.ollama_load_duration_ms,
                ollama_prompt_eval_duration_ms=tele.ollama_prompt_eval_duration_ms,
                ollama_eval_duration_ms=tele.ollama_eval_duration_ms,
                prompt_tokens=tele.prompt_tokens,
                completion_tokens=tele.completion_tokens,
                total_tokens=tele.total_tokens,
                accounting_complete=tele.accounting_complete,
                token_source=tele.token_source,
                partial_output_chars=tele.partial_output_chars,
                error_code=tele.error_code,
                error_message=tele.error_message,
            )
        )
    return base + len(attempts)


@dataclass
class _GraphRuntime:
    session_factory: sessionmaker[Session]
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    attempt_number: int
    settings: Settings
    adapter: OllamaAdapter
    embedding_service: SentenceTransformerEmbeddingService
    system_type: str = "aura"
    job_id: uuid.UUID | None = None
    expected_fencing_token: int | None = None
    generation_config: dict[str, Any] | None = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    start_mono: float = field(default_factory=time.monotonic)
    stage_hook: Any = None

    def check_guardrails(self, db: Session) -> tuple[User, Conversation, Run]:
        user = db.execute(select(User).where(User.id == self.user_id)).scalar_one_or_none()
        if user is None or not user.is_active:
            raise ResourceGoneError("Account no longer active.")
        conv = db.execute(
            select(Conversation).where(
                Conversation.id == self.conversation_id,
                Conversation.user_id == self.user_id,
            )
        ).scalar_one_or_none()
        if conv is None:
            raise ResourceGoneError("Conversation deleted.")
        run = db.execute(
            select(Run).where(Run.id == self.run_id, Run.user_id == self.user_id)
        ).scalar_one_or_none()
        if run is None:
            raise ResourceGoneError("Run deleted.")
        if self.job_id is not None and self.expected_fencing_token is not None:
            job = db.execute(
                select(Job).where(Job.id == self.job_id, Job.user_id == self.user_id)
            ).scalar_one_or_none()
            if job is None or job.fencing_token != self.expected_fencing_token or job.status == "cancelled":
                raise StaleWorkerFencedError("Worker lease superseded or cancelled.")
        return user, conv, run

    def is_cancellation_requested(self, db: Session) -> bool:
        if self.cancel_event.is_set():
            return True
        cancelled_at = db.execute(
            select(Run.cancellation_requested_at).where(
                Run.id == self.run_id,
                Run.user_id == self.user_id,
            )
        ).scalar_one_or_none()
        if cancelled_at is not None:
            self.cancel_event.set()
            return True
        return False

    def emit_stage_started(self, stage: str, extra: dict[str, Any] | None = None) -> None:
        if self.stage_hook is not None:
            self.stage_hook(stage)
        with self.session_factory() as db:
            self.check_guardrails(db)
            if self.job_id is not None:
                job = db.get(Job, self.job_id)
                if job is not None and job.fencing_token == self.expected_fencing_token:
                    job.stage = stage
                    job.heartbeat_at = _utc_now()
            append_run_event(
                db,
                user_id=self.user_id,
                run_id=self.run_id,
                attempt_number=self.attempt_number,
                event_type="stage_started",
                stage=stage,
                payload={"stage": stage, **(extra or {})},
                commit=True,
            )

    def emit_stage_completed(self, stage: str, duration_ms: int, extra: dict[str, Any] | None = None) -> None:
        with self.session_factory() as db:
            self.check_guardrails(db)
            append_run_event(
                db,
                user_id=self.user_id,
                run_id=self.run_id,
                attempt_number=self.attempt_number,
                event_type="stage_completed",
                stage=stage,
                payload={"stage": stage, "duration_ms": duration_ms, **(extra or {})},
                commit=True,
            )


def _record_duration(state: AuraGraphState, stage: str, elapsed_ms: int) -> dict[str, int]:
    durations = dict(state.get("stage_durations_ms") or {})
    durations[stage] = elapsed_ms
    return durations


def _build_compiled_graph(rt: _GraphRuntime):
    """Compile the explicit 7-stage LangGraph workflow reusing all AURA modules."""

    async def extract_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        with rt.session_factory() as db:
            rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

            run = db.get(Run, rt.run_id)
            if run is not None and run.extraction_committed and isinstance(run.extraction_result_json, dict):
                rt.emit_stage_started("extract", {"reused_committed": True})
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("extract", dur, {"reused": True})
                return {
                    "extraction_reused": True,
                    "extraction_result": run.extraction_result_json,
                    "stage_durations_ms": _record_duration(state, "extract", dur),
                }

        rt.emit_stage_started("extract")

        with rt.session_factory() as db:
            user, conv, run = rt.check_guardrails(db)
            msg = db.execute(
                select(Message).where(
                    Message.id == uuid.UUID(state["user_message_id"]),
                    Message.user_id == rt.user_id,
                )
            ).scalar_one_or_none()
            if msg is None:
                return {
                    "terminal_status": "failed",
                    "error_code": "SOURCE_MESSAGE_DELETED",
                    "error_message": "Source user message was deleted.",
                }
            skip_reason = _skip_reason_for_eligibility(user, msg)
            ablation_spec = get_ablation_spec(rt.system_type)
            if ablation_spec is not None and not ablation_spec.extraction_enabled:
                res_dict = {
                    "outcome": "ablation_skipped",
                    "method": "ablation_no_update",
                    "ablation_variant": ablation_spec.variant_id,
                    "skipped_reason": "ABLATION_NO_STATE_UPDATES",
                    "proposals": [],
                    "clarification_question": None,
                    "prompt_version": EXTRACTION_PROMPT_VERSION,
                }
                run.extraction_result_json = res_dict
                db.commit()
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed(
                    "extract", dur, {"outcome": "ablation_skipped", "ablation": ablation_spec.variant_id}
                )
                return {
                    "extraction_reused": False,
                    "extraction_result": res_dict,
                    "stage_durations_ms": _record_duration(state, "extract", dur),
                }
            if skip_reason is not None:
                res_dict = {
                    "outcome": "skipped",
                    "method": "no_op",
                    "skipped_reason": skip_reason,
                    "proposals": [],
                    "clarification_question": None,
                    "prompt_version": EXTRACTION_PROMPT_VERSION,
                }
                run.extraction_result_json = res_dict
                db.commit()
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("extract", dur, {"outcome": "skipped", "reason": skip_reason})
                return {
                    "extraction_reused": False,
                    "extraction_result": res_dict,
                    "stage_durations_ms": _record_duration(state, "extract", dur),
                }

            barriers = {
                row.field_key: row.key_generation
                for row in db.execute(
                    select(StateKeyBarrier).where(StateKeyBarrier.user_id == rt.user_id)
                ).scalars()
            }
            prior_ctx = _build_minimal_prior_context(
                db,
                user_id=rt.user_id,
                conversation_id=rt.conversation_id,
                before_sequence_num=msg.sequence_num,
            )
            task_uuid = uuid.UUID(state["task_id"]) if state.get("task_id") else None
            active_task = (
                db.execute(
                    select(Task).where(
                        Task.id == task_uuid,
                        Task.user_id == rt.user_id,
                        Task.status == "active",
                    )
                ).scalar_one_or_none()
                if task_uuid is not None
                else None
            )
            extraction_input = ExtractionInput(
                user_id=rt.user_id,
                message_id=msg.id,
                message_text=msg.content,
                conversation_id=conv.id,
                task_id=active_task.id if active_task else None,
                active_task_goal=active_task.goal if active_task else None,
                turn_id=msg.id,
                source_sequence_num=msg.sequence_num,
                source_created_at=msg.created_at,
                memory_generation=user.memory_generation,
                key_barriers=barriers,  # type: ignore[arg-type]
                prior_context=prior_ctx,
            )

        base_extract = FrozenGenerationConfig.from_run_config(
            rt.generation_config,
            settings=rt.settings,
            temperature_override=0.0,
        )
        extract_cfg = FrozenGenerationConfig.from_run_config(
            rt.generation_config,
            settings=rt.settings,
            max_tokens_override=min(base_extract.num_predict, 512),
            temperature_override=0.0,
        )

        try:
            ext_res: ExtractionResult = await extract_preferences(
                extraction_input=extraction_input,
                adapter=rt.adapter,
                settings=rt.settings,
                config_override=extract_cfg,
                require_bound_task=True,
                cancel_event=rt.cancel_event,
            )
        except OllamaCancelledError as exc:
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db, user_id=rt.user_id, run_id=rt.run_id, attempts=exc.attempts, attempt_offset=0
                )
                db.commit()
            return {"terminal_status": "cancelled"}
        except OllamaAdapterError as exc:
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db, user_id=rt.user_id, run_id=rt.run_id, attempts=exc.attempts, attempt_offset=0
                )
                db.commit()
            return {
                "terminal_status": "failed",
                "error_code": exc.code,
                "error_message": exc.message,
            }

        res_dict = {
            "outcome": ext_res.outcome,
            "method": ext_res.method,
            "skipped_reason": None,
            "clarification_question": ext_res.clarification_question,
            "prompt_version": ext_res.prompt_version,
            "schema_version": ext_res.schema_version,
            "proposals": [p.model_dump(mode="json") for p in ext_res.proposals],
            "memory_generation": extraction_input.memory_generation,
            "key_barriers": dict(extraction_input.key_barriers),
        }
        with rt.session_factory() as db:
            rt.check_guardrails(db)
            _persist_telemetry_calls(
                db, user_id=rt.user_id, run_id=rt.run_id, attempts=ext_res.attempts, attempt_offset=0
            )
            run = db.get(Run, rt.run_id)
            if run is not None:
                run.extraction_result_json = res_dict
            db.commit()

        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed("extract", dur, {"outcome": ext_res.outcome, "proposals": len(ext_res.proposals)})
        return {
            "extraction_reused": False,
            "extraction_result": res_dict,
            "stage_durations_ms": _record_duration(state, "extract", dur),
        }

    async def update_state_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        rt.emit_stage_started("update_state")

        with rt.session_factory() as db:
            acquire_user_state_lock(db, rt.user_id)
            user, conv, run = rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

            msg_id = uuid.UUID(state["user_message_id"])
            msg = db.execute(
                select(Message).where(Message.id == msg_id, Message.user_id == rt.user_id)
            ).scalar_one_or_none()
            task_uuid = uuid.UUID(state["task_id"]) if state.get("task_id") else None

            if run.extraction_committed:
                # Re-resolve cleanly after any manual state changes without re-applying extracted updates.
                overview = resolve_effective_state(
                    db,
                    user_id=rt.user_id,
                    conversation_id=conv.id,
                    task_id=task_uuid,
                    turn_id=msg_id,
                    commit_expiry=False,
                )
                snap = _serialize_effective_overview(overview)
                run.effective_state_snapshot = snap
                db.commit()
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("update_state", dur, {"reused_committed": True})
                return {
                    "effective_state_snapshot": snap,
                    "state_updates": [],
                    "stage_durations_ms": _record_duration(state, "update_state", dur),
                }

            # Abort/invalidate state application if Clear happened mid-run!
            if user.memory_generation != run.memory_generation_at_start:
                overview = resolve_effective_state(
                    db,
                    user_id=rt.user_id,
                    conversation_id=conv.id,
                    task_id=task_uuid,
                    turn_id=msg_id,
                    commit_expiry=False,
                )
                snap = _serialize_effective_overview(overview)
                run.extraction_committed = True
                run.extraction_result_json = {
                    "outcome": "skipped",
                    "method": "no_op",
                    "skipped_reason": "PREFERENCES_CLEARED_DURING_RUN",
                    "proposals": [],
                }
                run.effective_state_snapshot = snap
                db.commit()
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("update_state", dur, {"invalidated_by_clear": True})
                return {
                    "effective_state_snapshot": snap,
                    "state_updates": [],
                    "stage_durations_ms": _record_duration(state, "update_state", dur),
                }

            ext_data = state.get("extraction_result") or {}
            proposals = ext_data.get("proposals") or []
            updates_out: list[dict[str, Any]] = []

            if msg is not None and msg.state_extraction_eligible and ext_data.get("outcome") == "proposed" and proposals:
                key_barriers = ext_data.get("key_barriers") or {}
                candidates = [
                    StateUpdateCandidate(
                        field_key=p["field_key"],
                        value=p["value"],
                        scope=p["scope"],
                        origin=p["classification"],
                        conversation_id=conv.id,
                        task_id=task_uuid if p["scope"] == "task" else None,
                        turn_id=msg.id if p["scope"] == "turn" else None,
                        source_message_id=msg.id,
                        source_sequence_num=msg.sequence_num,
                        source_created_at=msg.created_at,
                        confidence=p.get("confidence"),
                        reason=p.get("reason") or "Extracted from user message",
                        expected_memory_generation=int(
                            ext_data.get("memory_generation") or run.memory_generation_at_start
                        ),
                        expected_key_generation=int(key_barriers.get(p["field_key"], 1)),
                    )
                    for p in proposals
                ]
                ablation_spec = get_ablation_spec(rt.system_type)
                conflict_mode = (
                    ablation_spec.conflict_resolution_mode
                    if ablation_spec is not None
                    else "precedence"
                )
                batch = apply_state_update_batch(
                    db,
                    user_id=rt.user_id,
                    candidates=candidates,
                    run_id=rt.run_id,
                    conflict_resolution_mode=conflict_mode,
                )
                for oc in batch.outcomes:
                    updates_out.append(
                        {
                            "field_key": oc.field_key,
                            "outcome": oc.outcome,
                            "reason_code": oc.reason_code,
                            "reason": oc.reason,
                            "state_item_id": str(oc.state_item_id) if oc.state_item_id else None,
                            "event_id": str(oc.event_id),
                        }
                    )

            run.extraction_committed = True
            overview = resolve_effective_state(
                db,
                user_id=rt.user_id,
                conversation_id=conv.id,
                task_id=task_uuid,
                turn_id=msg_id,
                commit_expiry=False,
            )
            snap = _serialize_effective_overview(overview)
            run.effective_state_snapshot = snap
            if updates_out:
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="state_updated",
                    stage="update_state",
                    payload={"updates": updates_out, "effective_fields": snap.get("fields", {})},
                    commit=False,
                )
            db.commit()

        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed("update_state", dur, {"updates_count": len(updates_out)})
        return {
            "state_updates": updates_out,
            "effective_state_snapshot": snap,
            "stage_durations_ms": _record_duration(state, "update_state", dur),
        }

    async def retrieve_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        rt.emit_stage_started("retrieve")

        with rt.session_factory() as db:
            user, conv, run = rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

            if (
                isinstance(run.retrieval_result_json, dict)
                and run.retrieval_result_json.get("memory_generation") == user.memory_generation
            ):
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("retrieve", dur, {"reused": True})
                return {
                    "recent_history": run.retrieval_result_json.get("recent_history", []),
                    "retrieved_memory": run.retrieval_result_json.get("retrieved_memory", []),
                    "retrieval_meta": run.retrieval_result_json.get("meta", {}),
                    "stage_durations_ms": _record_duration(state, "retrieve", dur),
                }

            msg_seq = int(state["user_sequence_num"])
            msg_created_at = db.execute(
                select(Message.created_at).where(
                    Message.id == uuid.UUID(state["user_message_id"]),
                    Message.user_id == rt.user_id,
                )
            ).scalar_one_or_none()

            # 1. Bounded recent conversational context (strictly < current turn sequence_num)
            # Exclude pre-clear messages so cleared preference wording in history cannot resurrect cleared behavior.
            hist_stmt = (
                select(Message)
                .where(
                    Message.user_id == rt.user_id,
                    Message.conversation_id == conv.id,
                    Message.sequence_num < msg_seq,
                    Message.status == "completed",
                    Message.is_diagnostic.is_(False),
                )
                .order_by(Message.sequence_num.desc())
                .limit(rt.settings.aura_recent_history_turns)
            )
            if user.preferences_cleared_at is not None:
                hist_stmt = hist_stmt.where(Message.created_at > user.preferences_cleared_at)

            recent_rows = list(reversed(list(db.execute(hist_stmt).scalars())))
            recent_history = [
                {
                    "message_id": str(r.id),
                    "role": r.role,
                    "sequence_num": r.sequence_num,
                    "content": r.content,
                    "is_truncated": bool(r.is_truncated),
                }
                for r in recent_rows
            ]

            # 2. Eligible semantic conversation memory (strictly excluding current/future messages & diagnostic)
            mem_res = await search_conversation_memory(
                db,
                user=user,
                query=state["user_message_content"],
                system_type=conv.system_type,  # type: ignore[arg-type]
                settings=rt.settings,
                conversation_id=conv.id,
                before_sequence_num=msg_seq,
                before_created_at=msg_created_at,
                embedding_service=rt.embedding_service,
                allow_diagnostic=False,
            )
            retrieved_memory = [
                {
                    "memory_chunk_id": str(it.memory_chunk_id),
                    "source_message_id": str(it.source_message_id),
                    "role": it.role,
                    "sequence_num": it.sequence_num,
                    "excerpt": it.excerpt,
                    "token_count": it.token_count,
                    "cosine_similarity": it.cosine_similarity,
                }
                for it in mem_res.items
            ]
            meta = {
                "memory_generation": user.memory_generation,
                "cutoff_sequence_num": msg_seq,
                "recent_history_count": len(recent_history),
                "semantic_memory_count": len(retrieved_memory),
                "memory_reason": mem_res.reason,
            }
            stored = {
                "memory_generation": user.memory_generation,
                "recent_history": recent_history,
                "retrieved_memory": retrieved_memory,
                "meta": meta,
            }
            run.retrieval_result_json = stored
            db.commit()

        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed(
            "retrieve",
            dur,
            {
                "recent_history_count": len(recent_history),
                "semantic_memory_count": len(retrieved_memory),
            },
        )
        return {
            "recent_history": recent_history,
            "retrieved_memory": retrieved_memory,
            "retrieval_meta": meta,
            "stage_durations_ms": _record_duration(state, "retrieve", dur),
        }

    async def plan_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        rt.emit_stage_started("plan")

        with rt.session_factory() as db:
            user, _, run = rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

            if isinstance(run.plan_record, dict) and run.plan_record.get("kind") == "aura_response_plan":
                validated = AuraValidatedPlan.model_validate(run.plan_record)
                dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
                rt.emit_stage_completed("plan", dur, {"reused": True, "action": validated.action})
                return {
                    "plan": validated.model_dump(mode="json"),
                    "next_branch": validated.action,
                    "stage_durations_ms": _record_duration(state, "plan", dur),
                }

            ready_doc_count = db.execute(
                select(func.count(Document.id)).where(
                    Document.user_id == rt.user_id,
                    Document.status == "ready",
                    Document.deleted_at.is_(None),
                )
            ).scalar_one()

        ablation_spec = get_ablation_spec(rt.system_type)
        plan_effective_snap = (
            {}
            if (ablation_spec is not None and not ablation_spec.state_driven_planning_enabled)
            else (state.get("effective_state_snapshot") or {})
        )
        plan_extraction_res = (
            {}
            if (ablation_spec is not None and not ablation_spec.state_driven_planning_enabled)
            else (state.get("extraction_result") or {})
        )

        try:
            validated_plan, attempts = await generate_validated_aura_plan(
                user_id=rt.user_id,
                user_message=state["user_message_content"],
                effective_snapshot=plan_effective_snap,
                selected_document_ids=list(state.get("selected_document_ids") or []),
                selected_document_titles=dict(state.get("selected_document_titles") or {}),
                ready_document_count=int(ready_doc_count or 0),
                extraction_result=plan_extraction_res,
                adapter=rt.adapter,
                settings=rt.settings,
                generation_config=rt.generation_config,
                cancel_event=rt.cancel_event,
            )
        except OllamaCancelledError as exc:
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db, user_id=rt.user_id, run_id=rt.run_id, attempts=exc.attempts, attempt_offset=0
                )
                db.commit()
            return {"terminal_status": "cancelled"}
        except OllamaAdapterError as exc:
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db, user_id=rt.user_id, run_id=rt.run_id, attempts=exc.attempts, attempt_offset=0
                )
                db.commit()
            return {
                "terminal_status": "failed",
                "error_code": exc.code,
                "error_message": exc.message,
            }

        plan_dict = validated_plan.model_dump(mode="json")
        with rt.session_factory() as db:
            rt.check_guardrails(db)
            _persist_telemetry_calls(
                db, user_id=rt.user_id, run_id=rt.run_id, attempts=attempts, attempt_offset=0
            )
            run = db.get(Run, rt.run_id)
            if run is not None:
                run.plan_record = plan_dict
            append_run_event(
                db,
                user_id=rt.user_id,
                run_id=rt.run_id,
                attempt_number=rt.attempt_number,
                event_type="plan_ready",
                stage="plan",
                payload=plan_dict,
                commit=False,
            )
            db.commit()

        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed("plan", dur, {"action": validated_plan.action, "fallback_used": validated_plan.fallback_used})
        return {
            "plan": plan_dict,
            "next_branch": validated_plan.action,
            "stage_durations_ms": _record_duration(state, "plan", dur),
        }

    async def act_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        rt.emit_stage_started("act")

        plan_obj = AuraValidatedPlan.model_validate(state["plan"])
        with rt.session_factory() as db:
            user, _, run = rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

            if plan_obj.action == "calculator":
                expr = str(plan_obj.validated_arguments.get("expression") or "")
                calc_res, tool_rec = evaluate_calculator(expr, run_id=rt.run_id)
                records = [tool_rec.model_dump(mode="json")]
                rag_dict = None
            elif plan_obj.action == "document_rag":
                query_text = str(plan_obj.validated_arguments.get("query") or state["user_message_content"])
                sel_ids = [uuid.UUID(d) for d in plan_obj.selected_document_ids] if plan_obj.selected_document_ids else None
                rag_res, tool_rec = await retrieve_document_chunks(
                    db,
                    user=user,
                    query=query_text,
                    selected_document_ids=sel_ids,
                    settings=rt.settings,
                    embedding_service=rt.embedding_service,
                    run_id=rt.run_id,
                )
                records = [tool_rec.model_dump(mode="json")]
                rag_dict = rag_res.model_dump(mode="json")
            else:
                records = []
                rag_dict = None

            run.tool_results = records
            for rec in records:
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="tool_result",
                    stage="act",
                    payload=rec,
                    commit=False,
                )
            db.commit()

        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed("act", dur, {"tool": plan_obj.tool_name, "count": len(records)})
        return {
            "tool_records": records,
            "rag_result": rag_dict,
            "stage_durations_ms": _record_duration(state, "act", dur),
        }

    async def respond_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        plan_obj = AuraValidatedPlan.model_validate(state["plan"])
        rag_raw = state.get("rag_result")
        rag_obj = DocumentRagResult.model_validate(rag_raw) if isinstance(rag_raw, dict) else None

        is_buffered_rag = bool(plan_obj.action == "document_rag" and rag_obj and rag_obj.matches)
        rt.emit_stage_started(
            "respond",
            {"mode": "buffered_citation_validation" if is_buffered_rag else "streaming"},
        )

        with rt.session_factory() as db:
            user, _, _ = rt.check_guardrails(db)
            if rt.is_cancellation_requested(db):
                return {"terminal_status": "cancelled"}

        gen_cfg = FrozenGenerationConfig.from_run_config(
            rt.generation_config,
            settings=rt.settings,
        )

        # Deterministic clarification without extra unnecessary tokens
        if plan_obj.action == "clarification":
            clar_text = str(
                plan_obj.validated_arguments.get("clarification_question")
                or "Could you clarify what preference or topic you would like me to address?"
            )
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="text_delta",
                    stage="respond",
                    payload={"delta": clar_text, "offset": 0},
                    commit=True,
                )
            dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
            rt.emit_stage_completed("respond", dur, {"done_reason": "stop", "mode": "clarification"})
            return {
                "assistant_text": clar_text,
                "done_reason": "stop",
                "is_truncated": False,
                "stage_durations_ms": _record_duration(state, "respond", dur),
            }

        # Document RAG no-relevant-evidence short-circuit (0 hallucinated tokens)
        if plan_obj.action == "document_rag" and (rag_obj is None or rag_obj.insufficient_evidence or not rag_obj.matches):
            reason = rag_obj.insufficient_reason if rag_obj else None
            syn = build_no_evidence_rag_outcome(reason)
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="text_delta",
                    stage="respond",
                    payload={"delta": syn.final_text, "offset": 0},
                    commit=True,
                )
            dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
            rt.emit_stage_completed(
                "respond",
                dur,
                {
                    "done_reason": syn.done_reason,
                    "rag_outcome": syn.rag_outcome,
                    "failure_reason_code": syn.failure_reason_code,
                    "insufficient_evidence": True,
                },
            )
            return {
                "assistant_text": syn.final_text,
                "cited_source_ids": [],
                "rag_outcome": syn.rag_outcome,
                "failure_reason_code": syn.failure_reason_code,
                "done_reason": syn.done_reason,
                "is_truncated": syn.is_truncated,
                "stage_durations_ms": _record_duration(state, "respond", dur),
            }

        # Document RAG grounded synthesis + canonical citation verification (buffered before presenting citations!)
        if is_buffered_rag and rag_obj is not None:
            evidence_str, valid_ids = format_document_evidence(rag_obj)
            recent_lines = [
                f"{item['role'].upper()}: {item['content'][:300]}"
                for item in (state.get("recent_history") or [])
            ]
            recent_block = "\n".join(recent_lines) if recent_lines else None
            rag_msgs = build_grounded_rag_messages(
                plan=plan_obj,
                user_query=state["user_message_content"],
                evidence_str=evidence_str,
                valid_ids=valid_ids,
                recent_history_block=recent_block,
            )
            budget_preview = apply_context_budget(
                system_instructions=rag_msgs[0].content,
                current_request=rag_msgs[1].content,
                optional_segments=[],
                settings=rt.settings,
                num_ctx_override=gen_cfg.num_ctx,
                max_output_override=gen_cfg.num_predict,
            )
            try:
                syn = await synthesize_and_verify_grounded_rag_answer(
                    adapter=rt.adapter,
                    user_id=rt.user_id,
                    messages=rag_msgs,
                    valid_ids=valid_ids,
                    config=gen_cfg,
                    schema_version=AURA_RESPOND_PROMPT_VERSION,
                    settings=rt.settings,
                    cancel_event=rt.cancel_event,
                )
            except OllamaCancelledError as exc:
                with rt.session_factory() as db:
                    rt.check_guardrails(db)
                    _persist_telemetry_calls(
                        db, user_id=rt.user_id, run_id=rt.run_id, attempts=exc.attempts, attempt_offset=0
                    )
                    db.commit()
                return {"terminal_status": "cancelled"}

            budget_dict = {
                "num_ctx": budget_preview.num_ctx,
                "available_input_tokens": budget_preview.available_input_tokens,
                "estimated_input_tokens": budget_preview.estimated_input_tokens,
                "kept_segments": [s.segment_id for s in budget_preview.kept_segments],
                "trimmed_segments": [],
            }
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db, user_id=rt.user_id, run_id=rt.run_id, attempts=syn.attempts, attempt_offset=0
                )
                run = db.get(Run, rt.run_id)
                if run is not None:
                    run.context_budget_json = budget_dict
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="text_delta",
                    stage="respond",
                    payload={"delta": syn.final_text, "offset": 0},
                    commit=False,
                )
                db.commit()

            dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
            rt.emit_stage_completed(
                "respond",
                dur,
                {
                    "done_reason": syn.done_reason,
                    "is_truncated": syn.is_truncated,
                    "cited_count": len(syn.cited_source_ids),
                    "rag_outcome": syn.rag_outcome,
                    "failure_reason_code": syn.failure_reason_code,
                    "citation_repair_attempted": syn.citation_repair_attempted,
                    "citation_repair_succeeded": syn.citation_repair_succeeded,
                },
            )
            res_payload: dict[str, Any] = {
                "assistant_text": syn.final_text,
                "cited_source_ids": syn.cited_source_ids,
                "invalid_citations_detected": syn.invalid_citations_detected,
                "citation_repair_attempted": syn.citation_repair_attempted,
                "citation_repair_succeeded": syn.citation_repair_succeeded,
                "rag_outcome": syn.rag_outcome,
                "failure_reason_code": syn.failure_reason_code,
                "context_budget": budget_dict,
                "done_reason": syn.done_reason,
                "is_truncated": syn.is_truncated,
                "stage_durations_ms": _record_duration(state, "respond", dur),
            }
            if syn.terminal_status == "failed":
                res_payload["terminal_status"] = "failed"
                res_payload["error_code"] = syn.error_code
                res_payload["error_message"] = syn.error_message
            return res_payload

        # Direct or Calculator streaming answer under common ContextBudget
        tool_records = state.get("tool_records") or []
        has_calc = plan_obj.action == "calculator" and len(tool_records) > 0
        sys_instructions = build_aura_system_instructions(plan=plan_obj, has_calculator_result=has_calc)

        optional_segments: list[ContextSegment] = []
        eff_fields = (state.get("effective_state_snapshot") or {}).get("fields") or {}
        if eff_fields:
            optional_segments.append(
                ContextSegment(
                    segment_id="effective_state",
                    kind="state_summary",
                    label="EFFECTIVE_STATE",
                    content=json.dumps(eff_fields, ensure_ascii=False),
                    priority=100,
                )
            )
        if has_calc:
            calc_payload = tool_records[0].get("result", {})
            optional_segments.append(
                ContextSegment(
                    segment_id="calculator_result",
                    kind="other",
                    label="CALCULATOR_TOOL_RESULT",
                    content=json.dumps(calc_payload, ensure_ascii=False),
                    priority=95,
                )
            )
        for item in state.get("recent_history") or []:
            optional_segments.append(
                ContextSegment(
                    segment_id=f"history:{item['sequence_num']}",
                    kind="recent_history",
                    label="RECENT_HISTORY",
                    content=f"{item['role'].upper()} (turn #{item['sequence_num']}): {item['content']}",
                    priority=70,
                )
            )
        for mem in state.get("retrieved_memory") or []:
            optional_segments.append(
                ContextSegment(
                    segment_id=f"memory:{mem['memory_chunk_id']}",
                    kind="retrieved_memory",
                    label="RETRIEVED_MEMORY",
                    content=f"{mem['role'].upper()} (sim={mem['cosine_similarity']:.2f}): {mem['excerpt']}",
                    priority=50,
                )
            )

        budgeted = apply_context_budget(
            system_instructions=sys_instructions,
            current_request=state["user_message_content"],
            optional_segments=optional_segments,
            settings=rt.settings,
            num_ctx_override=gen_cfg.num_ctx,
            max_output_override=gen_cfg.num_predict,
        )
        budget_dict = {
            "num_ctx": budgeted.num_ctx,
            "max_output_tokens": budgeted.max_output_tokens,
            "available_input_tokens": budgeted.available_input_tokens,
            "estimated_input_tokens": budgeted.estimated_input_tokens,
            "kept_segments": [
                {"segment_id": s.segment_id, "kind": s.kind, "label": s.label}
                for s in budgeted.kept_segments
            ],
            "trimmed_segments": [
                {
                    "segment_id": t.segment_id,
                    "kind": t.kind,
                    "estimated_tokens": t.estimated_tokens,
                    "reason": t.reason,
                }
                for t in budgeted.trimmed_segments
            ],
        }

        messages = build_response_messages(budgeted)
        delta_buf: list[str] = []
        full_parts: list[str] = []
        emitted_offset = 0
        last_flush = time.monotonic()
        done_reason = "stop"
        final_attempts: list[OllamaCallTelemetry] = []

        def _flush_deltas(force: bool = False) -> None:
            nonlocal emitted_offset, last_flush
            if not delta_buf:
                return
            joined = "".join(delta_buf)
            elapsed_ms = (time.monotonic() - last_flush) * 1000.0
            if not force and len(joined) < rt.settings.aura_stream_flush_chars and elapsed_ms < rt.settings.aura_stream_flush_interval_ms:
                return
            delta_buf.clear()
            last_flush = time.monotonic()
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                append_run_event(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempt_number=rt.attempt_number,
                    event_type="text_delta",
                    stage="respond",
                    payload={"delta": joined, "offset": emitted_offset},
                    commit=True,
                )
            emitted_offset += len(joined)

        async def _poll_cancel_loop() -> None:
            while not rt.cancel_event.is_set():
                await asyncio.sleep(0.15)
                try:
                    with rt.session_factory() as db:
                        if rt.is_cancellation_requested(db):
                            break
                except Exception:
                    break

        stream_terminal_error: tuple[str, str] | None = None
        stream_cancelled = False

        poll_task = asyncio.create_task(_poll_cancel_loop())
        try:
            async for ev in rt.adapter.stream_chat(
                user_id=rt.user_id,
                messages=messages,
                purpose="answer",
                config=gen_cfg,
                schema_or_prompt_version=AURA_RESPOND_PROMPT_VERSION,
                settings=rt.settings,
                cancel_event=rt.cancel_event,
            ):
                if ev.type == "delta" and ev.text_delta:
                    delta_buf.append(ev.text_delta)
                    full_parts.append(ev.text_delta)
                    _flush_deltas(force=False)
                elif ev.type == "completed":
                    _flush_deltas(force=True)
                    done_reason = ev.done_reason or "stop"
                    if ev.telemetry is not None:
                        final_attempts.append(ev.telemetry)
                elif ev.type == "cancelled":
                    _flush_deltas(force=True)
                    if ev.telemetry is not None:
                        final_attempts.append(ev.telemetry)
                    stream_cancelled = True
                    break
                elif ev.type == "failed":
                    _flush_deltas(force=True)
                    if ev.telemetry is not None:
                        final_attempts.append(ev.telemetry)
                    stream_terminal_error = (
                        ev.error_code or "OLLAMA_STREAM_FAILED",
                        ev.error_message or "Model generation failed during streaming.",
                    )
                    break
        except OllamaCancelledError as exc:
            _flush_deltas(force=True)
            final_attempts.extend(exc.attempts)
            stream_cancelled = True
        except OllamaAdapterError as exc:
            _flush_deltas(force=True)
            final_attempts.extend(exc.attempts)
            stream_terminal_error = (exc.code, exc.message)
        finally:
            poll_task.cancel()
            try:
                await poll_task
            except (asyncio.CancelledError, Exception):
                pass

        if stream_cancelled:
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempts=final_attempts,
                    attempt_offset=0,
                )
                run = db.get(Run, rt.run_id)
                if run is not None:
                    run.context_budget_json = budget_dict
                db.commit()
            return {
                "assistant_text": "".join(full_parts),
                "context_budget": budget_dict,
                "terminal_status": "cancelled",
                "done_reason": "cancelled",
            }

        if stream_terminal_error is not None:
            err_c, err_m = stream_terminal_error
            with rt.session_factory() as db:
                rt.check_guardrails(db)
                _persist_telemetry_calls(
                    db,
                    user_id=rt.user_id,
                    run_id=rt.run_id,
                    attempts=final_attempts,
                    attempt_offset=0,
                )
                run = db.get(Run, rt.run_id)
                if run is not None:
                    run.context_budget_json = budget_dict
                db.commit()
            return {
                "assistant_text": "".join(full_parts),
                "context_budget": budget_dict,
                "terminal_status": "failed",
                "error_code": err_c,
                "error_message": err_m,
                "done_reason": "error",
            }

        with rt.session_factory() as db:
            rt.check_guardrails(db)
            _persist_telemetry_calls(
                db,
                user_id=rt.user_id,
                run_id=rt.run_id,
                attempts=final_attempts,
                attempt_offset=0,
            )
            run = db.get(Run, rt.run_id)
            if run is not None:
                run.context_budget_json = budget_dict
            db.commit()

        is_trunc = done_reason == "length"
        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        rt.emit_stage_completed("respond", dur, {"done_reason": done_reason, "is_truncated": is_trunc})
        return {
            "assistant_text": "".join(full_parts),
            "context_budget": budget_dict,
            "done_reason": done_reason,
            "is_truncated": is_trunc,
            "stage_durations_ms": _record_duration(state, "respond", dur),
        }

    async def finalize_node(state: AuraGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        rt.emit_stage_started("finalize")

        raw_status = state.get("terminal_status") or "running"
        final_status = raw_status if raw_status in ("failed", "cancelled") else "completed"
        assistant_text = (state.get("assistant_text") or "").strip()
        is_truncated = bool(state.get("is_truncated", False))
        done_reason = state.get("done_reason") or (
            "cancelled" if final_status == "cancelled" else ("error" if final_status == "failed" else "stop")
        )

        # Record canonical RAG citation provenance & failure taxonomy in tool_records cleanly
        cited_source_ids = list(state.get("cited_source_ids") or [])
        plan_dict = dict(state.get("plan") or {})
        tool_records = list(state.get("tool_records") or [])
        if tool_records and tool_records[0].get("tool_name") == "document_rag":
            rec0 = dict(tool_records[0])
            res0 = dict(rec0.get("result") or {})
            rag_outcome = state.get("rag_outcome")
            fail_code = state.get("failure_reason_code")
            if rag_outcome is not None:
                res0["rag_outcome"] = rag_outcome
                res0["failure_reason_code"] = fail_code
                res0["insufficient_evidence"] = rag_outcome in (
                    "no_relevant_evidence_retrieved",
                    "evidence_insufficient_for_question",
                )
            res0["citation_granularity"] = "answer_level"
            res0["cited_source_ids"] = cited_source_ids
            res0["invalid_citations_detected"] = list(state.get("invalid_citations_detected") or [])
            res0["citation_repair_attempted"] = bool(state.get("citation_repair_attempted", False))
            res0["citation_repair_succeeded"] = bool(state.get("citation_repair_succeeded", False))
            rec0["result"] = res0
            tool_records[0] = rec0

        created_msg_ids: list[uuid.UUID] = []
        should_index_immediately = False
        user_msg_uuid = uuid.UUID(state["user_message_id"])

        with rt.session_factory() as db:
            acquire_user_state_lock(db, rt.user_id)
            user, conv, run = rt.check_guardrails(db)

            # Determine message status & content cleanly
            msg_status = (
                "completed"
                if final_status == "completed"
                else ("cancelled" if final_status == "cancelled" else "error")
            )
            display_content = assistant_text
            if final_status == "cancelled" and not display_content:
                display_content = "Generation stopped before completion."
            elif final_status == "failed" and not display_content:
                display_content = state.get("error_message") or "Turn generation failed."

            # Update existing assistant message on retry, or create a new sequential assistant message once
            asst_msg: Message | None = None
            if run.assistant_message_id is not None:
                asst_msg = db.execute(
                    select(Message).where(
                        Message.id == run.assistant_message_id,
                        Message.user_id == rt.user_id,
                    )
                ).scalar_one_or_none()
            if asst_msg is None:
                max_seq = db.execute(
                    select(func.coalesce(func.max(Message.sequence_num), 0)).where(
                        Message.conversation_id == conv.id,
                        Message.user_id == rt.user_id,
                    )
                ).scalar_one()
                asst_msg = Message(
                    user_id=rt.user_id,
                    conversation_id=conv.id,
                    run_id=run.id,
                    role="assistant",
                    content=display_content,
                    sequence_num=int(max_seq) + 1,
                    status=msg_status,
                    state_extraction_eligible=(final_status == "completed"),
                    is_diagnostic=False,
                    is_truncated=is_truncated,
                    error_code=state.get("error_code") if final_status == "failed" else None,
                    error_message=state.get("error_message") if final_status == "failed" else None,
                )
                db.add(asst_msg)
                db.flush()
            else:
                asst_msg.content = display_content
                asst_msg.status = msg_status
                asst_msg.state_extraction_eligible = final_status == "completed"
                asst_msg.is_truncated = is_truncated
                asst_msg.error_code = state.get("error_code") if final_status == "failed" else None
                asst_msg.error_message = state.get("error_message") if final_status == "failed" else None

            run.assistant_message_id = asst_msg.id
            run.status = final_status
            run.done_reason = done_reason
            run.finished_at = _utc_now()
            run.error_code = state.get("error_code") if final_status == "failed" else None
            run.error_message = state.get("error_message") if final_status == "failed" else None
            if tool_records:
                run.tool_results = tool_records
            if plan_dict:
                durations = dict(state.get("stage_durations_ms") or {})
                durations["finalize"] = max(0, int(round((time.perf_counter() - t0) * 1000)))
                plan_dict = {**plan_dict, "stage_durations_ms": durations}
                run.plan_record = plan_dict

            # Aggregate cumulative ModelCall totals across ALL calls and retries for this Run
            all_calls = list(
                db.execute(
                    select(ModelCall).where(ModelCall.run_id == run.id, ModelCall.user_id == rt.user_id)
                ).scalars()
            )
            if all_calls:
                p_vals = [c.prompt_tokens for c in all_calls if c.prompt_tokens is not None]
                c_vals = [c.completion_tokens for c in all_calls if c.completion_tokens is not None]
                run.prompt_tokens = sum(p_vals) if p_vals else None
                run.completion_tokens = sum(c_vals) if c_vals else None
                run.total_tokens = (
                    (run.prompt_tokens or 0) + (run.completion_tokens or 0)
                    if (run.prompt_tokens is not None or run.completion_tokens is not None)
                    else None
                )
                run.accounting_complete = all(c.accounting_complete for c in all_calls)
                run.queue_wait_ms = sum(c.queue_wait_ms or 0 for c in all_calls)
                run.model_digest = next((c.model_digest for c in reversed(all_calls) if c.model_digest), run.model_digest)
            else:
                run.prompt_tokens = 0
                run.completion_tokens = 0
                run.total_tokens = 0
                run.accounting_complete = True
                run.queue_wait_ms = 0

            run.latency_ms = max(0, int(round((time.monotonic() - rt.start_mono) * 1000)))
            conv.updated_at = _utc_now()

            # Expire turn-scoped items bound to this user message
            expire_turn_scoped_items_for_turn(
                db, user_id=rt.user_id, turn_id=user_msg_uuid
            )

            # Queue durable message indexing job atomically in the SAME transaction if completed & eligible
            index_job: Job | None = None
            elig = evaluate_user_capture_eligibility(user)
            if (
                final_status == "completed"
                and elig.can_write_memory_embedding
                and user.memory_generation == run.memory_generation_at_start
            ):
                created_msg_ids = [user_msg_uuid, asst_msg.id]
                index_job = Job(
                    user_id=rt.user_id,
                    job_type="index_messages",
                    run_id=run.id,
                    payload_json={
                        "conversation_id": str(conv.id),
                        "message_ids": [str(mid) for mid in created_msg_ids],
                        "expected_memory_generation": user.memory_generation,
                    },
                    status="pending",
                    stage="queued",
                    attempts=0,
                    max_attempts=rt.settings.worker_max_attempts,
                    fencing_token=0,
                    run_after=_utc_now(),
                )
                db.add(index_job)
                should_index_immediately = True

            term_event = "completed" if final_status == "completed" else final_status
            append_run_event(
                db,
                user_id=rt.user_id,
                run_id=rt.run_id,
                attempt_number=rt.attempt_number,
                event_type=term_event,
                stage="finalize",
                payload={
                    "status": final_status,
                    "done_reason": done_reason,
                    "is_truncated": is_truncated,
                    "assistant_message_id": str(asst_msg.id),
                    "total_tokens": run.total_tokens,
                    "accounting_complete": run.accounting_complete,
                    "error_code": run.error_code,
                    "error_message": run.error_message,
                },
                commit=False,
            )
            db.commit()
            index_job_id = index_job.id if index_job is not None else None
            asst_msg_id_str = str(asst_msg.id)

        # Immediately execute the queued message indexing (or leave pending for worker if interrupted)
        if should_index_immediately and created_msg_ids and index_job_id is not None:
            try:
                with rt.session_factory() as db:
                    user, conv, run = rt.check_guardrails(db)
                    if user.memory_generation == run.memory_generation_at_start:
                        for mid in created_msg_ids:
                            msg_row = db.execute(
                                select(Message).where(Message.id == mid, Message.user_id == rt.user_id)
                            ).scalar_one_or_none()
                            if msg_row is not None:
                                await index_message_for_memory(
                                    db,
                                    user=user,
                                    conversation=conv,
                                    message=msg_row,
                                    settings=rt.settings,
                                    embedding_service=rt.embedding_service,
                                    allow_diagnostic=False,
                                )
                    job_row = db.get(Job, index_job_id)
                    if job_row is not None:
                        job_row.status = "completed"
                        job_row.stage = "completed"
                        job_row.finished_at = _utc_now()
                        db.commit()
            except Exception:
                # Durable index_messages job stays pending for worker recovery!
                pass

        return {
            "finalized": True,
            "terminal_status": final_status,
            "assistant_message_id": asst_msg_id_str,
        }

    def _route_linear_or_terminal(next_node: str):
        def _router(state: AuraGraphState) -> str:
            if state.get("terminal_status") in TERMINAL_OR_CONTROL_STOP:
                return "finalize"
            return next_node
        return _router

    def _route_after_plan(state: AuraGraphState) -> str:
        if state.get("terminal_status") in TERMINAL_OR_CONTROL_STOP:
            return "finalize"
        branch = state.get("next_branch") or "direct"
        if branch in ("calculator", "document_rag"):
            return "act"
        return "respond"

    builder = StateGraph(AuraGraphState)
    builder.add_node("extract", extract_node)
    builder.add_node("update_state", update_state_node)
    builder.add_node("retrieve", retrieve_node)
    builder.add_node("plan", plan_node)
    builder.add_node("act", act_node)
    builder.add_node("respond", respond_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "extract")
    builder.add_conditional_edges(
        "extract",
        _route_linear_or_terminal("update_state"),
        {"update_state": "update_state", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "update_state",
        _route_linear_or_terminal("retrieve"),
        {"retrieve": "retrieve", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "retrieve",
        _route_linear_or_terminal("plan"),
        {"plan": "plan", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "plan",
        _route_after_plan,
        {"act": "act", "respond": "respond", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "act",
        _route_linear_or_terminal("respond"),
        {"respond": "respond", "finalize": "finalize"},
    )
    builder.add_edge("respond", "finalize")
    builder.add_edge("finalize", END)

    return builder.compile(name=AURA_GRAPH_VERSION)


async def execute_aura_run(
    session_factory: sessionmaker[Session],
    *,
    run_id: uuid.UUID,
    adapter: OllamaAdapter,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    job_id: uuid.UUID | None = None,
    expected_fencing_token: int | None = None,
    stage_hook: Any = None,
) -> AuraGraphState:
    """Execute one persisted AURA turn `Run` through the compiled 7-stage LangGraph pipeline."""
    emb = embedding_service or get_embedding_service(settings)
    with session_factory() as db:
        run = db.execute(
            select(Run).where(Run.id == run_id).with_for_update()
        ).scalar_one_or_none()
        if run is None or run.conversation_id is None or run.user_message_id is None:
            raise ResourceGoneError("Run or source message missing.")
        if job_id is not None and expected_fencing_token is not None:
            job = db.execute(
                select(Job).where(Job.id == job_id, Job.user_id == run.user_id).with_for_update()
            ).scalar_one_or_none()
            if job is None or job.fencing_token != expected_fencing_token or job.status == "cancelled":
                raise StaleWorkerFencedError("Worker lease superseded or cancelled before execution.")
        if run.status in ("completed", "failed", "cancelled"):
            raise StaleWorkerFencedError(f"Run is already terminal ({run.status}).")
        user = db.execute(select(User).where(User.id == run.user_id)).scalar_one_or_none()
        if user is None or not user.is_active:
            raise ResourceGoneError("Account inactive.")
        msg = db.execute(
            select(Message).where(Message.id == run.user_message_id, Message.user_id == run.user_id)
        ).scalar_one_or_none()
        if msg is None:
            raise ResourceGoneError("User message missing.")

        sel_doc_ids = [str(d) for d in (run.selected_document_ids or [])]
        doc_titles: dict[str, str] = {}
        if sel_doc_ids:
            docs = db.execute(
                select(Document).where(
                    Document.user_id == run.user_id,
                    Document.id.in_([uuid.UUID(d) for d in sel_doc_ids]),
                )
            ).scalars()
            doc_titles = {str(d.id): d.filename for d in docs}

        run.status = "running"
        if run.started_at is None:
            run.started_at = _utc_now()
        db.commit()

        initial_state: AuraGraphState = {
            "user_id": str(run.user_id),
            "conversation_id": str(run.conversation_id),
            "task_id": str(run.task_id) if run.task_id else None,
            "user_message_id": str(msg.id),
            "user_message_content": msg.content,
            "user_sequence_num": msg.sequence_num,
            "run_id": str(run.id),
            "attempt_number": run.attempt_count,
            "selected_document_ids": sel_doc_ids,
            "selected_document_titles": doc_titles,
            "memory_generation_at_start": run.memory_generation_at_start,
            "terminal_status": "running",
            "stage_durations_ms": {},
            "cited_source_ids": [],
            "invalid_citations_detected": [],
            "citation_repair_attempted": False,
            "citation_repair_succeeded": False,
            "finalized": False,
        }
        rt = _GraphRuntime(
            session_factory=session_factory,
            user_id=run.user_id,
            conversation_id=run.conversation_id,
            run_id=run.id,
            attempt_number=run.attempt_count,
            settings=settings,
            adapter=adapter,
            embedding_service=emb,
            system_type=run.system_type,
            job_id=job_id,
            expected_fencing_token=expected_fencing_token,
            generation_config=dict(run.generation_config or {}),
            stage_hook=stage_hook,
        )

    compiled = _build_compiled_graph(rt)
    try:
        result = await compiled.ainvoke(
            initial_state,
            config={"recursion_limit": settings.aura_graph_recursion_limit},
        )
        return result
    except (StaleWorkerFencedError, ResourceGoneError):
        raise
    except Exception as exc:
        # Unhandled graph error -> transition Run & assistant message cleanly once if not yet finalized
        try:
            with session_factory() as db:
                rt.check_guardrails(db)
                run = db.get(Run, rt.run_id)
                if run is not None and run.status not in ("completed", "failed", "cancelled"):
                    fallback_state: AuraGraphState = {
                        **initial_state,
                        "terminal_status": "failed",
                        "error_code": "AURA_GRAPH_ERROR",
                        "error_message": str(exc)[:400],
                    }
                    # Persist terminal failure record cleanly
                    run.status = "failed"
                    run.done_reason = "error"
                    run.error_code = "AURA_GRAPH_ERROR"
                    run.error_message = str(exc)[:400]
                    run.finished_at = _utc_now()
                    append_run_event(
                        db,
                        user_id=rt.user_id,
                        run_id=rt.run_id,
                        attempt_number=rt.attempt_number,
                        event_type="failed",
                        stage="finalize",
                        payload={"status": "failed", "error_code": run.error_code, "error_message": run.error_message},
                        commit=False,
                    )
                    db.commit()
                    return fallback_state
        except Exception:
            pass
        raise
