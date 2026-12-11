"""Shared execution pipeline for baselines S1-S4 reusing AURA tools, streaming, and telemetry."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.contracts import (
    AURA_RESPOND_PROMPT_VERSION,
    AuraValidatedPlan,
)
from app.agent.events import append_run_event
from app.agent.graph import (
    ResourceGoneError,
    StaleWorkerFencedError,
    _persist_telemetry_calls,
)
from app.agent.planner import generate_validated_baseline_plan
from app.agent.prompts import (
    build_baseline_grounded_rag_messages,
    build_baseline_system_instructions,
    build_response_messages,
)
from app.baselines.context import get_baseline_policy
from app.baselines.contracts import BaselineContextBundle
from app.core.config import Settings
from app.db.coordination import acquire_user_state_lock
from app.db.models import (
    Conversation,
    Document,
    Job,
    Message,
    ModelCall,
    Run,
    User,
)
from app.models.context_budget import ContextSegment, apply_context_budget
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaAdapterError,
    OllamaCallTelemetry,
    OllamaCancelledError,
)
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service
from app.retrieval.memory import index_message_for_memory
from app.services.memory_eligibility import evaluate_user_capture_eligibility
from app.tools.calculator import evaluate_calculator
from app.tools.document_rag import (
    DocumentRagResult,
    build_no_evidence_rag_outcome,
    format_document_evidence,
    retrieve_document_chunks,
    synthesize_and_verify_grounded_rag_answer,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _BaselineRuntime:
    session_factory: sessionmaker[Session]
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    system_type: str
    attempt_number: int
    settings: Settings
    adapter: OllamaAdapter
    embedding_service: SentenceTransformerEmbeddingService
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

    def emit_stage_completed(
        self, stage: str, duration_ms: int, extra: dict[str, Any] | None = None
    ) -> None:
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


async def execute_baseline_run(
    session_factory: sessionmaker[Session],
    *,
    run_id: uuid.UUID,
    user_id: uuid.UUID,
    settings: Settings,
    adapter: OllamaAdapter,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    job_id: uuid.UUID | None = None,
    expected_fencing_token: int | None = None,
    stage_hook: Any = None,
) -> dict[str, Any]:
    """Execute one S1-S4 baseline run cleanly without ever reading or mutating AURA state."""
    emb = embedding_service or get_embedding_service(settings)
    start_mono = time.monotonic()

    with session_factory() as db:
        user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
        run = db.execute(select(Run).where(Run.id == run_id, Run.user_id == user_id)).scalar_one_or_none()
        if user is None or not user.is_active or run is None:
            return {"status": "aborted", "reason": "RESOURCE_NOT_FOUND"}
        if run.system_type not in ("s1", "s2", "s3", "s4"):
            raise ValueError(f"execute_baseline_run called with non-baseline system_type={run.system_type!r}")
        conv = db.execute(
            select(Conversation).where(
                Conversation.id == run.conversation_id, Conversation.user_id == user_id
            )
        ).scalar_one_or_none()
        if conv is None:
            return {"status": "aborted", "reason": "CONVERSATION_NOT_FOUND"}
        if conv.system_type != run.system_type:
            raise ValueError(
                f"System mismatch between run ({run.system_type}) and conversation ({conv.system_type})."
            )
        user_msg = db.execute(
            select(Message).where(Message.id == run.user_message_id, Message.user_id == user_id)
        ).scalar_one_or_none()
        if user_msg is None:
            return {"status": "aborted", "reason": "USER_MESSAGE_NOT_FOUND"}

        if run.status in ("completed", "cancelled"):
            return {
                "status": run.status,
                "run_id": str(run.id),
                "assistant_message_id": str(run.assistant_message_id) if run.assistant_message_id else None,
            }

        run.status = "running"
        run.started_at = run.started_at or _utc_now()
        run.effective_state_snapshot = None  # Research Invariant: S1-S4 never expose AURA state snapshots
        attempt_number = max(1, int(run.attempt_count or 1))
        user_message_content = user_msg.content
        user_message_id = user_msg.id
        selected_doc_ids = list(run.selected_document_ids or [])
        run_gen_cfg = dict(run.generation_config or {})
        gen_cfg = FrozenGenerationConfig.from_run_config(
            run_gen_cfg,
            settings=settings,
            model_override=run.model_name or None,
        )
        system_type = run.system_type
        db.commit()

    rt = _BaselineRuntime(
        session_factory=session_factory,
        user_id=user_id,
        conversation_id=conv.id,
        run_id=run_id,
        system_type=system_type,
        attempt_number=attempt_number,
        settings=settings,
        adapter=adapter,
        embedding_service=emb,
        job_id=job_id,
        expected_fencing_token=expected_fencing_token,
        generation_config=run_gen_cfg,
        start_mono=start_mono,
        stage_hook=stage_hook,
    )
    policy = get_baseline_policy(system_type)
    stage_durations_ms: dict[str, int] = {}
    terminal_status: str = "running"
    error_code: str | None = None
    error_message: str | None = None
    done_reason: str = "stop"
    is_truncated = False
    assistant_text = ""
    cited_source_ids: list[str] = []
    invalid_citations_detected: list[str] = []
    citation_repair_attempted = False
    citation_repair_succeeded = False
    rag_outcome: str | None = None
    failure_reason_code: str | None = None
    budget_dict: dict[str, Any] = {}
    tool_records: list[dict[str, Any]] = []
    rag_obj: DocumentRagResult | None = None
    calc_summary_text: str | None = None
    plan_obj: AuraValidatedPlan | None = None

    try:
        # 1. Context construction (+ S3 retrieve stage emission cleanly)
        ctx_t0 = time.perf_counter()
        if "retrieve" in policy.executed_stages:
            rt.emit_stage_started("retrieve")

        with rt.session_factory() as db:
            user_row, conv_row, run_row = rt.check_guardrails(db)
            msg_row = db.execute(
                select(Message).where(Message.id == user_message_id, Message.user_id == rt.user_id)
            ).scalar_one()
            bundle: BaselineContextBundle = await policy.build_context(
                db,
                user=user_row,
                conversation=conv_row,
                user_message=msg_row,
                run=run_row,
                settings=rt.settings,
                embedding_service=rt.embedding_service,
            )
            run_row.retrieval_result_json = bundle.retrieval_record
            db.commit()

        if "retrieve" in policy.executed_stages:
            dur = max(0, int(round((time.perf_counter() - ctx_t0) * 1000)))
            stage_durations_ms["retrieve"] = dur
            rt.emit_stage_completed(
                "retrieve",
                dur,
                {
                    "included_count": bundle.retrieval_record.get("included_count", 0),
                    "barrier_indexed": len(bundle.retrieval_record.get("barrier_indexed_message_ids") or []),
                },
            )

        with rt.session_factory() as db:
            if rt.is_cancellation_requested(db):
                terminal_status = "cancelled"

        # 2. Plan / Tool routing stage (sees strictly allowed baseline context only)
        if terminal_status == "running":
            plan_t0 = time.perf_counter()
            rt.emit_stage_started("plan")
            with rt.session_factory() as db:
                user_row, conv_row, run_row = rt.check_guardrails(db)
                if (
                    isinstance(run_row.plan_record, dict)
                    and run_row.plan_record.get("kind") == "aura_response_plan"
                ):
                    plan_obj = AuraValidatedPlan.model_validate(run_row.plan_record)
                    selected_titles: dict[str, str] = {}
                    ready_count = 0
                    reused_plan = True
                else:
                    reused_plan = False
                    selected_titles = {}
                    if selected_doc_ids:
                        doc_rows = db.execute(
                            select(Document.id, Document.filename).where(
                                Document.user_id == rt.user_id,
                                Document.status == "ready",
                                Document.deleted_at.is_(None),
                                Document.id.in_([uuid.UUID(d) for d in selected_doc_ids]),
                            )
                        ).all()
                        for d_id, fname in doc_rows:
                            selected_titles[str(d_id)] = fname
                    ready_count = int(
                        db.execute(
                            select(func.count(Document.id)).where(
                                Document.user_id == rt.user_id,
                                Document.status == "ready",
                                Document.deleted_at.is_(None),
                            )
                        ).scalar_one()
                        or 0
                    )

            if not reused_plan:
                try:
                    plan_obj, plan_attempts = await generate_validated_baseline_plan(
                        system_type=system_type,
                        user_id=rt.user_id,
                        user_message=user_message_content,
                        selected_document_ids=selected_doc_ids,
                        selected_document_titles=selected_titles,
                        ready_document_count=ready_count,
                        context_label=bundle.planner_context_label,
                        context_summary=bundle.planner_context_summary,
                        context_method_version=bundle.context_method_version,
                        adapter=rt.adapter,
                        settings=rt.settings,
                        generation_config=rt.generation_config,
                        cancel_event=rt.cancel_event,
                    )
                    with rt.session_factory() as db:
                        rt.check_guardrails(db)
                        _persist_telemetry_calls(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempts=plan_attempts,
                            attempt_offset=0,
                        )
                        run_row = db.get(Run, rt.run_id)
                        if run_row is not None:
                            run_row.plan_record = plan_obj.model_dump()
                        append_run_event(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempt_number=rt.attempt_number,
                            event_type="plan_ready",
                            stage="plan",
                            payload={
                                "action": plan_obj.action,
                                "tool_name": plan_obj.tool_name,
                                "decision_summary": plan_obj.decision_summary,
                                "planning_method": plan_obj.planning_method,
                                "fallback_used": plan_obj.fallback_used,
                                "fallback_reason": plan_obj.fallback_reason,
                            },
                            commit=True,
                        )
                except OllamaCancelledError as exc:
                    with rt.session_factory() as db:
                        rt.check_guardrails(db)
                        _persist_telemetry_calls(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempts=exc.attempts,
                            attempt_offset=0,
                        )
                        db.commit()
                    terminal_status = "cancelled"
                except OllamaAdapterError as exc:
                    with rt.session_factory() as db:
                        rt.check_guardrails(db)
                        _persist_telemetry_calls(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempts=exc.attempts,
                            attempt_offset=0,
                        )
                        db.commit()
                    terminal_status = "failed"
                    error_code = exc.code
                    error_message = exc.message

            if terminal_status == "running" and plan_obj is not None:
                dur = max(0, int(round((time.perf_counter() - plan_t0) * 1000)))
                stage_durations_ms["plan"] = dur
                rt.emit_stage_completed(
                    "plan",
                    dur,
                    {"action": plan_obj.action, "tool_name": plan_obj.tool_name, "reused": reused_plan},
                )

        # 3. Act stage (shared calculator / document_rag tools)
        if terminal_status == "running" and plan_obj is not None:
            act_t0 = time.perf_counter()
            rt.emit_stage_started("act")

            with rt.session_factory() as db:
                rt.check_guardrails(db)
                if rt.is_cancellation_requested(db):
                    terminal_status = "cancelled"

            if terminal_status == "running":
                if plan_obj.action == "calculator":
                    expr = str(plan_obj.validated_arguments.get("expression") or "")
                    calc_res, tool_rec = evaluate_calculator(expr, run_id=rt.run_id)
                    calc_rec = tool_rec.model_dump(mode="json")
                    tool_records.append(calc_rec)
                    calc_summary_text = json.dumps(calc_res.model_dump(mode="json"), ensure_ascii=False)
                    with rt.session_factory() as db:
                        rt.check_guardrails(db)
                        run_row = db.get(Run, rt.run_id)
                        if run_row is not None:
                            run_row.tool_results = tool_records
                        append_run_event(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempt_number=rt.attempt_number,
                            event_type="tool_result",
                            stage="act",
                            payload=calc_rec,
                            commit=True,
                        )

                elif plan_obj.action == "document_rag":
                    query = str(plan_obj.validated_arguments.get("query") or user_message_content)
                    doc_uuids = [uuid.UUID(d) for d in selected_doc_ids] if selected_doc_ids else None
                    with rt.session_factory() as db:
                        user_row, _, _ = rt.check_guardrails(db)
                        rag_obj, tool_rec = await retrieve_document_chunks(
                            db,
                            user=user_row,
                            query=query,
                            selected_document_ids=doc_uuids,
                            settings=rt.settings,
                            embedding_service=rt.embedding_service,
                            run_id=rt.run_id,
                        )
                        rag_rec = tool_rec.model_dump(mode="json")
                        tool_records.append(rag_rec)
                        run_row = db.get(Run, rt.run_id)
                        if run_row is not None:
                            run_row.tool_results = tool_records
                        append_run_event(
                            db,
                            user_id=rt.user_id,
                            run_id=rt.run_id,
                            attempt_number=rt.attempt_number,
                            event_type="tool_result",
                            stage="act",
                            payload=rag_rec,
                            commit=True,
                        )

            if terminal_status == "running":
                dur = max(0, int(round((time.perf_counter() - act_t0) * 1000)))
                stage_durations_ms["act"] = dur
                rt.emit_stage_completed("act", dur, {"tool_name": plan_obj.tool_name})

        # 4. Respond stage (fair respond-v1.0.1 system template + explicit context segments)
        if terminal_status == "running" and plan_obj is not None:
            resp_t0 = time.perf_counter()
            rt.emit_stage_started("respond")

            with rt.session_factory() as db:
                rt.check_guardrails(db)
                if rt.is_cancellation_requested(db):
                    terminal_status = "cancelled"

            if terminal_status == "running" and plan_obj.action == "clarification":
                clar_q = str(
                    plan_obj.validated_arguments.get("clarification_question")
                    or "Could you provide additional details so I can answer accurately?"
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
                        payload={"delta": clar_q, "offset": 0},
                        commit=True,
                    )
                assistant_text = clar_q
                dur = max(0, int(round((time.perf_counter() - resp_t0) * 1000)))
                stage_durations_ms["respond"] = dur
                rt.emit_stage_completed("respond", dur, {"done_reason": "stop", "clarification": True})

            elif terminal_status == "running" and plan_obj.action == "document_rag" and (
                rag_obj is None or rag_obj.insufficient_evidence or not rag_obj.matches
            ):
                syn = build_no_evidence_rag_outcome(rag_obj.insufficient_reason if rag_obj else None)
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
                assistant_text = syn.final_text
                rag_outcome = syn.rag_outcome
                failure_reason_code = syn.failure_reason_code
                dur = max(0, int(round((time.perf_counter() - resp_t0) * 1000)))
                stage_durations_ms["respond"] = dur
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

            elif terminal_status == "running" and plan_obj.action == "document_rag" and rag_obj is not None:
                evidence_str, valid_ids = format_document_evidence(rag_obj)
                rag_msgs = build_baseline_grounded_rag_messages(
                    system_type=system_type,
                    user_query=user_message_content,
                    evidence_str=evidence_str,
                    valid_ids=valid_ids,
                    optional_context_blocks=bundle.rag_context_blocks,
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
                    terminal_status = "cancelled"
                    done_reason = "cancelled"

                if terminal_status == "running":
                    cited_source_ids = syn.cited_source_ids
                    invalid_citations_detected = syn.invalid_citations_detected
                    citation_repair_attempted = syn.citation_repair_attempted
                    citation_repair_succeeded = syn.citation_repair_succeeded
                    rag_outcome = syn.rag_outcome
                    failure_reason_code = syn.failure_reason_code
                    done_reason = syn.done_reason
                    is_truncated = syn.is_truncated
                    assistant_text = syn.final_text
                    if syn.terminal_status == "failed":
                        terminal_status = "failed"
                        error_code = syn.error_code
                        error_message = syn.error_message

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
                        run_row = db.get(Run, rt.run_id)
                        if run_row is not None:
                            run_row.context_budget_json = budget_dict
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
                    dur = max(0, int(round((time.perf_counter() - resp_t0) * 1000)))
                    stage_durations_ms["respond"] = dur
                    rt.emit_stage_completed(
                        "respond",
                        dur,
                        {
                            "done_reason": syn.done_reason,
                            "is_truncated": syn.is_truncated,
                            "cited_count": len(cited_source_ids),
                            "rag_outcome": syn.rag_outcome,
                            "failure_reason_code": syn.failure_reason_code,
                            "citation_repair_attempted": citation_repair_attempted,
                            "citation_repair_succeeded": citation_repair_succeeded,
                        },
                    )

            elif terminal_status == "running":
                # Standard streamed response (direct or calculator-assisted)
                sys_instructions = build_baseline_system_instructions(
                    system_type=system_type,
                    has_calculator_result=bool(calc_summary_text),
                )
                optional_segments: list[ContextSegment] = [
                    spec.to_context_segment() for spec in bundle.segments
                ]
                if calc_summary_text:
                    optional_segments.append(
                        ContextSegment(
                            segment_id="calculator_result",
                            kind="other",
                            label="CALCULATOR_TOOL_RESULT",
                            content=calc_summary_text,
                            priority=100,
                        )
                    )
                budgeted = apply_context_budget(
                    system_instructions=sys_instructions,
                    current_request=user_message_content,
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
                final_attempts: list[OllamaCallTelemetry] = []
                stream_terminal_error: tuple[str, str] | None = None
                stream_cancelled = False

                def _flush_deltas(force: bool = False) -> None:
                    nonlocal emitted_offset, last_flush
                    if not delta_buf:
                        return
                    joined = "".join(delta_buf)
                    elapsed_ms = (time.monotonic() - last_flush) * 1000.0
                    if (
                        not force
                        and len(joined) < rt.settings.aura_stream_flush_chars
                        and elapsed_ms < rt.settings.aura_stream_flush_interval_ms
                    ):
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

                with rt.session_factory() as db:
                    rt.check_guardrails(db)
                    _persist_telemetry_calls(
                        db,
                        user_id=rt.user_id,
                        run_id=rt.run_id,
                        attempts=final_attempts,
                        attempt_offset=0,
                    )
                    run_row = db.get(Run, rt.run_id)
                    if run_row is not None:
                        run_row.context_budget_json = budget_dict
                    db.commit()

                assistant_text = "".join(full_parts)
                if stream_cancelled:
                    terminal_status = "cancelled"
                    done_reason = "cancelled"
                elif stream_terminal_error is not None:
                    terminal_status = "failed"
                    error_code, error_message = stream_terminal_error
                    done_reason = "error"
                else:
                    is_truncated = done_reason == "length"
                    dur = max(0, int(round((time.perf_counter() - resp_t0) * 1000)))
                    stage_durations_ms["respond"] = dur
                    rt.emit_stage_completed(
                        "respond",
                        dur,
                        {"done_reason": done_reason, "is_truncated": is_truncated},
                    )

        # 5. Finalize stage (runs for completed, failed, OR cancelled)
        fin_t0 = time.perf_counter()
        rt.emit_stage_started("finalize")
        final_status = terminal_status if terminal_status in ("failed", "cancelled") else "completed"
        clean_text = assistant_text.strip()
        final_done_reason = done_reason or (
            "cancelled" if final_status == "cancelled" else ("error" if final_status == "failed" else "stop")
        )
        if tool_records and tool_records[0].get("tool_name") == "document_rag":
            rec0 = dict(tool_records[0])
            res0 = dict(rec0.get("result") or {})
            if rag_outcome is not None:
                res0["rag_outcome"] = rag_outcome
                res0["failure_reason_code"] = failure_reason_code
                res0["insufficient_evidence"] = rag_outcome in (
                    "no_relevant_evidence_retrieved",
                    "evidence_insufficient_for_question",
                )
            res0["citation_granularity"] = "answer_level"
            res0["cited_source_ids"] = cited_source_ids
            res0["invalid_citations_detected"] = invalid_citations_detected
            res0["citation_repair_attempted"] = citation_repair_attempted
            res0["citation_repair_succeeded"] = citation_repair_succeeded
            rec0["result"] = res0
            tool_records[0] = rec0

        plan_dict = plan_obj.model_dump() if plan_obj is not None else {}
        created_msg_ids: list[uuid.UUID] = []
        should_index_immediately = False
        index_job_id: uuid.UUID | None = None

        with rt.session_factory() as db:
            acquire_user_state_lock(db, rt.user_id)
            user_row, conv_row, run_row = rt.check_guardrails(db)

            msg_status = (
                "completed"
                if final_status == "completed"
                else ("cancelled" if final_status == "cancelled" else "error")
            )
            display_content = clean_text
            if final_status == "cancelled" and not display_content:
                display_content = "Generation stopped before completion."
            elif final_status == "failed" and not display_content:
                display_content = error_message or "Turn generation failed."

            asst_msg: Message | None = None
            if run_row.assistant_message_id is not None:
                asst_msg = db.execute(
                    select(Message).where(
                        Message.id == run_row.assistant_message_id,
                        Message.user_id == rt.user_id,
                    )
                ).scalar_one_or_none()
            if asst_msg is None:
                max_seq = db.execute(
                    select(func.coalesce(func.max(Message.sequence_num), 0)).where(
                        Message.conversation_id == conv_row.id,
                        Message.user_id == rt.user_id,
                    )
                ).scalar_one()
                asst_msg = Message(
                    user_id=rt.user_id,
                    conversation_id=conv_row.id,
                    run_id=run_row.id,
                    role="assistant",
                    content=display_content,
                    sequence_num=int(max_seq) + 1,
                    status=msg_status,
                    state_extraction_eligible=(final_status == "completed"),
                    is_diagnostic=False,
                    is_truncated=is_truncated,
                    error_code=error_code if final_status == "failed" else None,
                    error_message=error_message if final_status == "failed" else None,
                )
                db.add(asst_msg)
                db.flush()
            else:
                asst_msg.content = display_content
                asst_msg.status = msg_status
                asst_msg.state_extraction_eligible = final_status == "completed"
                asst_msg.is_truncated = is_truncated
                asst_msg.error_code = error_code if final_status == "failed" else None
                asst_msg.error_message = error_message if final_status == "failed" else None

            run_row.assistant_message_id = asst_msg.id
            run_row.status = final_status
            run_row.done_reason = final_done_reason
            run_row.finished_at = _utc_now()
            run_row.error_code = error_code if final_status == "failed" else None
            run_row.error_message = error_message if final_status == "failed" else None
            run_row.effective_state_snapshot = None
            if tool_records:
                run_row.tool_results = tool_records
            if plan_dict:
                stage_durations_ms["finalize"] = max(0, int(round((time.perf_counter() - fin_t0) * 1000)))
                run_row.plan_record = {**plan_dict, "stage_durations_ms": stage_durations_ms}

            all_calls = list(
                db.execute(
                    select(ModelCall).where(ModelCall.run_id == run_row.id, ModelCall.user_id == rt.user_id)
                ).scalars()
            )
            if all_calls:
                p_vals = [c.prompt_tokens for c in all_calls if c.prompt_tokens is not None]
                c_vals = [c.completion_tokens for c in all_calls if c.completion_tokens is not None]
                run_row.prompt_tokens = sum(p_vals) if p_vals else None
                run_row.completion_tokens = sum(c_vals) if c_vals else None
                run_row.total_tokens = (
                    (run_row.prompt_tokens or 0) + (run_row.completion_tokens or 0)
                    if (run_row.prompt_tokens is not None or run_row.completion_tokens is not None)
                    else None
                )
                run_row.accounting_complete = all(c.accounting_complete for c in all_calls)
                run_row.queue_wait_ms = sum(c.queue_wait_ms or 0 for c in all_calls)
                run_row.model_digest = next(
                    (c.model_digest for c in reversed(all_calls) if c.model_digest), run_row.model_digest
                )
            else:
                run_row.prompt_tokens = 0
                run_row.completion_tokens = 0
                run_row.total_tokens = 0
                run_row.accounting_complete = True
                run_row.queue_wait_ms = 0

            run_row.latency_ms = max(0, int(round((time.monotonic() - rt.start_mono) * 1000)))
            conv_row.updated_at = _utc_now()

            # ONLY S3 requires embedding work on finalize; S1/S2/S4 incur zero embedding work!
            elig = evaluate_user_capture_eligibility(user_row)
            if (
                policy.indexes_memory_on_finalize
                and final_status == "completed"
                and elig.can_write_memory_embedding
                and user_row.memory_generation == run_row.memory_generation_at_start
            ):
                created_msg_ids = [user_message_id, asst_msg.id]
                index_job = Job(
                    user_id=rt.user_id,
                    job_type="index_messages",
                    run_id=run_row.id,
                    payload_json={
                        "conversation_id": str(conv_row.id),
                        "message_ids": [str(mid) for mid in created_msg_ids],
                        "expected_memory_generation": user_row.memory_generation,
                    },
                    status="pending",
                    stage="queued",
                    attempts=0,
                    max_attempts=rt.settings.worker_max_attempts,
                    fencing_token=0,
                    run_after=_utc_now(),
                )
                db.add(index_job)
                db.flush()
                index_job_id = index_job.id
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
                    "done_reason": final_done_reason,
                    "is_truncated": is_truncated,
                    "assistant_message_id": str(asst_msg.id),
                    "total_tokens": run_row.total_tokens,
                    "accounting_complete": run_row.accounting_complete,
                    "error_code": run_row.error_code,
                    "error_message": run_row.error_message,
                },
                commit=False,
            )
            db.commit()
            asst_msg_id_str = str(asst_msg.id)

        if should_index_immediately and created_msg_ids and index_job_id is not None:
            try:
                with rt.session_factory() as db:
                    user_row, conv_row, run_row = rt.check_guardrails(db)
                    if user_row.memory_generation == run_row.memory_generation_at_start:
                        for mid in created_msg_ids:
                            m_row = db.execute(
                                select(Message).where(Message.id == mid, Message.user_id == rt.user_id)
                            ).scalar_one_or_none()
                            if m_row is not None:
                                await index_message_for_memory(
                                    db,
                                    user=user_row,
                                    conversation=conv_row,
                                    message=m_row,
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
                pass

        dur = max(0, int(round((time.perf_counter() - fin_t0) * 1000)))
        try:
            rt.emit_stage_completed("finalize", dur, {"status": final_status})
        except (ResourceGoneError, StaleWorkerFencedError):
            pass

        return {
            "status": final_status,
            "run_id": str(run_id),
            "assistant_message_id": asst_msg_id_str,
            "latency_ms": int(round((time.monotonic() - start_mono) * 1000)),
        }

    except StaleWorkerFencedError:
        return {"status": "fenced", "run_id": str(run_id)}
    except ResourceGoneError as exc:
        return {"status": "aborted", "run_id": str(run_id), "reason": str(exc)}
    except Exception as exc:
        try:
            with rt.session_factory() as db:
                run_row = db.execute(
                    select(Run).where(Run.id == rt.run_id, Run.user_id == rt.user_id)
                ).scalar_one_or_none()
                if run_row is not None and run_row.status not in ("completed", "failed", "cancelled"):
                    run_row.status = "failed"
                    run_row.finished_at = _utc_now()
                    run_row.error_code = "BASELINE_EXECUTION_ERROR"
                    run_row.error_message = str(exc)[:400]
                    run_row.latency_ms = max(0, int(round((time.monotonic() - rt.start_mono) * 1000)))
                    append_run_event(
                        db,
                        user_id=rt.user_id,
                        run_id=rt.run_id,
                        attempt_number=rt.attempt_number,
                        event_type="failed",
                        stage="finalize",
                        payload={
                            "status": "failed",
                            "error_code": "BASELINE_EXECUTION_ERROR",
                            "error_message": str(exc)[:400],
                        },
                        commit=False,
                    )
                    db.commit()
        except Exception:
            pass
        raise
