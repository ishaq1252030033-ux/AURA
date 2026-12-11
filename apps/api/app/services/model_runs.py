"""Model diagnostic orchestration, PostgreSQL Run/ModelCall accounting, and Ollama readiness helpers."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import AsyncIterator

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import ModelCall, Run
from app.schemas.models import (
    DiagnosticAttemptSummary,
    DiagnosticRunSummary,
    InstalledModelMetadataResponse,
    ModelStatusResponse,
)
from app.models.context_budget import apply_context_budget
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaAdapterError,
    OllamaCallTelemetry,
    OllamaModelMetadata,
    OllamaModelNotFoundError,
    OllamaTagEntry,
)
from app.services.rate_limit import check_and_increment_rate_limit

DIAGNOSTIC_PROMPT_VERSION = "diag-v1.0.0"
DIAGNOSTIC_SYSTEM_INSTRUCTION = (
    "You are verifying local Ollama runtime connectivity for AURA. "
    "Respond concisely in one short sentence."
)
DIAGNOSTIC_USER_PROMPT = (
    "Confirm that local inference is responsive by replying with a short greeting and 'OK'."
)


@dataclass(slots=True)
class DiagnosticExecutionResult:
    """Outcome of a bounded Settings model connection test."""

    reply: str
    run_summary: DiagnosticRunSummary


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aggregate_run_totals(
    attempts: list[OllamaCallTelemetry],
) -> tuple[int | None, int | None, int | None, bool, int | None, int]:
    """Aggregate Run-level totals strictly separating measured counts from incomplete subtotals."""
    if not attempts:
        return None, None, None, False, None, 0

    all_complete = all(item.accounting_complete for item in attempts)
    measured_prompt = [item.prompt_tokens for item in attempts if item.prompt_tokens is not None]
    measured_comp = [
        item.completion_tokens for item in attempts if item.completion_tokens is not None
    ]

    prompt_total = sum(measured_prompt) if measured_prompt else None
    comp_total = sum(measured_comp) if measured_comp else None
    grand_total = (
        (prompt_total or 0) + (comp_total or 0)
        if (prompt_total is not None or comp_total is not None)
        else None
    )
    queue_wait_total = sum(item.queue_wait_ms for item in attempts)
    latency_total = sum(item.latency_ms for item in attempts)
    return prompt_total, comp_total, grand_total, all_complete, queue_wait_total, latency_total


def serialize_run_with_calls(
    run: Run, calls: list[ModelCall], *, reply_preview: str | None = None
) -> DiagnosticRunSummary:
    """Serialize persisted `Run` + ordered `ModelCall` rows cleanly."""
    attempt_items = [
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
    return DiagnosticRunSummary(
        run_id=run.id,
        status=run.status,  # type: ignore[arg-type]
        model_name=run.model_name,
        model_digest=run.model_digest,
        generation_config=run.generation_config,
        queue_wait_ms=run.queue_wait_ms,
        latency_ms=run.latency_ms,
        prompt_tokens=run.prompt_tokens,
        completion_tokens=run.completion_tokens,
        total_tokens=run.total_tokens,
        accounting_complete=run.accounting_complete,
        error_code=run.error_code,
        error_message=run.error_message,
        started_at=run.started_at,
        finished_at=run.finished_at,
        reply_preview=reply_preview,
        attempts=attempt_items,
    )


def persist_measured_run(
    db: Session,
    *,
    user_id: uuid.UUID,
    system_type: str,
    conversation_id: uuid.UUID | None,
    task_id: uuid.UUID | None,
    config: FrozenGenerationConfig,
    prompt_bundle_version: str,
    attempts: list[OllamaCallTelemetry],
    final_status: str,
    started_at: datetime,
    finished_at: datetime,
    wall_latency_ms: int,
    error_code: str | None = None,
    error_message: str | None = None,
    reply_preview: str | None = None,
    tool_results: list[dict] | None = None,
    zero_token_no_llm: bool = False,
) -> DiagnosticRunSummary:
    """Persist a measured `Run` and all `ModelCall` attempts (including retries and incomplete usage)."""
    (
        prompt_total,
        comp_total,
        grand_total,
        accounting_complete,
        queue_wait_total,
        _calls_latency_sum,
    ) = _aggregate_run_totals(attempts)
    if zero_token_no_llm and not attempts:
        prompt_total = 0
        comp_total = 0
        grand_total = 0
        accounting_complete = True
        queue_wait_total = 0

    model_digest = next((a.model_digest for a in reversed(attempts) if a.model_digest), None)

    run = Run(
        user_id=user_id,
        system_type=system_type,
        conversation_id=conversation_id,
        task_id=task_id,
        status=final_status,
        model_name=config.model,
        model_digest=model_digest,
        generation_config=config.to_dict(),
        prompt_bundle_version=prompt_bundle_version,
        started_at=started_at,
        finished_at=finished_at,
        queue_wait_ms=queue_wait_total,
        latency_ms=wall_latency_ms,
        prompt_tokens=prompt_total,
        completion_tokens=comp_total,
        total_tokens=grand_total,
        accounting_complete=accounting_complete,
        tool_results=tool_results,
        error_code=error_code,
        error_message=error_message,
    )
    db.add(run)
    db.flush()

    persisted_calls: list[ModelCall] = []
    for item in attempts:
        call = ModelCall(
            user_id=user_id,
            run_id=run.id,
            purpose=item.purpose,
            attempt_number=item.attempt_number,
            is_retry=item.is_retry,
            model_name=item.model_name,
            model_digest=item.model_digest,
            generation_config=item.config.to_dict(),
            schema_or_prompt_version=item.schema_or_prompt_version,
            status=item.status,
            done_reason=item.done_reason,
            started_at=item.started_at,
            finished_at=item.finished_at,
            queue_wait_ms=item.queue_wait_ms,
            latency_ms=item.latency_ms,
            ttft_ms=item.ttft_ms,
            ollama_total_duration_ms=item.ollama_total_duration_ms,
            ollama_load_duration_ms=item.ollama_load_duration_ms,
            ollama_prompt_eval_duration_ms=item.ollama_prompt_eval_duration_ms,
            ollama_eval_duration_ms=item.ollama_eval_duration_ms,
            prompt_tokens=item.prompt_tokens,
            completion_tokens=item.completion_tokens,
            total_tokens=item.total_tokens,
            accounting_complete=item.accounting_complete,
            token_source=item.token_source,
            partial_output_chars=item.partial_output_chars,
            error_code=item.error_code,
            error_message=item.error_message,
        )
        db.add(call)
        persisted_calls.append(call)

    db.commit()
    db.refresh(run)
    for call in persisted_calls:
        db.refresh(call)
    return serialize_run_with_calls(run, persisted_calls, reply_preview=reply_preview)


def get_latest_diagnostic_run(db: Session, *, user_id: uuid.UUID) -> DiagnosticRunSummary | None:
    """Fetch the most recent owner-scoped diagnostic run and its model_calls."""
    run = db.execute(
        select(Run)
        .where(Run.user_id == user_id, Run.system_type == "diagnostic")
        .order_by(desc(Run.created_at))
        .limit(1)
    ).scalar_one_or_none()
    if run is None:
        return None
    calls = list(
        db.execute(
            select(ModelCall)
            .where(ModelCall.run_id == run.id, ModelCall.user_id == user_id)
            .order_by(ModelCall.attempt_number.asc(), ModelCall.created_at.asc())
        ).scalars()
    )
    return serialize_run_with_calls(run, calls)


async def get_model_status_summary(
    db: Session,
    *,
    user_id: uuid.UUID,
    adapter: OllamaAdapter,
    settings: Settings,
) -> ModelStatusResponse:
    """Inspect local Ollama reachability, installed models, metadata, and user's latest diagnostic."""
    probed_at = _utc_now()
    last_diag = get_latest_diagnostic_run(db, user_id=user_id)
    generation_verified = bool(
        last_diag is not None
        and last_diag.status == "completed"
        and last_diag.model_name == settings.ollama_active_model
    )

    try:
        tags: list[OllamaTagEntry] = await adapter.probe_tags(settings)
    except OllamaAdapterError as exc:
        return ModelStatusResponse(
            service_reachable=False,
            ollama_base_url=settings.ollama_base_url,
            active_model=settings.ollama_active_model,
            dev_model=settings.ollama_dev_model,
            experiment_model=settings.ollama_experiment_model,
            model_installed=False,
            dev_model_installed=False,
            experiment_model_installed=False,
            generation_verified=generation_verified,
            last_probe_at=probed_at,
            detail=exc.message,
            model_metadata=None,
            installed_models=[],
            last_diagnostic_run=last_diag,
            chat_ready=False,
            chat_availability_detail=(
                "Ollama runtime is unreachable; inference is unavailable until Ollama starts."
            ),
        )

    installed_names = [entry.name for entry in tags]
    model_names_set = set(installed_names) | {entry.model for entry in tags}
    active_installed = settings.ollama_active_model in model_names_set
    dev_installed = settings.ollama_dev_model in model_names_set
    exp_installed = settings.ollama_experiment_model in model_names_set

    metadata_resp: InstalledModelMetadataResponse | None = None
    detail_msg: str
    if active_installed:
        try:
            meta: OllamaModelMetadata = await adapter.show_model(
                settings.ollama_active_model, tags_cache=tags, settings=settings
            )
            metadata_resp = InstalledModelMetadataResponse(
                name=meta.name,
                digest=meta.digest,
                size_bytes=meta.size_bytes,
                family=meta.family,
                families=meta.families,
                parameter_size=meta.parameter_size,
                quantization_level=meta.quantization_level,
                format=meta.format,
                context_length=meta.context_length,
                capabilities=meta.capabilities,
                modified_at=meta.modified_at,
            )
            detail_msg = (
                f"Ollama is reachable and active model '{settings.ollama_active_model}' is installed."
            )
        except OllamaModelNotFoundError:
            active_installed = False
            detail_msg = (
                f"Ollama is reachable, but active model '{settings.ollama_active_model}' was not found."
            )
        except OllamaAdapterError as exc:
            detail_msg = f"Ollama is reachable, but inspecting model metadata failed: {exc.message}"
    else:
        detail_msg = (
            f"Ollama is reachable, but active model '{settings.ollama_active_model}' is not installed."
        )

    chat_detail = (
        f"Ollama runtime and '{settings.ollama_active_model}' are ready for AURA chat; S1–S4 baselines activate in Module 9."
        if active_installed
        else f"Active model '{settings.ollama_active_model}' is missing in Ollama; pull it before chat modules."
    )

    return ModelStatusResponse(
        service_reachable=True,
        ollama_base_url=settings.ollama_base_url,
        active_model=settings.ollama_active_model,
        dev_model=settings.ollama_dev_model,
        experiment_model=settings.ollama_experiment_model,
        model_installed=active_installed,
        dev_model_installed=dev_installed,
        experiment_model_installed=exp_installed,
        generation_verified=generation_verified,
        last_probe_at=probed_at,
        detail=detail_msg,
        model_metadata=metadata_resp,
        installed_models=installed_names,
        last_diagnostic_run=last_diag,
        chat_ready=active_installed,
        chat_availability_detail=chat_detail,
    )


def enforce_diagnostic_rate_limit(
    db: Session, *, user_id: uuid.UUID, settings: Settings
) -> None:
    """Rate-limit bounded model connection tests per user account."""
    check_and_increment_rate_limit(
        db,
        bucket_key=f"diag:user:{user_id}",
        max_attempts=settings.ollama_diagnostic_rate_limit_max,
        window_seconds=settings.ollama_diagnostic_rate_limit_window_seconds,
    )


async def execute_model_connection_test(
    db: Session,
    *,
    user_id: uuid.UUID,
    adapter: OllamaAdapter,
    settings: Settings,
    cancel_event: asyncio.Event | None = None,
) -> DiagnosticExecutionResult:
    """Run a bounded complete diagnostic test through the shared adapter and persist metrics."""
    enforce_diagnostic_rate_limit(db, user_id=user_id, settings=settings)

    apply_context_budget(
        system_instructions=DIAGNOSTIC_SYSTEM_INSTRUCTION,
        current_request=DIAGNOSTIC_USER_PROMPT,
        optional_segments=[],
        settings=settings,
        max_output_override=settings.ollama_diagnostic_max_tokens,
    )

    frozen = FrozenGenerationConfig.from_settings(
        settings,
        max_tokens_override=settings.ollama_diagnostic_max_tokens,
    )
    messages = [
        ChatMessage(role="system", content=DIAGNOSTIC_SYSTEM_INSTRUCTION),
        ChatMessage(role="user", content=DIAGNOSTIC_USER_PROMPT),
    ]

    started_at = _utc_now()
    start_mono = time.monotonic()
    try:
        result = await adapter.generate_text(
            user_id=user_id,
            messages=messages,
            purpose="diagnostic",
            config=frozen,
            schema_or_prompt_version=DIAGNOSTIC_PROMPT_VERSION,
            settings=settings,
            cancel_event=cancel_event,
        )
    except OllamaAdapterError as exc:
        wall_ms = max(0, int((time.monotonic() - start_mono) * 1000))
        final_status = "cancelled" if exc.code == "OLLAMA_CANCELLED" else "failed"
        persist_measured_run(
            db,
            user_id=user_id,
            system_type="diagnostic",
            conversation_id=None,
            task_id=None,
            config=frozen,
            prompt_bundle_version=DIAGNOSTIC_PROMPT_VERSION,
            attempts=exc.attempts,
            final_status=final_status,
            started_at=started_at,
            finished_at=_utc_now(),
            wall_latency_ms=wall_ms,
            error_code=exc.code,
            error_message=exc.message,
        )
        raise

    wall_ms = max(0, int((time.monotonic() - start_mono) * 1000))
    summary = persist_measured_run(
        db,
        user_id=user_id,
        system_type="diagnostic",
        conversation_id=None,
        task_id=None,
        config=frozen,
        prompt_bundle_version=DIAGNOSTIC_PROMPT_VERSION,
        attempts=result.attempts,
        final_status="completed",
        started_at=started_at,
        finished_at=_utc_now(),
        wall_latency_ms=wall_ms,
        reply_preview=result.text.strip(),
    )
    return DiagnosticExecutionResult(reply=result.text.strip(), run_summary=summary)


async def stream_model_connection_test_events(
    bind_engine,
    *,
    user_id: uuid.UUID,
    adapter: OllamaAdapter,
    settings: Settings,
    cancel_event: asyncio.Event,
) -> AsyncIterator[dict]:
    """Stream a bounded Settings model connection test as structured SSE dicts and persist metrics."""
    apply_context_budget(
        system_instructions=DIAGNOSTIC_SYSTEM_INSTRUCTION,
        current_request=DIAGNOSTIC_USER_PROMPT,
        optional_segments=[],
        settings=settings,
        max_output_override=settings.ollama_diagnostic_max_tokens,
    )

    frozen = FrozenGenerationConfig.from_settings(
        settings,
        max_tokens_override=settings.ollama_diagnostic_max_tokens,
    )
    messages = [
        ChatMessage(role="system", content=DIAGNOSTIC_SYSTEM_INSTRUCTION),
        ChatMessage(role="user", content=DIAGNOSTIC_USER_PROMPT),
    ]

    started_at = _utc_now()
    start_mono = time.monotonic()
    collected_attempts: list[OllamaCallTelemetry] = []
    final_status = "failed"
    final_error_code: str | None = None
    final_error_message: str | None = None
    accumulated_text = ""

    yield {
        "event": "started",
        "data": {
            "model_name": frozen.model,
            "generation_config": frozen.to_dict(),
        },
    }

    try:
        async for ev in adapter.stream_chat(
            user_id=user_id,
            messages=messages,
            purpose="diagnostic",
            config=frozen,
            schema_or_prompt_version=DIAGNOSTIC_PROMPT_VERSION,
            settings=settings,
            cancel_event=cancel_event,
        ):
            if ev.type == "delta":
                accumulated_text = ev.accumulated_text
                yield {
                    "event": "delta",
                    "data": {
                        "delta": ev.text_delta,
                        "accumulated": ev.accumulated_text,
                    },
                }
            elif ev.type == "completed":
                accumulated_text = ev.accumulated_text
                if ev.telemetry:
                    collected_attempts.append(ev.telemetry)
                final_status = "completed"
            elif ev.type == "cancelled":
                accumulated_text = ev.accumulated_text
                if ev.telemetry:
                    collected_attempts.append(ev.telemetry)
                final_status = "cancelled"
                final_error_code = ev.error_code or "OLLAMA_CANCELLED"
                final_error_message = ev.error_message or "Model connection test cancelled."
            elif ev.type == "failed":
                accumulated_text = ev.accumulated_text
                if ev.telemetry:
                    collected_attempts.append(ev.telemetry)
                final_status = "failed"
                final_error_code = ev.error_code or "OLLAMA_FAILED"
                final_error_message = ev.error_message or "Model connection test failed."
    except asyncio.CancelledError:
        cancel_event.set()
        final_status = "cancelled"
        final_error_code = "OLLAMA_CANCELLED"
        final_error_message = "Client cancelled model connection test stream."

    wall_ms = max(0, int((time.monotonic() - start_mono) * 1000))
    with Session(bind=bind_engine, autoflush=False, expire_on_commit=False) as persist_db:
        summary = persist_measured_run(
            persist_db,
            user_id=user_id,
            system_type="diagnostic",
            conversation_id=None,
            task_id=None,
            config=frozen,
            prompt_bundle_version=DIAGNOSTIC_PROMPT_VERSION,
            attempts=collected_attempts,
            final_status=final_status,
            started_at=started_at,
            finished_at=_utc_now(),
            wall_latency_ms=wall_ms,
            error_code=final_error_code,
            error_message=final_error_message,
            reply_preview=accumulated_text.strip() if accumulated_text.strip() else None,
        )
    yield {
        "event": final_status,
        "data": {
            "label": "Model connection test",
            "reply": accumulated_text.strip(),
            "run": summary.model_dump(mode="json"),
        },
    }
