"""Durable, reproducible multi-turn experiment runner and aggregator (Module 12)."""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import execute_aura_run
from app.baselines.runner import execute_baseline_run
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.models import (
    CaseRun,
    Conversation,
    Experiment,
    Job,
    Message,
    ModelCall,
    Run,
    Task,
    User,
)
from app.evaluation.ablations import ALL_EXPERIMENT_SYSTEMS, AURA_VARIANT_SYSTEMS
from app.evaluation.dataset_contract import DatasetSplit, DocumentFixture, EvaluationCase
from app.evaluation.isolation import (
    apply_turn_setup_actions,
    bind_validated_case_run_execution,
    index_setup_messages_if_needed,
    provision_isolated_case_environment,
    verify_case_runs_ownership,
)
from app.evaluation.manifest import (
    CANDIDATE_DATASET_VERSION,
    ExperimentMode,
    build_execution_schedule,
    build_experiment_manifest,
    resolve_and_gate_experiment_dataset,
    resolve_generation_profile,
    sha256_canonical,
    verify_manifest_for_resume,
)
from app.evaluation.metrics import (
    ObservedModelCall,
    ObservedTurnRun,
    SystemName,
    evaluate_system_runs,
    summarize_efficiency,
)
from app.evaluation.validation import DEFAULT_DATASET_DIR, DEFAULT_FIXTURES_DIR
from app.models.ollama_adapter import ChatMessage, FrozenGenerationConfig, OllamaAdapter
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service

ALL_SYSTEMS: tuple[SystemName, ...] = ALL_EXPERIMENT_SYSTEMS


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _map_call_purpose(purpose: str, schema_or_prompt_version: str | None) -> str:
    if schema_or_prompt_version and "citation" in schema_or_prompt_version.lower():
        return "citation_repair"
    mapping = {
        "diagnostic": "diagnostic",
        "extraction": "extraction",
        "extract": "extraction",
        "planning": "planning",
        "plan": "planning",
        "answer": "answer",
        "respond": "answer",
        "repair": "repair",
        "citation_repair": "citation_repair",
        "tool_retry": "repair",
        "other": "repair",
    }
    return mapping.get(purpose, "repair")


def _build_observed_turn_run(
    db: Session,
    *,
    case_id: str,
    turn_id: str,
    system_type: SystemName,
    run_row: Run | None,
    asst_msg: Message | None,
    wall_clock_ms: int,
    condition: str,
    msg_id_to_turn_id: dict[uuid.UUID, str],
    short_prefix_to_fixture: dict[str, str],
) -> ObservedTurnRun:
    """Convert committed Run + ModelCalls + Message + tool metadata into Module 11 ObservedTurnRun."""
    if run_row is None:
        return ObservedTurnRun(
            case_id=case_id,
            turn_id=turn_id,
            system_type=system_type,
            status="failed",
            condition="cold" if condition == "cold" else "warm",
            wall_clock_ms=wall_clock_ms,
        )

    calls = list(
        db.execute(
            select(ModelCall)
            .where(ModelCall.run_id == run_row.id, ModelCall.user_id == run_row.user_id)
            .order_by(ModelCall.attempt_number.asc(), ModelCall.created_at.asc())
        ).scalars()
    )
    obs_calls: list[ObservedModelCall] = []
    for c in calls:
        mapped_status = c.status if c.status in ("completed", "failed", "cancelled", "timed_out") else "failed"
        obs_calls.append(
            ObservedModelCall(
                purpose=_map_call_purpose(c.purpose, c.schema_or_prompt_version),  # type: ignore[arg-type]
                attempt_number=max(1, c.attempt_number),
                status=mapped_status,  # type: ignore[arg-type]
                prompt_tokens=c.prompt_tokens,
                completion_tokens=c.completion_tokens,
                total_tokens=c.total_tokens,
                accounting_complete=bool(c.accounting_complete),
                queue_wait_ms=c.queue_wait_ms,
                wall_clock_ms=c.latency_ms,
            )
        )

    # Map structured AURA state (strictly None for baselines S1-S4)
    effective_state: dict[str, dict[str, str]] | None = None
    overridden_persistent: dict[str, dict[str, str]] | None = None
    state_outcome: str | None = None
    if system_type in AURA_VARIANT_SYSTEMS:
        effective_state = {}
        overridden_persistent = {}
        snap = run_row.effective_state_snapshot or {}
        fields = snap.get("fields") or {}
        for fk, info in fields.items():
            if isinstance(info, dict) and info.get("value") is not None and info.get("scope") is not None:
                effective_state[fk] = {
                    "value": str(info["value"]),
                    "scope": str(info["scope"]),
                }
                if info.get("overridden_persistent_value") is not None:
                    overridden_persistent[fk] = {
                        "value": str(info["overridden_persistent_value"]),
                        "scope": "persistent",
                    }
        ext_json = run_row.extraction_result_json or {}
        ext_out = ext_json.get("outcome")
        if ext_out == "clarification_needed":
            state_outcome = "clarification_needed"
        elif ext_out == "proposed" and (
            ext_json.get("applied_count", 0) > 0
            or bool(ext_json.get("applied_updates"))
            or bool(ext_json.get("proposals"))
        ):
            state_outcome = "update"
        else:
            state_outcome = "no_op"

    # Extract plan, tool execution, calculator value, retrieval, and citations
    plan = run_row.plan_record or {}
    selected_action = plan.get("action")
    if selected_action not in ("direct", "calculator", "document_rag", "clarification"):
        selected_action = None

    calc_val: float | None = None
    calc_err: str | None = None
    retrieved_source_ids: list[str] = []
    retrieved_fixture_ids: list[str] = []
    cited_source_ids: list[str] = []
    rag_outcome: str | None = None
    insufficient_evidence: bool | None = None

    tool_rows = run_row.tool_results if isinstance(run_row.tool_results, list) else []
    for trec in tool_rows:
        if not isinstance(trec, dict):
            continue
        tname = trec.get("tool_name")
        tres = (
            trec.get("result")
            if isinstance(trec.get("result"), dict)
            else (trec.get("metadata") if isinstance(trec.get("metadata"), dict) else {})
        )
        if tname == "calculator":
            raw_val = tres.get("value")
            if raw_val is not None:
                try:
                    calc_val = float(raw_val)
                except (TypeError, ValueError):
                    pass
            calc_err = trec.get("error_code") or tres.get("error_code")
        elif tname == "document_rag":
            rag_outcome = tres.get("rag_outcome") or rag_outcome
            if "insufficient_evidence" in tres:
                insufficient_evidence = bool(tres.get("insufficient_evidence"))
            if isinstance(tres.get("cited_source_ids"), list):
                cited_source_ids = [str(s) for s in tres["cited_source_ids"]]
            srcs: list[Any] = []
            for key_name in ("source_references", "sources"):
                if isinstance(trec.get(key_name), list):
                    srcs.extend(trec[key_name])
            if isinstance(tres.get("matches"), list):
                srcs.extend(tres["matches"])
            for src in srcs:
                if not isinstance(src, dict):
                    continue
                sid = src.get("source_id")
                if sid:
                    sid_str = str(sid)
                    if sid_str not in retrieved_source_ids:
                        retrieved_source_ids.append(sid_str)
                    parts = sid_str.split(":")
                    if len(parts) >= 2 and parts[0] == "doc" and parts[1] in short_prefix_to_fixture:
                        fx = short_prefix_to_fixture[parts[1]]
                        if fx not in retrieved_fixture_ids:
                            retrieved_fixture_ids.append(fx)
                doc_id_str = src.get("document_id")
                if doc_id_str:
                    pref = str(doc_id_str).split("-")[0]
                    if pref in short_prefix_to_fixture:
                        fx = short_prefix_to_fixture[pref]
                        if fx not in retrieved_fixture_ids:
                            retrieved_fixture_ids.append(fx)

    # Map retrieved memory messages back to dataset turn IDs cleanly
    retrieved_memory_turn_ids: list[str] = []
    ret_json = run_row.retrieval_result_json or {}
    mem_items = (
        ret_json.get("retrieved_memory")
        or ret_json.get("memory_hits")
        or ret_json.get("matches")
        or ret_json.get("items")
        or []
    )
    if isinstance(mem_items, list):
        for hit in mem_items:
            if not isinstance(hit, dict):
                continue
            raw_mid = hit.get("source_message_id") or hit.get("message_id")
            if raw_mid:
                try:
                    tid = msg_id_to_turn_id.get(uuid.UUID(str(raw_mid)))
                    if tid and tid not in retrieved_memory_turn_ids:
                        retrieved_memory_turn_ids.append(tid)
                except ValueError:
                    pass

    stage_durs = plan.get("stage_durations_ms") if isinstance(plan.get("stage_durations_ms"), dict) else {}
    clean_stage_durs = {
        str(k): int(v) for k, v in stage_durs.items() if isinstance(v, (int, float)) and v >= 0
    }
    emb_ms = None
    if "retrieve" in clean_stage_durs and (
        system_type in AURA_VARIANT_SYSTEMS or system_type == "s3" or selected_action == "document_rag"
    ):
        emb_ms = clean_stage_durs["retrieve"]

    term_status = run_row.status if run_row.status in ("completed", "failed", "cancelled") else "failed"
    is_trunc = bool(asst_msg.is_truncated) if asst_msg else (run_row.done_reason == "length")

    return ObservedTurnRun(
        case_id=case_id,
        turn_id=turn_id,
        system_type=system_type,
        status=term_status,  # type: ignore[arg-type]
        done_reason=run_row.done_reason,
        is_truncated=is_trunc,
        condition="cold" if condition == "cold" else "warm",
        effective_state=effective_state,
        overridden_persistent_state=overridden_persistent,
        state_outcome=state_outcome,  # type: ignore[arg-type]
        selected_action=selected_action,  # type: ignore[arg-type]
        calculator_value=calc_val,
        calculator_error_code=calc_err,
        retrieved_memory_turn_ids=retrieved_memory_turn_ids,
        retrieved_fixture_ids=retrieved_fixture_ids,
        retrieved_source_ids=retrieved_source_ids,
        cited_source_ids=cited_source_ids,
        rag_outcome=rag_outcome,
        insufficient_evidence=insufficient_evidence,
        answer_text=asst_msg.content if asst_msg is not None else "",
        model_calls=obs_calls,
        wall_clock_ms=run_row.latency_ms if run_row.latency_ms is not None else wall_clock_ms,
        queue_wait_ms=run_row.queue_wait_ms,
        embedding_ms=emb_ms,
        stage_durations_ms=clean_stage_durs,
    )


def create_experiment(
    db: Session,
    *,
    owner_user: User,
    name: str,
    mode: ExperimentMode,
    split: DatasetSplit,
    systems: list[SystemName],
    repetitions: int = 1,
    execution_seed: int = 42,
    dataset_version: str = CANDIDATE_DATASET_VERSION,
    dataset_release_version: str | None = None,
    case_ids: list[str] | None = None,
    max_cases: int | None = None,
    model_name: str | None = None,
    model_digest: str | None = None,
    temperature: float | None = None,
    num_ctx: int | None = None,
    num_predict: int | None = None,
    seed: int | None = None,
    warmup_enabled: bool = True,
    idempotency_key: str | None = None,
    settings: Settings,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> tuple[Experiment, bool]:
    """Validate release/mode gates, freeze manifest, and atomically create Experiment + CaseRuns."""
    clean_name = " ".join(name.strip().split())
    if len(clean_name) < 2 or len(clean_name) > 255:
        raise ApiError(
            status_code=422,
            code="INVALID_EXPERIMENT_NAME",
            message="Experiment name must be between 2 and 255 characters.",
        )

    dedup_systems = list(dict.fromkeys(systems))
    if not dedup_systems or any(s not in ALL_SYSTEMS for s in dedup_systems):
        raise ApiError(
            status_code=422,
            code="INVALID_SYSTEM_LIST",
            message=f"systems must contain one or more of: {', '.join(ALL_SYSTEMS)}.",
        )
    if repetitions < 1 or repetitions > 10:
        raise ApiError(
            status_code=422,
            code="INVALID_REPETITIONS",
            message="repetitions must be between 1 and 10.",
        )

    active_model = (model_name or settings.ollama_active_model).strip()
    if active_model not in (settings.ollama_dev_model, settings.ollama_experiment_model, settings.ollama_active_model):
        raise ApiError(
            status_code=422,
            code="UNSUPPORTED_EXPERIMENT_MODEL",
            message=(
                f"Configured model '{active_model}' does not match allowed runtime models "
                f"({settings.ollama_dev_model}, {settings.ollama_experiment_model})."
            ),
        )

    req_hash = sha256_canonical(
        {
            "name": clean_name,
            "mode": mode,
            "split": split,
            "systems": dedup_systems,
            "repetitions": repetitions,
            "execution_seed": execution_seed,
            "dataset_version": dataset_version,
            "dataset_release_version": dataset_release_version,
            "case_ids": case_ids,
            "max_cases": max_cases,
            "model_name": active_model,
            "temperature": temperature,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "seed": seed,
            "warmup_enabled": warmup_enabled,
        }
    )

    if idempotency_key:
        existing = db.execute(
            select(Experiment).where(
                Experiment.user_id == owner_user.id,
                Experiment.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != req_hash:
                raise ApiError(
                    status_code=409,
                    code="IDEMPOTENCY_KEY_CONFLICT",
                    message="Idempotency-Key was already used for a different experiment configuration.",
                )
            return existing, True

    selection = resolve_and_gate_experiment_dataset(
        mode=mode,
        split=split,
        dataset_version=dataset_version,
        dataset_release_version=dataset_release_version,
        case_ids=case_ids,
        max_cases=max_cases,
        dataset_dir=dataset_dir,
        fixtures_dir=fixtures_dir,
        releases_dir=releases_dir,
    )

    gen_profile = resolve_generation_profile(
        settings=settings,
        model_name=active_model,
        model_digest=model_digest,
        temperature=temperature,
        num_ctx=num_ctx,
        num_predict=num_predict,
        seed=seed,
        max_concurrent_executions=1,
    )
    schedule = build_execution_schedule(
        cases=selection.selected_cases,
        systems=dedup_systems,
        repetitions=repetitions,
        execution_seed=execution_seed,
    )

    exp_id = uuid.uuid4()
    manifest, config_hash = build_experiment_manifest(
        experiment_id=str(exp_id),
        owner_user_id=str(owner_user.id),
        selection=selection,
        systems=dedup_systems,
        repetitions=repetitions,
        execution_seed=execution_seed,
        warmup_enabled=warmup_enabled,
        generation_profile=gen_profile,
        settings=settings,
        schedule=schedule,
    )

    exp = Experiment(
        id=exp_id,
        user_id=owner_user.id,
        name=clean_name,
        mode=selection.mode,
        split=selection.split,
        dataset_release_version=selection.dataset_release_version,
        config_hash=config_hash,
        dataset_version=selection.dataset_version,
        dataset_hash=selection.dataset_hash,
        prompt_bundle_version=settings.aura_prompt_bundle_version,
        model_name=active_model,
        model_digest=model_digest,
        execution_seed=execution_seed,
        repetitions=repetitions,
        generation_config=gen_profile,
        systems_config={"systems": dedup_systems},
        ablation_config=manifest.get("ablation_config"),
        manifest_json=manifest,
        summary_json=None,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
        status="pending",
    )
    db.add(exp)
    db.flush()

    cases_by_id = {c.case_id: c for c in selection.selected_cases}
    for unit in schedule:
        case_obj = cases_by_id[unit.case_id]
        for turn in case_obj.turns:
            db.add(
                CaseRun(
                    user_id=owner_user.id,
                    experiment_id=exp.id,
                    system_type=unit.system_type,
                    case_id=unit.case_id,
                    repetition=unit.repetition,
                    turn_number=turn.turn_number,
                    execution_order=unit.execution_order,
                    is_warmup=False,
                    status="pending",
                )
            )
    db.flush()
    exp.summary_json = compute_experiment_summary(
        db,
        experiment=exp,
        selected_cases=selection.selected_cases,
    )
    db.commit()
    db.refresh(exp)
    return exp, False


def _enqueue_experiment_step_job(
    db: Session,
    *,
    exp: Experiment,
    settings: Settings,
    exclude_job_id: uuid.UUID | None = None,
) -> Job:
    # Enforce single active queued step job per experiment (excluding the active self job while chaining next step)
    filters: list[Any] = [
        Job.user_id == exp.user_id,
        Job.job_type == "execute_experiment_step",
        Job.status.in_(("pending", "leased", "running")),
        Job.payload_json["experiment_id"].astext == str(exp.id),
    ]
    if exclude_job_id is not None:
        filters.append(Job.id != exclude_job_id)
    existing_job = db.execute(select(Job).where(*filters)).scalar_one_or_none()
    if existing_job is not None:
        return existing_job

    job = Job(
        user_id=exp.user_id,
        job_type="execute_experiment_step",
        document_id=None,
        run_id=None,
        payload_json={"experiment_id": str(exp.id)},
        status="pending",
        stage="queued",
        attempts=0,
        max_attempts=settings.worker_max_attempts,
        fencing_token=0,
        run_after=_utc_now(),
    )
    db.add(job)
    db.flush()
    return job


def start_experiment(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
    settings: Settings,
    current_model_digest: str | None = None,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> Experiment:
    """Verify frozen manifest did not drift since creation, transition pending -> running, and enqueue step job."""
    exp = db.execute(
        select(Experiment)
        .where(Experiment.id == experiment_id, Experiment.user_id == owner_user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    if exp.status == "running":
        _enqueue_experiment_step_job(db, exp=exp, settings=settings)
        db.commit()
        db.refresh(exp)
        return exp
    if exp.status != "pending":
        raise ApiError(
            status_code=409,
            code="INVALID_EXPERIMENT_TRANSITION",
            message=f"Cannot start experiment in status '{exp.status}'. Use resume or create a new experiment.",
        )
    verify_manifest_for_resume(
        manifest=exp.manifest_json or {},
        settings=settings,
        current_model_digest=current_model_digest,
        dataset_dir=dataset_dir,
        fixtures_dir=fixtures_dir,
        releases_dir=releases_dir,
    )
    now = _utc_now()
    exp.status = "running"
    exp.started_at = exp.started_at or now
    exp.cancellation_requested_at = None
    _enqueue_experiment_step_job(db, exp=exp, settings=settings)
    db.commit()
    db.refresh(exp)
    return exp


def cancel_experiment(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
) -> Experiment:
    """Co-operatively cancel pending/running work while preserving all completed results and costs."""
    exp = db.execute(
        select(Experiment)
        .where(Experiment.id == experiment_id, Experiment.user_id == owner_user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    if exp.status in ("completed", "failed", "cancelled"):
        return exp

    now = _utc_now()
    exp.cancellation_requested_at = exp.cancellation_requested_at or now

    # Cancel any queued/leased step jobs for this experiment
    step_jobs = list(
        db.execute(
            select(Job)
            .where(
                Job.user_id == owner_user_id,
                Job.job_type == "execute_experiment_step",
                Job.status.in_(("pending", "leased")),
                Job.payload_json["experiment_id"].astext == str(exp.id),
            )
            .with_for_update()
        ).scalars()
    )
    for j in step_jobs:
        j.status = "cancelled"
        j.stage = "cancelled"
        j.finished_at = now
        j.lease_expires_at = None

    # Signal cancellation to any currently running child Run
    running_cruns = list(
        db.execute(
            select(CaseRun).where(
                CaseRun.experiment_id == exp.id,
                CaseRun.user_id == owner_user_id,
                CaseRun.status == "running",
            )
        ).scalars()
    )
    verify_case_runs_ownership(
        db, owner_user_id=owner_user_id, experiment_id=exp.id, case_runs=running_cruns
    )
    for cr in running_cruns:
        if cr.run_id is not None and cr.eval_principal_user_id is not None:
            child_run = db.execute(
                select(Run).where(
                    Run.id == cr.run_id,
                    Run.user_id == cr.eval_principal_user_id,
                )
            ).scalar_one_or_none()
            if child_run is not None and child_run.status in ("pending", "running"):
                child_run.cancellation_requested_at = child_run.cancellation_requested_at or now

    # If no active running step/caserun holds the experiment, finalize cancellation immediately
    active_running_job = db.execute(
        select(Job.id).where(
            Job.user_id == owner_user_id,
            Job.job_type == "execute_experiment_step",
            Job.status == "running",
            Job.payload_json["experiment_id"].astext == str(exp.id),
        )
    ).first()

    if not running_cruns and active_running_job is None:
        pending_cruns = list(
            db.execute(
                select(CaseRun)
                .where(
                    CaseRun.experiment_id == exp.id,
                    CaseRun.user_id == owner_user_id,
                    CaseRun.status == "pending",
                )
                .with_for_update()
            ).scalars()
        )
        for cr in pending_cruns:
            cr.status = "cancelled"
            cr.finished_at = now
        exp.status = "cancelled"
        exp.finished_at = now
        selected_cases = _load_selected_cases_for_experiment(
            exp, dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
        )
        exp.summary_json = compute_experiment_summary(
            db, experiment=exp, selected_cases=selected_cases
        )

    db.commit()
    db.refresh(exp)
    return exp


def resume_experiment(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
    settings: Settings,
    current_model_digest: str | None = None,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> Experiment:
    """Verify no configuration/model drift, recover interrupted state safely, and resume pending work."""
    exp = db.execute(
        select(Experiment)
        .where(Experiment.id == experiment_id, Experiment.user_id == owner_user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    if exp.status == "completed":
        raise ApiError(
            status_code=409,
            code="EXPERIMENT_ALREADY_COMPLETED",
            message="Completed experiments cannot be resumed; start a new experiment instead.",
        )

    verify_manifest_for_resume(
        manifest=exp.manifest_json or {},
        settings=settings,
        current_model_digest=current_model_digest,
        dataset_dir=dataset_dir,
        fixtures_dir=fixtures_dir,
        releases_dir=releases_dir,
    )

    now = _utc_now()
    # Recover any interrupted 'running' turn safely: NEVER replay partial state-mutating turn;
    # mark interrupted turn 'failed' and dependent subsequent turns 'blocked'.
    interrupted_rows = list(
        db.execute(
            select(CaseRun)
            .where(
                CaseRun.experiment_id == exp.id,
                CaseRun.user_id == owner_user_id,
                CaseRun.status == "running",
            )
            .with_for_update()
        ).scalars()
    )
    for cr in interrupted_rows:
        cr.status = "failed"
        cr.finished_at = now
        cr.error_message = (
            "Turn interrupted by worker restart prior to final checkpoint; "
            "partial attempt telemetry preserved and dependent turns blocked."
        )
        later_rows = list(
            db.execute(
                select(CaseRun)
                .where(
                    CaseRun.experiment_id == exp.id,
                    CaseRun.user_id == owner_user_id,
                    CaseRun.system_type == cr.system_type,
                    CaseRun.case_id == cr.case_id,
                    CaseRun.repetition == cr.repetition,
                    CaseRun.turn_number > cr.turn_number,
                    CaseRun.status.in_(("pending", "cancelled")),
                )
                .with_for_update()
            ).scalars()
        )
        for lr in later_rows:
            lr.status = "blocked"
            lr.finished_at = now
            lr.error_message = f"Blocked after interrupted failure on turn {cr.turn_number}."

    # Restore unstarted cancelled turns (`attempt_count == 0` and `run_id is None`) back to 'pending'
    # so resuming cancelled work picks up only unstarted units while preserving failed/blocked/completed rows.
    unstarted_cancelled = list(
        db.execute(
            select(CaseRun)
            .where(
                CaseRun.experiment_id == exp.id,
                CaseRun.user_id == owner_user_id,
                CaseRun.status == "cancelled",
                CaseRun.attempt_count == 0,
                CaseRun.run_id.is_(None),
            )
            .with_for_update()
        ).scalars()
    )
    for uc in unstarted_cancelled:
        uc.status = "pending"
        uc.finished_at = None
        uc.error_message = None

    pending_left = db.execute(
        select(func.count(CaseRun.id)).where(
            CaseRun.experiment_id == exp.id,
            CaseRun.user_id == owner_user_id,
            CaseRun.status == "pending",
        )
    ).scalar_one()

    selected_cases = _load_selected_cases_for_experiment(
        exp, dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
    )
    if pending_left == 0:
        exp.status = "completed"
        exp.finished_at = exp.finished_at or now
        exp.cancellation_requested_at = None
        exp.summary_json = compute_experiment_summary(
            db, experiment=exp, selected_cases=selected_cases
        )
        db.commit()
        db.refresh(exp)
        return exp

    exp.status = "running"
    exp.finished_at = None
    exp.cancellation_requested_at = None
    _enqueue_experiment_step_job(db, exp=exp, settings=settings)
    db.commit()
    db.refresh(exp)
    return exp


def _load_selected_cases_for_experiment(
    exp: Experiment,
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
) -> list[EvaluationCase]:
    from app.evaluation.validation import load_benchmark_cases

    all_cases, errs, _ = load_benchmark_cases(dataset_dir)
    if errs:
        return []
    manifest = exp.manifest_json or {}
    wanted = list(manifest.get("selected_case_ids") or [])
    by_id = {c.case_id: c for c in all_cases if c.split == exp.split}
    return [by_id[cid] for cid in wanted if cid in by_id]


def compute_experiment_summary(
    db: Session,
    *,
    experiment: Experiment,
    selected_cases: list[EvaluationCase],
    warmup_telemetry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate coverage, per-system, per-category, per-repetition, and paired comparisons."""
    rows = list(
        db.execute(
            select(CaseRun)
            .where(CaseRun.experiment_id == experiment.id, CaseRun.user_id == experiment.user_id)
            .order_by(CaseRun.execution_order.asc(), CaseRun.turn_number.asc())
        ).scalars()
    )

    counts_by_status: dict[str, int] = defaultdict(int)
    for r in rows:
        counts_by_status[r.status] += 1

    obs_runs: list[ObservedTurnRun] = []
    obs_by_rep: dict[int, list[ObservedTurnRun]] = defaultdict(list)
    obs_by_sys_rep: dict[tuple[str, int], dict[tuple[str, str], ObservedTurnRun]] = defaultdict(dict)

    for r in rows:
        if r.is_warmup or not r.results_json:
            continue
        obs_raw = r.results_json.get("observed_turn_run")
        if isinstance(obs_raw, dict):
            try:
                obs = ObservedTurnRun.model_validate(obs_raw)
                obs_runs.append(obs)
                obs_by_rep[r.repetition].append(obs)
                obs_by_sys_rep[(r.system_type, r.repetition)][(r.case_id, obs.turn_id)] = obs
            except Exception:
                pass

    systems = list((experiment.systems_config or {}).get("systems") or ["aura"])
    reps = max(1, experiment.repetitions)

    # Compute per-repetition deterministic reports
    per_repetition: dict[str, Any] = {}
    for rep in range(1, reps + 1):
        rep_reports: dict[str, Any] = {}
        for sys_name in systems:
            report = evaluate_system_runs(
                system_type=sys_name,  # type: ignore[arg-type]
                cases=selected_cases,
                runs=obs_by_rep.get(rep, []),
                retrieval_k=int(
                    ((experiment.manifest_json or {}).get("retrieval_config") or {})
                    .get("document_and_aura_memory", {})
                    .get("top_k", 4)
                ),
            )
            rep_reports[sys_name] = report.model_dump(mode="json")
        per_repetition[str(rep)] = rep_reports

    # Compute pooled per-system summary across all repetitions & per-category breakdown
    per_system: dict[str, Any] = {}
    retrieval_k = int(
        ((experiment.manifest_json or {}).get("retrieval_config") or {})
        .get("document_and_aura_memory", {})
        .get("top_k", 4)
    )
    for sys_name in systems:
        sys_rows = [r for r in rows if r.system_type == sys_name and not r.is_warmup]
        sys_status_counts: dict[str, int] = defaultdict(int)
        for sr in sys_rows:
            sys_status_counts[sr.status] += 1

        sys_obs_all = [o for o in obs_runs if o.system_type == sys_name]
        eff_all = summarize_efficiency(sys_name, sys_obs_all)  # type: ignore[arg-type]

        # Build pooled metric summary across repetitions (reusing single rep report if rep=1 else pooling cases)
        if reps == 1:
            pooled_report = evaluate_system_runs(
                system_type=sys_name,  # type: ignore[arg-type]
                cases=selected_cases,
                runs=obs_by_rep.get(1, []),
                retrieval_k=retrieval_k,
            ).model_dump(mode="json")
        else:
            # Pool across repetitions by duplicating case_ids safely with `case_id#r{rep}` suffix
            pooled_cases: list[EvaluationCase] = []
            pooled_runs: list[ObservedTurnRun] = []
            for rep in range(1, reps + 1):
                for c in selected_cases:
                    pooled_cases.append(c.model_copy(update={"case_id": f"{c.case_id}#r{rep}"}))
                for o in obs_by_rep.get(rep, []):
                    if o.system_type == sys_name:
                        pooled_runs.append(o.model_copy(update={"case_id": f"{o.case_id}#r{rep}"}))
            pooled_report = evaluate_system_runs(
                system_type=sys_name,  # type: ignore[arg-type]
                cases=pooled_cases,
                runs=pooled_runs,
                retrieval_k=retrieval_k,
            ).model_dump(mode="json")

        per_system[sys_name] = {
            "coverage": {
                "scheduled_turns": len(sys_rows),
                "completed_turns": sys_status_counts["completed"],
                "failed_turns": sys_status_counts["failed"],
                "blocked_turns": sys_status_counts["blocked"],
                "cancelled_turns": sys_status_counts["cancelled"],
                "pending_turns": sys_status_counts["pending"],
                "running_turns": sys_status_counts["running"],
            },
            "metrics": pooled_report,
            "efficiency_all_attempted": eff_all.model_dump(mode="json"),
        }

    # Per-category breakdown across systems
    by_category: dict[str, dict[str, Any]] = {}
    cases_by_cat: dict[str, list[EvaluationCase]] = defaultdict(list)
    for c in selected_cases:
        cases_by_cat[c.primary_category].append(c)
    for cat, cat_cases in sorted(cases_by_cat.items()):
        cat_sys: dict[str, Any] = {}
        for sys_name in systems:
            if reps == 1:
                cat_runs = [
                    o
                    for o in obs_by_rep.get(1, [])
                    if o.system_type == sys_name and any(c.case_id == o.case_id for c in cat_cases)
                ]
                cat_rep = evaluate_system_runs(
                    system_type=sys_name,  # type: ignore[arg-type]
                    cases=cat_cases,
                    runs=cat_runs,
                    retrieval_k=retrieval_k,
                )
            else:
                pooled_cat_cases = [
                    c.model_copy(update={"case_id": f"{c.case_id}#r{r}"})
                    for r in range(1, reps + 1)
                    for c in cat_cases
                ]
                pooled_cat_runs = [
                    o.model_copy(update={"case_id": f"{o.case_id}#r{r}"})
                    for r in range(1, reps + 1)
                    for o in obs_by_rep.get(r, [])
                    if o.system_type == sys_name and any(c.case_id == o.case_id for c in cat_cases)
                ]
                cat_rep = evaluate_system_runs(
                    system_type=sys_name,  # type: ignore[arg-type]
                    cases=pooled_cat_cases,
                    runs=pooled_cat_runs,
                    retrieval_k=retrieval_k,
                )
            cat_sys[sys_name] = cat_rep.model_dump(mode="json")
        by_category[cat] = cat_sys

    # Paired case-repetition comparisons (AURA vs each baseline on token/latency/tool parity)
    paired_comparisons: dict[str, Any] = {}
    if "aura" in systems:
        for base in [s for s in systems if s != "aura"]:
            pairs = 0
            aura_token_diffs: list[int] = []
            aura_latency_diffs: list[int] = []
            for rep in range(1, reps + 1):
                for c in selected_cases:
                    a_turns = [
                        obs_by_sys_rep[("aura", rep)].get((c.case_id, t.turn_id))
                        for t in c.turns
                    ]
                    b_turns = [
                        obs_by_sys_rep[(base, rep)].get((c.case_id, t.turn_id))
                        for t in c.turns
                    ]
                    if all(x and x.status == "completed" for x in a_turns) and all(
                        y and y.status == "completed" for y in b_turns
                    ):
                        pairs += 1
                        a_toks = [
                            mc.total_tokens
                            for x in a_turns
                            if x
                            for mc in x.model_calls
                        ]
                        b_toks = [
                            mc.total_tokens
                            for y in b_turns
                            if y
                            for mc in y.model_calls
                        ]
                        if a_toks and b_toks and all(t is not None for t in a_toks) and all(
                            t is not None for t in b_toks
                        ):
                            aura_token_diffs.append(sum(a_toks) - sum(b_toks))  # type: ignore[arg-type]
                        a_lat = sum(x.wall_clock_ms or 0 for x in a_turns if x)
                        b_lat = sum(y.wall_clock_ms or 0 for y in b_turns if y)
                        aura_latency_diffs.append(a_lat - b_lat)
            paired_comparisons[f"aura_vs_{base}"] = {
                "completed_paired_case_units": pairs,
                "mean_token_delta_aura_minus_baseline": (
                    round(sum(aura_token_diffs) / len(aura_token_diffs), 2)
                    if aura_token_diffs
                    else None
                ),
                "mean_wall_clock_ms_delta_aura_minus_baseline": (
                    round(sum(aura_latency_diffs) / len(aura_latency_diffs), 2)
                    if aura_latency_diffs
                    else None
                ),
            }

    prev_warmup = warmup_telemetry
    if prev_warmup is None and isinstance(experiment.summary_json, dict):
        prev_warmup = experiment.summary_json.get("warmup_telemetry")

    from app.evaluation.answer_review import summarize_experiment_human_reviews

    human_review = summarize_experiment_human_reviews(db, exp=experiment)
    human_per_sys = human_review.get("per_system") or {}
    for sys_name, sys_entry in per_system.items():
        rev_sys = human_per_sys.get(sys_name)
        if rev_sys and isinstance(sys_entry, dict):
            metrics_dict = sys_entry.get("metrics")
            if isinstance(metrics_dict, dict) and rev_sys.get("adjudicated_rubric") is not None:
                metrics_dict["rubric_summary"] = rev_sys["adjudicated_rubric"]

    return {
        "evidence_tier": (
            "development_evidence_unreviewed"
            if experiment.mode == "development_smoke"
            else (experiment.manifest_json or {}).get("dataset_status", "candidate_unreviewed")
        ),
        "rubric_review_status": human_review["rubric_review_status"],
        "human_review_summary": {
            "rubric_version": human_review["rubric_version"],
            "rubric_review_status": human_review["rubric_review_status"],
            "eligible_responses": human_review["eligible_responses"],
            "dual_reviewed_count": human_review["dual_reviewed_count"],
            "pending_count": human_review["pending_count"],
            "agreement_count": human_review["agreement_count"],
            "disagreement_count": human_review["disagreement_count"],
            "disagreements_pending_adjudication_count": human_review[
                "disagreements_pending_adjudication_count"
            ],
            "adjudicated_count": human_review["adjudicated_count"],
            "contains_synthetic_test_labels": human_review["contains_synthetic_test_labels"],
            "per_system": human_per_sys,
        },
        "coverage": {
            "total_scheduled_turns": len(rows),
            "completed_turns": counts_by_status["completed"],
            "failed_turns": counts_by_status["failed"],
            "blocked_turns": counts_by_status["blocked"],
            "cancelled_turns": counts_by_status["cancelled"],
            "pending_turns": counts_by_status["pending"],
            "running_turns": counts_by_status["running"],
        },
        "warmup_telemetry": prev_warmup,
        "per_system": per_system,
        "per_category": by_category,
        "per_repetition": per_repetition,
        "paired_comparisons": paired_comparisons,
    }


def _frozen_gen_config_from_manifest(exp: Experiment, settings: Settings) -> dict[str, Any]:
    gc = exp.generation_config or {}
    return {
        "model": str(gc.get("model_name") or exp.model_name),
        "temperature": float(gc.get("temperature", settings.ollama_temperature)),
        "num_ctx": int(gc.get("num_ctx", settings.ollama_num_ctx)),
        "num_predict": int(gc.get("num_predict", settings.ollama_max_tokens)),
        "seed": gc.get("seed", settings.ollama_seed),
        "keep_alive": str(gc.get("keep_alive", settings.ollama_keep_alive)),
        "connect_timeout_seconds": float(
            gc.get("connect_timeout_seconds", settings.ollama_connect_timeout_seconds)
        ),
        "read_timeout_seconds": float(
            gc.get("read_timeout_seconds", settings.ollama_read_timeout_seconds)
        ),
        "total_timeout_seconds": float(
            gc.get("total_timeout_seconds", settings.ollama_timeout_seconds)
        ),
        "max_retries": int(gc.get("max_retries", settings.ollama_max_retries)),
        "structured_repair_attempts": int(
            gc.get("structured_repair_attempts", settings.ollama_structured_repair_attempts)
        ),
    }


async def _run_warmup_call(
    adapter: OllamaAdapter,
    *,
    exp: Experiment,
    settings: Settings,
) -> dict[str, Any]:
    gc = _frozen_gen_config_from_manifest(exp, settings)
    cfg = FrozenGenerationConfig(
        model=gc["model"],
        temperature=0.0,
        num_ctx=min(1024, gc["num_ctx"]),
        num_predict=8,
        seed=gc["seed"],
        keep_alive=gc["keep_alive"],
        connect_timeout_seconds=gc["connect_timeout_seconds"],
        read_timeout_seconds=gc["read_timeout_seconds"],
        total_timeout_seconds=min(30.0, gc["total_timeout_seconds"]),
        max_retries=0,
        structured_repair_attempts=0,
    )
    t0 = time.perf_counter()
    try:
        res = await adapter.generate_text(
            messages=[ChatMessage(role="user", content="Warm-up probe. Reply with READY.")],
            purpose="diagnostic",
            config=cfg,
            schema_or_prompt_version="exp-warmup-v1.0.0",
            user_id=exp.user_id,
            settings=settings,
        )
        tele = res.final_telemetry or (res.attempts[-1] if res.attempts else None)
        return {
            "status": "completed",
            "excluded_from_primary_totals": True,
            "model_name": cfg.model,
            "model_digest": tele.model_digest if tele else None,
            "wall_clock_ms": max(0, int(round((time.perf_counter() - t0) * 1000))),
            "total_tokens": tele.total_tokens if tele else None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "excluded_from_primary_totals": True,
            "model_name": cfg.model,
            "wall_clock_ms": max(0, int(round((time.perf_counter() - t0) * 1000))),
            "error": str(exc)[:300],
        }


async def execute_next_experiment_step(
    session_factory: sessionmaker[Session],
    *,
    experiment_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    settings: Settings,
    adapter: OllamaAdapter,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    job_id: uuid.UUID | None = None,
    expected_fencing_token: int | None = None,
    worker_id: str | None = None,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
) -> dict[str, Any]:
    """Execute the next pending `(system, case, repetition)` unit sequentially without holding long DB locks."""
    from app.evaluation.validation import load_fixtures_from_dir
    from app.worker.document_worker import ClaimedJob, renew_job_lease_and_check_active

    emb = embedding_service or get_embedding_service(settings)

    with session_factory() as db:
        exp = db.execute(
            select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == owner_user_id)
        ).scalar_one_or_none()
        if exp is None:
            return {"status": "aborted", "reason": "RESOURCE_NOT_FOUND"}
        if exp.status in ("completed", "failed", "cancelled"):
            return {"status": exp.status, "more_pending": False}

        # Recover any interrupted 'running' turn from an earlier crashed worker before advancing:
        # mark interrupted turn failed + block dependent turns, preserving costs cleanly without replay.
        interrupted_cruns = list(
            db.execute(
                select(CaseRun)
                .where(
                    CaseRun.experiment_id == exp.id,
                    CaseRun.user_id == owner_user_id,
                    CaseRun.status == "running",
                )
                .with_for_update()
            ).scalars()
        )
        if interrupted_cruns:
            rec_now = _utc_now()
            for ic in interrupted_cruns:
                ic.status = "failed"
                ic.finished_at = rec_now
                ic.error_message = (
                    "Turn interrupted by worker crash; partial costs preserved and dependent turns blocked."
                )
                dep_rows = list(
                    db.execute(
                        select(CaseRun)
                        .where(
                            CaseRun.experiment_id == exp.id,
                            CaseRun.user_id == owner_user_id,
                            CaseRun.system_type == ic.system_type,
                            CaseRun.case_id == ic.case_id,
                            CaseRun.repetition == ic.repetition,
                            CaseRun.turn_number > ic.turn_number,
                            CaseRun.status == "pending",
                        )
                        .with_for_update()
                    ).scalars()
                )
                for dr in dep_rows:
                    dr.status = "blocked"
                    dr.finished_at = rec_now
                    dr.error_message = f"Blocked after interrupted failure on turn {ic.turn_number}."
            db.commit()

        selected_cases = _load_selected_cases_for_experiment(
            exp, dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
        )
        cases_by_id = {c.case_id: c for c in selected_cases}
        manifest = exp.manifest_json or {}
        try:
            verify_manifest_for_resume(
                manifest=manifest,
                settings=settings,
                dataset_dir=dataset_dir,
                fixtures_dir=fixtures_dir,
            )
        except ApiError as drift_exc:
            exp.status = "failed"
            exp.finished_at = _utc_now()
            exp.error_message = f"[{drift_exc.code}] {drift_exc.message}"
            db.commit()
            return {"status": "failed", "more_pending": False, "error": exp.error_message}
        warmup_enabled = bool(
            (manifest.get("concurrency_and_warmup_policy") or {}).get("warmup_enabled", True)
        )
        warmup_done = bool(
            isinstance(exp.summary_json, dict) and exp.summary_json.get("warmup_telemetry") is not None
        )
        should_cancel = exp.cancellation_requested_at is not None

        if should_cancel:
            now = _utc_now()
            pending_rows = list(
                db.execute(
                    select(CaseRun)
                    .where(
                        CaseRun.experiment_id == exp.id,
                        CaseRun.user_id == owner_user_id,
                        CaseRun.status == "pending",
                    )
                    .with_for_update()
                ).scalars()
            )
            for cr in pending_rows:
                cr.status = "cancelled"
                cr.finished_at = now
            exp.status = "cancelled"
            exp.finished_at = now
            exp.summary_json = compute_experiment_summary(
                db, experiment=exp, selected_cases=selected_cases
            )
            db.commit()
            return {"status": "cancelled", "more_pending": False}

        next_pending = db.execute(
            select(CaseRun)
            .where(
                CaseRun.experiment_id == exp.id,
                CaseRun.user_id == owner_user_id,
                CaseRun.status == "pending",
            )
            .order_by(CaseRun.execution_order.asc(), CaseRun.turn_number.asc())
            .limit(1)
        ).scalar_one_or_none()

        if next_pending is None:
            now = _utc_now()
            exp.status = "completed"
            exp.finished_at = exp.finished_at or now
            exp.summary_json = compute_experiment_summary(
                db, experiment=exp, selected_cases=selected_cases
            )
            db.commit()
            return {"status": "completed", "more_pending": False}

        target_sys: SystemName = next_pending.system_type  # type: ignore[assignment]
        target_case_id = next_pending.case_id
        target_rep = next_pending.repetition
        target_order = next_pending.execution_order or 1
        gen_cfg_dict = _frozen_gen_config_from_manifest(exp, settings)
        exp_model_name = exp.model_name
        exp_prompt_bundle = (
            settings.aura_prompt_bundle_version
            if target_sys in AURA_VARIANT_SYSTEMS
            else settings.baseline_prompt_bundle_version
        )
        exp_id_val = exp.id

    warmup_tele: dict[str, Any] | None = None
    if warmup_enabled and not warmup_done:
        with session_factory() as db:
            exp_obj = db.get(Experiment, exp_id_val)
        if exp_obj is not None:
            warmup_tele = await _run_warmup_call(adapter, exp=exp_obj, settings=settings)
            with session_factory() as db:
                exp_row = db.get(Experiment, exp_id_val)
                if exp_row is not None:
                    exp_row.summary_json = compute_experiment_summary(
                        db,
                        experiment=exp_row,
                        selected_cases=selected_cases,
                        warmup_telemetry=warmup_tele,
                    )
                    if not exp_row.model_digest and warmup_tele.get("model_digest"):
                        exp_row.model_digest = str(warmup_tele["model_digest"])
                    db.commit()

    fixtures, fx_errs, _ = load_fixtures_from_dir(fixtures_dir)
    if fx_errs or target_case_id not in cases_by_id:
        with session_factory() as db:
            exp_row = db.get(Experiment, exp_id_val)
            if exp_row is not None:
                exp_row.status = "failed"
                exp_row.finished_at = _utc_now()
                exp_row.error_message = f"Dataset/fixture missing for case {target_case_id}."
                db.commit()
        return {"status": "failed", "more_pending": False}

    case = cases_by_id[target_case_id]

    # Provision isolated non-login principal, conversation, setup messages, and fixture docs
    with session_factory() as db:
        principal, conv, fixture_to_doc, short_prefix_to_fixture = provision_isolated_case_environment(
            db,
            owner_user_id=owner_user_id,
            experiment_id=exp_id_val,
            case=case,
            system_type=target_sys,
            repetition=target_rep,
            fixtures=fixtures,
            embedding_service=emb,
            settings=settings,
        )
        principal_id = principal.id
        conv_id = conv.id
        await index_setup_messages_if_needed(
            db,
            principal=principal,
            conv=conv,
            system_type=target_sys,
            embedding_service=emb,
            settings=settings,
        )
        db.execute(
            CaseRun.__table__.update()
            .where(
                CaseRun.experiment_id == exp_id_val,
                CaseRun.user_id == owner_user_id,
                CaseRun.system_type == target_sys,
                CaseRun.case_id == target_case_id,
                CaseRun.repetition == target_rep,
            )
            .values(eval_principal_user_id=principal_id, conversation_id=conv_id)
        )
        db.commit()

    msg_id_to_turn_id: dict[uuid.UUID, str] = {}
    for sm in case.initial_conditions.shared_setup_messages:
        # Resolve setup message IDs for retrieval provenance matching
        pass
    with session_factory() as db:
        setup_rows = list(
            db.execute(
                select(Message)
                .where(Message.user_id == principal_id, Message.conversation_id == conv_id)
                .order_by(Message.sequence_num.asc())
            ).scalars()
        )
        for s_spec, s_row in zip(case.initial_conditions.shared_setup_messages, setup_rows):
            msg_id_to_turn_id[s_row.id] = s_spec.setup_msg_id

    claim_stub = (
        ClaimedJob(
            job_id=job_id,
            user_id=owner_user_id,
            job_type="execute_experiment_step",
            document_id=None,
            run_id=None,
            target_version=0,
            payload_json={"experiment_id": str(exp_id_val)},
            attempts=1,
            max_attempts=settings.worker_max_attempts,
            fencing_token=expected_fencing_token,
            worker_id=worker_id or "exp-step",
        )
        if (job_id is not None and expected_fencing_token is not None)
        else None
    )

    unit_aborted_reason: str | None = None
    for turn in case.turns:
        with session_factory() as db:
            exp_check = db.get(Experiment, exp_id_val)
            crun = db.execute(
                select(CaseRun)
                .where(
                    CaseRun.experiment_id == exp_id_val,
                    CaseRun.user_id == owner_user_id,
                    CaseRun.system_type == target_sys,
                    CaseRun.case_id == target_case_id,
                    CaseRun.repetition == target_rep,
                    CaseRun.turn_number == turn.turn_number,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if crun is None or crun.status != "pending":
                continue

            if exp_check is None or exp_check.cancellation_requested_at is not None:
                crun.status = "cancelled"
                crun.finished_at = _utc_now()
                unit_aborted_reason = "cancelled"
                db.commit()
                break

            if unit_aborted_reason == "failed":
                crun.status = "blocked"
                crun.finished_at = _utc_now()
                crun.error_message = "Blocked due to previous turn failure in this case."
                db.commit()
                continue
            elif unit_aborted_reason == "cancelled":
                crun.status = "cancelled"
                crun.finished_at = _utc_now()
                db.commit()
                continue

            principal_row = db.get(User, principal_id)
            conv_row = db.get(Conversation, conv_id)
            if principal_row is None or conv_row is None:
                crun.status = "failed"
                crun.finished_at = _utc_now()
                crun.error_message = "Isolated principal or conversation missing."
                unit_aborted_reason = "failed"
                db.commit()
                continue

            # Apply declared lifecycle/setup actions strictly at the declared pre-turn point
            active_task = apply_turn_setup_actions(
                db,
                principal=principal_row,
                conv=conv_row,
                system_type=target_sys,
                actions=turn.setup_actions,
                turn_number=turn.turn_number,
            )

            # Resolve authorized runtime document IDs (never passing ground truth)
            sel_refs = turn.selected_document_refs or case.initial_conditions.default_selected_fixture_ids
            sel_doc_strs = [str(fixture_to_doc[ref]) for ref in sel_refs if ref in fixture_to_doc]

            max_seq = db.execute(
                select(func.coalesce(func.max(Message.sequence_num), 0)).where(
                    Message.conversation_id == conv_id,
                    Message.user_id == principal_id,
                )
            ).scalar_one()

            user_msg = Message(
                user_id=principal_id,
                conversation_id=conv_id,
                run_id=None,
                role="user",
                content=turn.user_message,
                sequence_num=int(max_seq) + 1,
                status="completed",
                state_extraction_eligible=(target_sys in AURA_VARIANT_SYSTEMS),
                is_diagnostic=False,
            )
            db.add(user_msg)
            db.flush()
            msg_id_to_turn_id[user_msg.id] = turn.turn_id

            run_row = Run(
                user_id=principal_id,
                conversation_id=conv_id,
                task_id=active_task.id if (target_sys in AURA_VARIANT_SYSTEMS and active_task is not None) else None,
                user_message_id=user_msg.id,
                system_type=target_sys,
                status="pending",
                attempt_count=1,
                selected_document_ids=sel_doc_strs,
                memory_generation_at_start=principal_row.memory_generation,
                model_name=exp_model_name,
                generation_config=gen_cfg_dict,
                prompt_bundle_version=exp_prompt_bundle,
            )
            db.add(run_row)
            db.flush()
            user_msg.run_id = run_row.id

            bind_validated_case_run_execution(
                db,
                case_run=crun,
                principal=principal_row,
                conversation=conv_row,
                run=run_row,
            )
            crun.run_id = run_row.id
            crun.status = "running"
            crun.attempt_count = 1
            crun.started_at = _utc_now()
            db.commit()
            run_id_val = run_row.id
            crun_id_val = crun.id

        # Renew worker lease cleanly outside long TX if running inside worker loop
        if claim_stub is not None:
            with session_factory() as db:
                j_row = db.get(Job, claim_stub.job_id)
                resolved_worker_id = (
                    j_row.lease_owner if (j_row is not None and j_row.lease_owner) else claim_stub.worker_id
                )
                active_claim = ClaimedJob(
                    job_id=claim_stub.job_id,
                    user_id=claim_stub.user_id,
                    document_id=None,
                    target_version=0,
                    attempts=claim_stub.attempts,
                    max_attempts=claim_stub.max_attempts,
                    fencing_token=claim_stub.fencing_token,
                    worker_id=resolved_worker_id,
                    job_type="execute_experiment_step",
                    run_id=None,
                    payload_json=claim_stub.payload_json,
                )
                active, stop_r = renew_job_lease_and_check_active(
                    db, claim=active_claim, settings=settings, stage=f"{target_sys}:{target_case_id}:t{turn.turn_number}"[:32]
                )
                if not active:
                    is_cancel_stop = stop_r in ("cancelled", "CANCELLED_OR_DELETED")
                    with session_factory() as cancel_db:
                        cr_upd = cancel_db.get(CaseRun, crun_id_val)
                        if cr_upd is not None and cr_upd.status == "running":
                            cr_upd.status = "cancelled" if is_cancel_stop else "failed"
                            cr_upd.finished_at = _utc_now()
                            cr_upd.error_message = f"Worker lease stopped: {stop_r}"
                        rem_stops = list(
                            cancel_db.execute(
                                select(CaseRun).where(
                                    CaseRun.experiment_id == exp_id_val,
                                    CaseRun.user_id == owner_user_id,
                                    CaseRun.system_type == target_sys,
                                    CaseRun.case_id == target_case_id,
                                    CaseRun.repetition == target_rep,
                                    CaseRun.turn_number > turn.turn_number,
                                    CaseRun.status == "pending",
                                )
                            ).scalars()
                        )
                        for rrow in rem_stops:
                            rrow.status = "cancelled" if is_cancel_stop else "blocked"
                            rrow.finished_at = _utc_now()
                            if not is_cancel_stop:
                                rrow.error_message = f"Blocked after lease failure on turn {turn.turn_number}."
                        cancel_db.commit()
                    unit_aborted_reason = "cancelled" if is_cancel_stop else "failed"
                    break

        t_turn0 = time.perf_counter()
        turn_err_msg: str | None = None
        try:
            if target_sys in AURA_VARIANT_SYSTEMS:
                await execute_aura_run(
                    session_factory,
                    run_id=run_id_val,
                    adapter=adapter,
                    settings=settings,
                    embedding_service=emb,
                )
            else:
                await execute_baseline_run(
                    session_factory,
                    run_id=run_id_val,
                    user_id=principal_id,
                    settings=settings,
                    adapter=adapter,
                    embedding_service=emb,
                )
        except Exception as exc:  # noqa: BLE001
            turn_err_msg = f"{type(exc).__name__}: {exc}"[:400]

        wall_ms = max(0, int(round((time.perf_counter() - t_turn0) * 1000)))
        cond = "cold" if (not warmup_enabled and target_order == 1 and turn.turn_number == 1) else "warm"

        with session_factory() as db:
            run_done = db.get(Run, run_id_val)
            asst_done = (
                db.get(Message, run_done.assistant_message_id)
                if (run_done is not None and run_done.assistant_message_id is not None)
                else None
            )
            if asst_done is not None:
                msg_id_to_turn_id[asst_done.id] = turn.turn_id

            obs = _build_observed_turn_run(
                db,
                case_id=case.case_id,
                turn_id=turn.turn_id,
                system_type=target_sys,
                run_row=run_done,
                asst_msg=asst_done,
                wall_clock_ms=wall_ms,
                condition=cond,
                msg_id_to_turn_id=msg_id_to_turn_id,
                short_prefix_to_fixture=short_prefix_to_fixture,
            )

            # Evaluate single-turn report snapshot onto CaseRun.results_json cleanly
            turn_only_case = case.model_copy(update={"turns": [turn]})
            turn_eval = evaluate_system_runs(
                system_type=target_sys,
                cases=[turn_only_case],
                runs=[obs],
            )
            turn_eval_dict = turn_eval.model_dump(mode="json")
            if target_sys in AURA_VARIANT_SYSTEMS and turn.turn_number < len(case.turns):
                # Do not treat non-final turn_number < len(case.turns) as the case's final preference turn
                lp = turn_eval_dict["state_metrics"].get("latest_preference_accuracy")
                if isinstance(lp, dict):
                    lp["value"] = None
                    lp["numerator"] = 0.0
                    lp["denominator"] = 0.0
                    lp["notes"] = "Not evaluated on intermediate turn (only final turn of case)."

            crun_done = db.get(CaseRun, crun_id_val)
            if crun_done is not None:
                final_turn_status = (
                    obs.status if obs.status in ("completed", "failed", "cancelled") else "failed"
                )
                if turn_err_msg and final_turn_status == "completed":
                    final_turn_status = "failed"
                crun_done.status = final_turn_status
                crun_done.finished_at = _utc_now()
                crun_done.error_message = turn_err_msg or (run_done.error_message if run_done else None)
                crun_done.results_json = {
                    "turn_id": turn.turn_id,
                    "observed_turn_run": obs.model_dump(mode="json"),
                    "turn_metrics": turn_eval_dict,
                    "effective_state_snapshot": (
                        run_done.effective_state_snapshot
                        if (run_done and target_sys in AURA_VARIANT_SYSTEMS)
                        else None
                    ),
                    "plan_record": run_done.plan_record if run_done else None,
                    "retrieval_result": run_done.retrieval_result_json if run_done else None,
                    "tool_results": run_done.tool_results if run_done else None,
                    "rubric_status": "pending_human_review",
                }
                if final_turn_status == "failed":
                    unit_aborted_reason = "failed"
                elif final_turn_status == "cancelled":
                    unit_aborted_reason = "cancelled"
            db.commit()

        # If a turn failed or was cancelled, propagate blocked/cancelled immediately to remaining turns of this case-unit
        if unit_aborted_reason in ("failed", "cancelled"):
            with session_factory() as db:
                rem = list(
                    db.execute(
                        select(CaseRun)
                        .where(
                            CaseRun.experiment_id == exp_id_val,
                            CaseRun.user_id == owner_user_id,
                            CaseRun.system_type == target_sys,
                            CaseRun.case_id == target_case_id,
                            CaseRun.repetition == target_rep,
                            CaseRun.turn_number > turn.turn_number,
                            CaseRun.status == "pending",
                        )
                        .with_for_update()
                    ).scalars()
                )
                now = _utc_now()
                for rr in rem:
                    rr.status = "blocked" if unit_aborted_reason == "failed" else "cancelled"
                    rr.finished_at = now
                    if unit_aborted_reason == "failed":
                        rr.error_message = f"Blocked after failure on turn {turn.turn_number}."
                db.commit()
            break

    # Finalize this step cleanly: recompute summary & chain next step job if pending work remains
    with session_factory() as db:
        exp_fin = db.execute(
            select(Experiment)
            .where(Experiment.id == exp_id_val, Experiment.user_id == owner_user_id)
            .with_for_update()
        ).scalar_one_or_none()
        if exp_fin is None:
            return {"status": "aborted", "more_pending": False}

        now = _utc_now()
        if exp_fin.cancellation_requested_at is not None:
            left_pending = list(
                db.execute(
                    select(CaseRun)
                    .where(
                        CaseRun.experiment_id == exp_id_val,
                        CaseRun.user_id == owner_user_id,
                        CaseRun.status == "pending",
                    )
                    .with_for_update()
                ).scalars()
            )
            for lp in left_pending:
                lp.status = "cancelled"
                lp.finished_at = now
            exp_fin.status = "cancelled"
            exp_fin.finished_at = now
            more_pending = False
        else:
            rem_count = db.execute(
                select(func.count(CaseRun.id)).where(
                    CaseRun.experiment_id == exp_id_val,
                    CaseRun.user_id == owner_user_id,
                    CaseRun.status == "pending",
                )
            ).scalar_one()
            more_pending = int(rem_count) > 0
            if more_pending:
                _enqueue_experiment_step_job(
                    db, exp=exp_fin, settings=settings, exclude_job_id=job_id
                )
            else:
                exp_fin.status = "completed"
                exp_fin.finished_at = now

        exp_fin.summary_json = compute_experiment_summary(
            db, experiment=exp_fin, selected_cases=selected_cases
        )
        db.commit()
        return {"status": exp_fin.status, "more_pending": more_pending}


def export_experiment_report(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
) -> dict[str, Any]:
    """Build complete reproducible JSON report for an owned Experiment."""
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == owner_user_id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    cruns = list(
        db.execute(
            select(CaseRun)
            .where(CaseRun.experiment_id == exp.id, CaseRun.user_id == owner_user_id)
            .order_by(CaseRun.execution_order.asc(), CaseRun.turn_number.asc())
        ).scalars()
    )
    verify_case_runs_ownership(
        db, owner_user_id=owner_user_id, experiment_id=exp.id, case_runs=cruns
    )
    return {
        "export_schema_version": "exp-export-v1.0.0",
        "exported_at_utc": _utc_now().isoformat(),
        "experiment": {
            "id": str(exp.id),
            "user_id": str(exp.user_id),
            "name": exp.name,
            "mode": exp.mode,
            "split": exp.split,
            "status": exp.status,
            "dataset_version": exp.dataset_version,
            "dataset_release_version": exp.dataset_release_version,
            "dataset_hash": exp.dataset_hash,
            "config_hash": exp.config_hash,
            "model_name": exp.model_name,
            "model_digest": exp.model_digest,
            "ablation_config": exp.ablation_config,
            "execution_seed": exp.execution_seed,
            "repetitions": exp.repetitions,
            "created_at": exp.created_at.isoformat() if exp.created_at else None,
            "started_at": exp.started_at.isoformat() if exp.started_at else None,
            "finished_at": exp.finished_at.isoformat() if exp.finished_at else None,
            "cancellation_requested_at": (
                exp.cancellation_requested_at.isoformat() if exp.cancellation_requested_at else None
            ),
            "error_message": exp.error_message,
        },
        "manifest": exp.manifest_json,
        "summary": exp.summary_json,
        "case_runs": [
            {
                "id": str(cr.id),
                "execution_order": cr.execution_order,
                "system_type": cr.system_type,
                "case_id": cr.case_id,
                "repetition": cr.repetition,
                "turn_number": cr.turn_number,
                "status": cr.status,
                "is_warmup": cr.is_warmup,
                "eval_principal_user_id": (
                    str(cr.eval_principal_user_id) if cr.eval_principal_user_id else None
                ),
                "conversation_id": str(cr.conversation_id) if cr.conversation_id else None,
                "run_id": str(cr.run_id) if cr.run_id else None,
                "attempt_count": cr.attempt_count,
                "error_message": cr.error_message,
                "started_at": cr.started_at.isoformat() if cr.started_at else None,
                "finished_at": cr.finished_at.isoformat() if cr.finished_at else None,
                "results": cr.results_json,
            }
            for cr in cruns
        ],
    }
