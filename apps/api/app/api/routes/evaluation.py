"""Owner-scoped authenticated API routes for Module 12 evaluation experiments."""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.db.models import CaseRun, Document, DocumentChunk, Experiment, Job, Message, ModelCall, Run
from app.db.session import get_db
from app.evaluation.ablations import ABLATION_VARIANT_SPECS
from app.evaluation.answer_review import (
    MAX_IMPORT_BYTES,
    build_answer_review_packet,
    import_answer_reviews,
    parse_answer_review_upload,
    render_blank_reviewer_csv,
    summarize_experiment_human_reviews,
)
from app.evaluation.dataset_contract import DatasetSplit
from app.evaluation.isolation import verify_case_runs_ownership
from app.evaluation.manifest import (
    CANDIDATE_DATASET_VERSION,
    SCORER_VERSION,
    SMOKE_MAX_CASES,
    list_registered_datasets,
)
from app.evaluation.metrics import SystemName
from app.evaluation.runner import (
    cancel_experiment,
    create_experiment,
    export_experiment_report,
    resume_experiment,
    start_experiment,
)
from app.evaluation.validation import DEFAULT_DATASET_DIR, DEFAULT_DATASETS_ROOT, load_benchmark_cases
from app.models.ollama_adapter import OllamaAdapter
from app.retrieval.config import make_chunk_source_id
from app.schemas.evaluation import (
    AblationVariantCatalogItem,
    AnswerReviewImportRequest,
    AnswerReviewImportResponse,
    AnswerReviewSummaryResponse,
    CaseRunInspectionResponse,
    CaseRunItem,
    CaseRunModelCallItem,
    DatasetCaseSummary,
    DatasetCasesResponse,
    DatasetCatalogEntry,
    DatasetCatalogResponse,
    EvaluationSourceResponse,
    ExperimentCreateRequest,
    ExperimentDetailResponse,
    ExperimentListResponse,
    ExperimentResultsPageResponse,
    ExperimentSummaryItem,
)
from app.services.auth import AuthContext, get_current_auth_context, require_authenticated_csrf
from app.services.rate_limit import check_and_increment_rate_limit

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


def _to_summary_item(exp: Experiment, *, idempotent_replay: bool = False) -> ExperimentSummaryItem:
    systems = list((exp.systems_config or {}).get("systems") or [])
    coverage = dict((exp.summary_json or {}).get("coverage") or {})
    return ExperimentSummaryItem(
        id=exp.id,
        user_id=exp.user_id,
        name=exp.name,
        mode=exp.mode,  # type: ignore[arg-type]
        split=exp.split,  # type: ignore[arg-type]
        dataset_version=exp.dataset_version,
        dataset_release_version=exp.dataset_release_version,
        dataset_hash=exp.dataset_hash,
        config_hash=exp.config_hash,
        prompt_bundle_version=exp.prompt_bundle_version,
        model_name=exp.model_name,
        model_digest=exp.model_digest,
        execution_seed=exp.execution_seed,
        repetitions=exp.repetitions,
        systems=systems,  # type: ignore[arg-type]
        status=exp.status,  # type: ignore[arg-type]
        error_message=exp.error_message,
        created_at=exp.created_at,
        started_at=exp.started_at,
        finished_at=exp.finished_at,
        cancellation_requested_at=exp.cancellation_requested_at,
        coverage=coverage,
        idempotent_replay=idempotent_replay,
    )


def _to_detail_response(
    exp: Experiment,
    *,
    idempotent_replay: bool = False,
    active_execution: dict[str, Any] | None = None,
    worker_warning: str | None = None,
) -> ExperimentDetailResponse:
    base = _to_summary_item(exp, idempotent_replay=idempotent_replay)
    return ExperimentDetailResponse(
        **base.model_dump(),
        generation_config=dict(exp.generation_config or {}),
        manifest=exp.manifest_json,
        summary=exp.summary_json,
        active_execution=active_execution,
        worker_warning=worker_warning,
    )


def _load_cases_index(dataset_version: str) -> dict[str, Any]:
    """Load non-held-out cases keyed by case_id for metadata and annotation inspection."""
    dataset_dir = DEFAULT_DATASET_DIR
    if dataset_version != CANDIDATE_DATASET_VERSION:
        rel_dir = DEFAULT_DATASETS_ROOT / "releases" / dataset_version / "dataset"
        if rel_dir.is_dir():
            dataset_dir = rel_dir
    try:
        cases, _, _ = load_benchmark_cases(dataset_dir)
    except Exception:
        return {}
    return {c.case_id: c for c in cases}


def _csv_safe_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (=, +, -, @, tab, cr) in exported cells."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _matches_metric_failure(cr: CaseRun, metric_failure: str) -> bool:
    """Filter CaseRun rows by turn-level metric failure category."""
    res = cr.results_json or {}
    tm = res.get("turn_metrics") or {}
    obs = res.get("observed_turn_run") or {}
    if metric_failure == "state_mismatch":
        st = (tm.get("state_metrics") or {}).get("state_field_value_scope_accuracy") or {}
        return st.get("denominator", 0) > 0 and (st.get("numerator") or 0) < st.get("denominator", 0)
    if metric_failure == "tool_mismatch":
        ts = (tm.get("tool_selection") or {}).get("all_eligible_attempted") or {}
        return ts.get("denominator", 0) > 0 and (ts.get("numerator") or 0) < ts.get("denominator", 0)
    if metric_failure == "calculator_mismatch":
        ce = (tm.get("calculator_exact") or {}).get("all_eligible_attempted") or {}
        return ce.get("denominator", 0) > 0 and (ce.get("numerator") or 0) < ce.get("denominator", 0)
    if metric_failure == "citation_invalid":
        cv = (tm.get("citation_id_validity") or {}).get("all_eligible_attempted") or {}
        return (cv.get("denominator", 0) > 0 and (cv.get("numerator") or 0) < cv.get("denominator", 0)) or (
            obs.get("rag_outcome") == "citation_validation_failed"
        )
    if metric_failure == "explicit_constraint_failed":
        ec = (tm.get("explicit_constraints") or {}).get("all_eligible_attempted") or {}
        return ec.get("denominator", 0) > 0 and (ec.get("numerator") or 0) < ec.get("denominator", 0)
    if metric_failure == "any_failure":
        return any(
            _matches_metric_failure(cr, kind)
            for kind in (
                "state_mismatch",
                "tool_mismatch",
                "calculator_mismatch",
                "citation_invalid",
                "explicit_constraint_failed",
            )
        )
    return True


def _case_run_to_item(cr: CaseRun, *, category: str | None = None) -> CaseRunItem:
    return CaseRunItem(
        id=cr.id,
        experiment_id=cr.experiment_id,
        execution_order=cr.execution_order,
        system_type=cr.system_type,  # type: ignore[arg-type]
        case_id=cr.case_id,
        primary_category=category,
        repetition=cr.repetition,
        turn_number=cr.turn_number,
        status=cr.status,  # type: ignore[arg-type]
        is_warmup=cr.is_warmup,
        eval_principal_user_id=cr.eval_principal_user_id,
        conversation_id=cr.conversation_id,
        run_id=cr.run_id,
        attempt_count=cr.attempt_count,
        error_message=cr.error_message,
        started_at=cr.started_at,
        finished_at=cr.finished_at,
        created_at=cr.created_at,
        results=cr.results_json,
    )


async def _probe_model_digest_best_effort(request: Request, model_name: str) -> str | None:
    adapter: OllamaAdapter | None = getattr(request.app.state, "ollama_adapter", None)
    if adapter is None:
        return None
    try:
        return await adapter.resolve_model_digest(model_name)
    except Exception:
        return None


@router.get(
    "/datasets",
    response_model=DatasetCatalogResponse,
    summary="List registered evaluation candidate datasets and sealed releases",
)
def get_datasets(
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    settings: Settings = Depends(get_settings),
) -> DatasetCatalogResponse:
    _ = auth
    response.headers["Cache-Control"] = "no-store"
    raw = list_registered_datasets()
    supported_models = list(
        dict.fromkeys([settings.ollama_active_model, settings.ollama_experiment_model])
    )
    return DatasetCatalogResponse(
        datasets=[DatasetCatalogEntry.model_validate(item) for item in raw],
        supported_models=supported_models,
        default_model=settings.ollama_active_model,
        experiment_model=settings.ollama_experiment_model,
        default_generation_config={
            "temperature": settings.ollama_temperature,
            "num_ctx": settings.ollama_num_ctx,
            "num_predict": settings.ollama_max_tokens,
            "seed": settings.ollama_seed,
        },
        prompt_bundle_version=settings.aura_prompt_bundle_version,
        scorer_version=SCORER_VERSION,
        smoke_max_cases=SMOKE_MAX_CASES,
        ablation_variants=[
            AblationVariantCatalogItem(
                system_type=spec.variant_id,  # type: ignore[arg-type]
                spec_version=spec.variant_version,
                ablation_axis=spec.variant_id,
                display_name=spec.display_name,
                description=spec.changed_component,
                kept_components=[spec.unchanged_components],
                removed_component=spec.changed_component,
                state_applicable=True,
            )
            for spec in ABLATION_VARIANT_SPECS.values()
        ],
    )


@router.get(
    "/datasets/{dataset_version}/cases",
    response_model=DatasetCasesResponse,
    summary="List non-sensitive case metadata for a dataset split (held-out blocked unless sealed)",
)
def get_dataset_cases(
    dataset_version: str,
    response: Response,
    split: DatasetSplit = Query(default="dev"),
    auth: AuthContext = Depends(get_current_auth_context),
) -> DatasetCasesResponse:
    _ = auth
    response.headers["Cache-Control"] = "no-store"
    catalog = list_registered_datasets()
    entry = next(
        (
            item
            for item in catalog
            if item.get("dataset_version") == dataset_version
            or item.get("release_version") == dataset_version
        ),
        None,
    )
    if entry is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Dataset version not found.")

    if split == "held_out_candidate":
        raise ApiError(
            status_code=403,
            code="RELEASE_GATE_BLOCKED",
            message="Held-out candidate split is protected and cannot be browsed or executed before human review and sealing.",
        )
    if split == "validation" and entry.get("status") != "sealed_release":
        raise ApiError(
            status_code=403,
            code="RELEASE_GATE_BLOCKED",
            message="Validation split requires an approved, human-reviewed sealed release.",
        )

    cases_map = _load_cases_index(dataset_version)
    split_cases = [
        DatasetCaseSummary(
            case_id=c.case_id,
            scenario_family_id=c.scenario_family_id,
            split=c.split,
            primary_category=c.primary_category,
            description=c.description,
            turn_count=len(c.turns),
            has_documents=bool(c.initial_conditions.available_fixture_ids),
        )
        for c in cases_map.values()
        if c.split == split
    ]
    split_cases.sort(key=lambda item: item.case_id)
    return DatasetCasesResponse(dataset_version=dataset_version, split=split, cases=split_cases)


@router.get(
    "/experiments",
    response_model=ExperimentListResponse,
    summary="List experiments owned by the current authenticated user",
)
def get_experiments(
    response: Response,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=25, ge=1, le=100),
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> ExperimentListResponse:
    response.headers["Cache-Control"] = "no-store"
    total = int(
        db.execute(
            select(func.count(Experiment.id)).where(Experiment.user_id == auth.user.id)
        ).scalar_one()
    )
    rows = list(
        db.execute(
            select(Experiment)
            .where(Experiment.user_id == auth.user.id)
            .order_by(Experiment.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).scalars()
    )
    return ExperimentListResponse(
        experiments=[_to_summary_item(r) for r in rows],
        total=total,
    )


@router.post(
    "/experiments",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reproducible evaluation experiment with strict mode/release gate enforcement",
)
async def post_create_experiment(
    payload: ExperimentCreateRequest,
    request: Request,
    response: Response,
    idempotency_key_hdr: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExperimentDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    check_and_increment_rate_limit(
        db,
        bucket_key=f"eval:create:{auth.user.id}",
        max_attempts=30,
        window_seconds=60,
    )
    key = (idempotency_key_hdr or payload.idempotency_key or "").strip() or None
    target_model = (payload.model_name or settings.ollama_active_model).strip()
    digest = await _probe_model_digest_best_effort(request, target_model)

    exp, replayed = create_experiment(
        db,
        owner_user=auth.user,
        name=payload.name,
        mode=payload.mode,
        split=payload.split,
        systems=payload.systems,
        repetitions=payload.repetitions,
        execution_seed=payload.execution_seed,
        dataset_version=payload.dataset_version,
        dataset_release_version=payload.dataset_release_version,
        case_ids=payload.case_ids,
        max_cases=payload.max_cases,
        model_name=target_model,
        model_digest=digest,
        temperature=payload.temperature,
        num_ctx=payload.num_ctx,
        num_predict=payload.num_predict,
        seed=payload.seed,
        warmup_enabled=payload.warmup_enabled,
        idempotency_key=key,
        settings=settings,
    )
    if payload.start_immediately and exp.status == "pending":
        exp = start_experiment(
            db,
            owner_user_id=auth.user.id,
            experiment_id=exp.id,
            settings=settings,
        )
    return _to_detail_response(exp, idempotent_replay=replayed)


@router.get(
    "/experiments/{experiment_id}",
    response_model=ExperimentDetailResponse,
    summary="Fetch owner-scoped experiment manifest, progress, and aggregated comparison metrics",
)
def get_experiment_detail(
    experiment_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> ExperimentDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    active_row = db.execute(
        select(CaseRun)
        .where(
            CaseRun.experiment_id == exp.id,
            CaseRun.user_id == auth.user.id,
            CaseRun.status == "running",
        )
        .order_by(CaseRun.started_at.desc(), CaseRun.turn_number.desc())
        .limit(1)
    ).scalar_one_or_none()
    active_execution: dict[str, Any] | None = None
    if active_row is not None:
        active_execution = {
            "case_run_id": str(active_row.id),
            "case_id": active_row.case_id,
            "system_type": active_row.system_type,
            "repetition": active_row.repetition,
            "turn_number": active_row.turn_number,
            "started_at": active_row.started_at.isoformat() if active_row.started_at else None,
        }

    worker_warning: str | None = None
    if exp.status == "running":
        latest_job = db.execute(
            select(Job)
            .where(
                Job.user_id == auth.user.id,
                Job.job_type == "experiment_run",
            )
            .order_by(Job.created_at.desc())
            .limit(20)
        ).scalars()
        exp_jobs = [
            j
            for j in latest_job
            if str((j.payload_json or {}).get("experiment_id") or "") == str(exp.id)
        ]
        queued_jobs = [j for j in exp_jobs if j.status == "queued"]
        running_jobs = [j for j in exp_jobs if j.status == "running"]
        now = datetime.now(timezone.utc)
        if queued_jobs and not running_jobs:
            oldest = queued_jobs[-1].created_at
            if oldest is not None and (now - oldest) > timedelta(seconds=10):
                worker_warning = (
                    "Experiment step is queued and waiting for an available evaluation worker."
                )
        elif running_jobs:
            hb = running_jobs[0].heartbeat_at or running_jobs[0].locked_at
            if hb is not None and (now - hb) > timedelta(seconds=45):
                worker_warning = (
                    "Worker heartbeat has not updated recently; interrupted turns will be marked failed cleanly on recovery."
                )

    return _to_detail_response(
        exp,
        active_execution=active_execution,
        worker_warning=worker_warning,
    )


@router.post(
    "/experiments/{experiment_id}/start",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a pending experiment for durable background worker execution",
)
async def post_start_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExperimentDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    check_and_increment_rate_limit(
        db,
        bucket_key=f"eval:ctrl:{auth.user.id}",
        max_attempts=60,
        window_seconds=60,
    )
    exp_pre = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp_pre is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    digest = await _probe_model_digest_best_effort(request, exp_pre.model_name)
    exp = start_experiment(
        db,
        owner_user_id=auth.user.id,
        experiment_id=experiment_id,
        settings=settings,
        current_model_digest=digest,
    )
    return _to_detail_response(exp)


@router.post(
    "/experiments/{experiment_id}/cancel",
    response_model=ExperimentDetailResponse,
    summary="Co-operatively cancel pending/running experiment execution while preserving completed results",
)
def post_cancel_experiment(
    experiment_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> ExperimentDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = cancel_experiment(
        db,
        owner_user_id=auth.user.id,
        experiment_id=experiment_id,
    )
    return _to_detail_response(exp)


@router.post(
    "/experiments/{experiment_id}/resume",
    response_model=ExperimentDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Check config/model drift and resume pending experiment execution",
)
async def post_resume_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExperimentDetailResponse:
    response.headers["Cache-Control"] = "no-store"
    check_and_increment_rate_limit(
        db,
        bucket_key=f"eval:ctrl:{auth.user.id}",
        max_attempts=60,
        window_seconds=60,
    )
    exp_pre = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp_pre is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    digest = await _probe_model_digest_best_effort(request, exp_pre.model_name)
    exp = resume_experiment(
        db,
        owner_user_id=auth.user.id,
        experiment_id=experiment_id,
        settings=settings,
        current_model_digest=digest,
    )
    return _to_detail_response(exp)


@router.get(
    "/experiments/{experiment_id}/results",
    response_model=ExperimentResultsPageResponse,
    summary="List paginated per-turn CaseRun outcomes for an owned experiment",
)
def get_experiment_results(
    experiment_id: uuid.UUID,
    response: Response,
    system_type: SystemName | None = Query(default=None),
    category: str | None = Query(default=None),
    case_id: str | None = Query(default=None),
    repetition: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    metric_failure: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> ExperimentResultsPageResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    cases_map = _load_cases_index(exp.dataset_version)
    filters: list[Any] = [
        CaseRun.experiment_id == experiment_id,
        CaseRun.user_id == auth.user.id,
    ]
    if system_type is not None:
        filters.append(CaseRun.system_type == system_type)
    if case_id is not None:
        filters.append(CaseRun.case_id == case_id)
    if repetition is not None:
        filters.append(CaseRun.repetition == repetition)
    if status_filter is not None:
        filters.append(CaseRun.status == status_filter)
    if category is not None:
        cat_case_ids = [cid for cid, c in cases_map.items() if c.primary_category == category]
        if not cat_case_ids:
            return ExperimentResultsPageResponse(
                experiment_id=experiment_id,
                total=0,
                offset=offset,
                limit=limit,
                items=[],
            )
        filters.append(CaseRun.case_id.in_(cat_case_ids))

    all_matching = list(
        db.execute(
            select(CaseRun)
            .where(*filters)
            .order_by(CaseRun.execution_order.asc(), CaseRun.turn_number.asc())
        ).scalars()
    )
    if metric_failure is not None:
        all_matching = [r for r in all_matching if _matches_metric_failure(r, metric_failure)]

    total = len(all_matching)
    page_rows = all_matching[offset : offset + limit]
    verify_case_runs_ownership(
        db, owner_user_id=auth.user.id, experiment_id=experiment_id, case_runs=page_rows
    )
    return ExperimentResultsPageResponse(
        experiment_id=experiment_id,
        total=total,
        offset=offset,
        limit=limit,
        items=[
            _case_run_to_item(
                r,
                category=(cases_map[r.case_id].primary_category if r.case_id in cases_map else None),
            )
            for r in page_rows
        ],
    )


@router.get(
    "/experiments/{experiment_id}/case-runs/{case_run_id}",
    response_model=CaseRunInspectionResponse,
    summary="Inspect a single CaseRun turn with messages, expected annotations, snapshot, and telemetry",
)
def get_case_run_detail(
    experiment_id: uuid.UUID,
    case_run_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> CaseRunInspectionResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    crun = db.execute(
        select(CaseRun).where(
            CaseRun.id == case_run_id,
            CaseRun.experiment_id == experiment_id,
            CaseRun.user_id == auth.user.id,
        )
    ).scalar_one_or_none()
    if crun is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Case run not found.")

    verify_case_runs_ownership(
        db, owner_user_id=auth.user.id, experiment_id=experiment_id, case_runs=[crun]
    )

    cases_map = _load_cases_index(exp.dataset_version)
    case_obj = cases_map.get(crun.case_id)
    turn_obj = (
        next((t for t in case_obj.turns if t.turn_number == crun.turn_number), None)
        if case_obj is not None
        else None
    )

    user_msg_text: str | None = turn_obj.user_message if turn_obj is not None else None
    asst_msg_text: str | None = None
    is_truncated = False
    truncation_reason: str | None = None
    model_call_items: list[CaseRunModelCallItem] = []

    if crun.run_id is not None:
        run_row = db.execute(
            select(Run).where(Run.id == crun.run_id, Run.user_id == crun.eval_principal_user_id)
        ).scalar_one_or_none()
        if run_row is not None:
            if run_row.user_message_id is not None:
                um = db.get(Message, run_row.user_message_id)
                if um is not None:
                    user_msg_text = um.content
            if run_row.assistant_message_id is not None:
                am = db.get(Message, run_row.assistant_message_id)
                if am is not None:
                    asst_msg_text = am.content
                    is_truncated = bool(am.is_truncated)
            mcs = list(
                db.execute(
                    select(ModelCall)
                    .where(ModelCall.run_id == run_row.id)
                    .order_by(ModelCall.created_at.asc(), ModelCall.attempt_number.asc())
                ).scalars()
            )
            if is_truncated:
                truncation_reason = next(
                    (mc.done_reason for mc in reversed(mcs) if mc.done_reason),
                    "output_limit",
                )
            model_call_items = [
                CaseRunModelCallItem(
                    id=mc.id,
                    purpose=mc.purpose,
                    attempt_number=mc.attempt_number,
                    model_name=mc.model_name,
                    status=mc.status,
                    duration_ms=mc.latency_ms,
                    prompt_tokens=mc.prompt_tokens,
                    completion_tokens=mc.completion_tokens,
                    total_tokens=mc.total_tokens,
                    accounting_complete=bool(mc.accounting_complete),
                    done_reason=mc.done_reason,
                    error_message=mc.error_message,
                )
                for mc in mcs
            ]

    annotations: dict[str, Any] | None = None
    if turn_obj is not None and exp.split != "held_out_candidate":
        annotations = {
            "note": "Evaluator-only annotations; never sent to the model.",
            "primary_category": case_obj.primary_category if case_obj else None,
            "setup_actions": [a.model_dump(mode="json") for a in turn_obj.setup_actions],
            "expected_state_outcome": turn_obj.expected_state_outcome,
            "expected_effective_state": {
                k: v.model_dump(mode="json") for k, v in turn_obj.expected_effective_state.items()
            },
            "allowed_tools": list(turn_obj.allowed_tools),
            "answerability": turn_obj.answerability,
            "expected_answer_facts": list(turn_obj.expected_answer_facts),
            "required_properties": [p.model_dump(mode="json") for p in turn_obj.required_properties],
            "forbidden_properties": [p.model_dump(mode="json") for p in turn_obj.forbidden_properties],
            "expected_calculator_value": turn_obj.expected_calculator_value,
            "expected_document_evidence": [
                e.model_dump(mode="json") for e in turn_obj.expected_document_evidence
            ],
            "metric_eligibility": turn_obj.metric_eligibility.model_dump(mode="json"),
        }

    return CaseRunInspectionResponse(
        case_run=_case_run_to_item(
            crun,
            category=(case_obj.primary_category if case_obj is not None else None),
        ),
        dataset_version=exp.dataset_version,
        split=exp.split,  # type: ignore[arg-type]
        user_message_text=user_msg_text,
        assistant_message_text=asst_msg_text,
        is_truncated=is_truncated,
        truncation_reason=truncation_reason,
        evaluation_annotations=annotations,
        model_calls=model_call_items,
    )


@router.get(
    "/experiments/{experiment_id}/case-runs/{case_run_id}/sources/{source_id}",
    response_model=EvaluationSourceResponse,
    summary="Read an authorized passage from an isolated evaluation principal chunk referenced in a CaseRun",
)
def get_case_run_source(
    experiment_id: uuid.UUID,
    case_run_id: uuid.UUID,
    source_id: str,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> EvaluationSourceResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = db.execute(
        select(Experiment.id).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).first()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    crun = db.execute(
        select(CaseRun).where(
            CaseRun.id == case_run_id,
            CaseRun.experiment_id == experiment_id,
            CaseRun.user_id == auth.user.id,
        )
    ).scalar_one_or_none()
    if crun is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Case run not found.")

    verify_case_runs_ownership(
        db, owner_user_id=auth.user.id, experiment_id=experiment_id, case_runs=[crun]
    )

    obs = (crun.results_json or {}).get("observed_turn_run") or {}
    allowed_sources = set(obs.get("retrieved_source_ids") or []) | set(
        obs.get("cited_source_ids") or []
    )
    if source_id not in allowed_sources:
        raise ApiError(
            status_code=403,
            code="SOURCE_NOT_IN_CASE_RUN",
            message="Requested source_id is not part of this case run's retrieved or cited evidence.",
        )

    if crun.eval_principal_user_id is None:
        raise ApiError(
            status_code=404,
            code="SOURCE_UNAVAILABLE",
            message="Source no longer available.",
        )

    # Match chunk owned exclusively by this case's evaluation principal
    chunks = db.execute(
        select(DocumentChunk, Document)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            DocumentChunk.user_id == crun.eval_principal_user_id,
            Document.user_id == crun.eval_principal_user_id,
        )
    ).all()
    matched = next(
        (
            (chunk, doc)
            for chunk, doc in chunks
            if make_chunk_source_id(document_id=doc.id, chunk_index=chunk.chunk_index) == source_id
        ),
        None,
    )
    if matched is None:
        raise ApiError(
            status_code=404,
            code="SOURCE_UNAVAILABLE",
            message="Source no longer available.",
        )

    chunk, doc = matched
    chunk_meta = dict(chunk.metadata_json or {})
    doc_meta = dict(doc.metadata_json or {})
    page_note = str(
        doc_meta.get(
            "page_numbering_note",
            "Physical 1-based PDF page numbers are shown; printed page labels are listed alongside if different.",
        )
    )
    return EvaluationSourceResponse(
        source_id=source_id,
        document_id=doc.id,
        document_title=doc.filename,
        mime_type=doc.mime_type,
        chunk_id=chunk.id,
        chunk_index=chunk.chunk_index,
        chunk_text=chunk.chunk_text,
        page_number=chunk.page_number,
        printed_page_label=chunk_meta.get("printed_page_label"),
        section_title=chunk.section_title,
        line_start=chunk_meta.get("line_start"),
        line_end=chunk_meta.get("line_end"),
        token_count=chunk.token_count,
        page_numbering_note=page_note,
    )


@router.get(
    "/experiments/{experiment_id}/answer-reviews",
    response_model=AnswerReviewSummaryResponse,
    summary="Fetch owner-scoped generated-answer review coverage, disagreements, revision history, and adjudicated scores",
)
def get_experiment_answer_reviews(
    experiment_id: uuid.UUID,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> AnswerReviewSummaryResponse:
    response.headers["Cache-Control"] = "no-store"
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")
    summary = summarize_experiment_human_reviews(db, exp=exp)
    return AnswerReviewSummaryResponse(experiment_id=exp.id, **summary)


@router.get(
    "/experiments/{experiment_id}/answer-reviews/packet",
    summary="Export system-label-blinded answer-review packet JSON or blank reviewer CSV template",
)
def get_experiment_answer_review_packet(
    experiment_id: uuid.UUID,
    format: Literal["json", "csv"] = Query(default="json"),
    include_owner_mapping: bool = Query(default=False),
    role: Literal["reviewer", "adjudicator"] = Query(default="reviewer"),
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> Response:
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    cases_map = _load_cases_index(exp.dataset_release_version or exp.dataset_version)
    selected_ids = list((exp.manifest_json or {}).get("selected_case_ids") or [])
    selected_cases = [cases_map[cid] for cid in selected_ids if cid in cases_map]
    packet = build_answer_review_packet(
        db,
        exp=exp,
        owner_user_id=auth.user.id,
        selected_cases=selected_cases,
        include_owner_mapping=bool(include_owner_mapping and format == "json"),
    )
    if format == "csv":
        csv_body = render_blank_reviewer_csv(packet, role=role)
        return Response(
            content=csv_body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="answer-review-template-{experiment_id}.csv"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    return Response(
        content=json.dumps(packet, indent=2),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="answer-review-packet-{experiment_id}.json"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/experiments/{experiment_id}/answer-reviews/import",
    response_model=AnswerReviewImportResponse,
    summary="Import validated human reviewer or adjudicator judgments (JSON batch)",
)
def post_import_answer_reviews(
    experiment_id: uuid.UUID,
    payload: AnswerReviewImportRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> AnswerReviewImportResponse:
    response.headers["Cache-Control"] = "no-store"
    check_and_increment_rate_limit(
        db,
        bucket_key=f"eval:answer_review_import:{auth.user.id}",
        max_attempts=60,
        window_seconds=60,
    )
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    raw_items = [item.model_dump(mode="json") for item in payload.judgments]
    res = import_answer_reviews(
        db,
        exp=exp,
        owner_user_id=auth.user.id,
        raw_items=raw_items,
        allow_synthetic_test=payload.allow_synthetic_test,
    )
    return AnswerReviewImportResponse(experiment_id=exp.id, **res)


@router.post(
    "/experiments/{experiment_id}/answer-reviews/import-file",
    response_model=AnswerReviewImportResponse,
    summary="Import validated human reviewer or adjudicator judgments from CSV, JSON, or JSONL upload",
)
async def post_import_answer_reviews_file(
    experiment_id: uuid.UUID,
    response: Response,
    file: UploadFile = File(...),
    allow_synthetic_test: bool = Form(default=False),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> AnswerReviewImportResponse:
    response.headers["Cache-Control"] = "no-store"
    check_and_increment_rate_limit(
        db,
        bucket_key=f"eval:answer_review_import:{auth.user.id}",
        max_attempts=60,
        window_seconds=60,
    )
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    chunks: list[bytes] = []
    total = 0
    while True:
        part = await file.read(65536)
        if not part:
            break
        total += len(part)
        if total > MAX_IMPORT_BYTES:
            raise ApiError(
                status_code=413,
                code="REVIEW_FILE_TOO_LARGE",
                message=f"Answer review file exceeds maximum {MAX_IMPORT_BYTES} bytes.",
            )
        chunks.append(part)

    raw_items = parse_answer_review_upload(b"".join(chunks), filename=file.filename or "reviews.jsonl")
    res = import_answer_reviews(
        db,
        exp=exp,
        owner_user_id=auth.user.id,
        raw_items=raw_items,
        allow_synthetic_test=allow_synthetic_test,
    )
    return AnswerReviewImportResponse(experiment_id=exp.id, **res)


@router.get(
    "/experiments/{experiment_id}/export",
    summary="Export complete reproducible JSON experiment manifest, summary metrics, and case runs",
)
def get_experiment_export(
    experiment_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> Response:
    payload = export_experiment_report(
        db,
        owner_user_id=auth.user.id,
        experiment_id=experiment_id,
    )
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="experiment-{experiment_id}.json"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/experiments/{experiment_id}/export.csv",
    summary="Export formula-safe summary CSV preserving units, denominators, missing-value states, and versions",
)
def get_experiment_export_csv(
    experiment_id: uuid.UUID,
    system_type: SystemName | None = Query(default=None),
    denominator_view: str = Query(default="all_eligible_attempted"),
    auth: AuthContext = Depends(get_current_auth_context),
    db: Session = Depends(get_db),
) -> Response:
    exp = db.execute(
        select(Experiment).where(Experiment.id == experiment_id, Experiment.user_id == auth.user.id)
    ).scalar_one_or_none()
    if exp is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Experiment not found.")

    cruns = list(
        db.execute(
            select(CaseRun).where(CaseRun.experiment_id == exp.id, CaseRun.user_id == auth.user.id)
        ).scalars()
    )
    verify_case_runs_ownership(
        db, owner_user_id=auth.user.id, experiment_id=exp.id, case_runs=cruns
    )

    summary = dict(exp.summary_json or {})
    per_system = dict(summary.get("per_system") or {})
    manifest = dict(exp.manifest_json or {})
    versions = dict(manifest.get("versions") or {})
    scorer_ver = versions.get("scorer_version") or SCORER_VERSION
    export_scope = f"filtered_system={system_type}" if system_type else "whole_experiment"
    den_mode = (
        "conditional_completed_only"
        if denominator_view == "conditional_completed_only"
        else "all_eligible_attempted"
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "experiment_id",
            "experiment_name",
            "mode",
            "split",
            "dataset_version",
            "model_name",
            "prompt_bundle_version",
            "scorer_version",
            "export_scope",
            "denominator_view",
            "system_type",
            "metric_group",
            "metric_name",
            "value",
            "value_status",
            "unit",
            "numerator",
            "denominator",
            "missing_count",
            "exclusion_count",
            "aggregation",
            "notes",
        ]
    )

    def _status_for_metric(m: dict[str, Any] | None) -> str:
        if m is None:
            return "not_run"
        if m.get("applicable") is False:
            return "N/A"
        if m.get("value") is None:
            den = m.get("denominator")
            if den == 0 or den == 0.0:
                return "undefined_zero_denominator"
            return "unknown"
        return "measured"

    target_systems = [system_type] if system_type else list(per_system.keys())
    for sys_name in target_systems:
        sys_entry = per_system.get(sys_name)
        if not isinstance(sys_entry, dict):
            continue
        metrics = dict(sys_entry.get("metrics") or {})
        base_meta = [
            str(exp.id),
            exp.name,
            exp.mode,
            exp.split,
            exp.dataset_version,
            exp.model_name,
            exp.prompt_bundle_version,
            scorer_ver,
            export_scope,
            den_mode,
            sys_name,
        ]

        # State metrics
        for mkey, mval in dict(metrics.get("state_metrics") or {}).items():
            row_vals = base_meta + [
                "structured_state",
                mkey,
                mval.get("value") if mval.get("value") is not None else "",
                _status_for_metric(mval),
                mval.get("unit", "ratio"),
                mval.get("numerator") if mval.get("numerator") is not None else "",
                mval.get("denominator") if mval.get("denominator") is not None else "",
                mval.get("missing_count", 0),
                mval.get("exclusion_count", 0),
                "micro_turn_average",
                mval.get("notes", ""),
            ]
            writer.writerow([_csv_safe_cell(c) for c in row_vals])

        # Dual-denominator metrics
        for grp, mkey in (
            ("tool_action", "tool_selection"),
            ("tool_action", "calculator_exact"),
            ("citation_provenance", "citation_id_validity"),
            ("explicit_constraints", "explicit_constraints"),
        ):
            block = dict(metrics.get(mkey) or {})
            sub = block.get(den_mode) or block.get("all_eligible_attempted") or {}
            row_vals = base_meta + [
                grp,
                block.get("name", mkey),
                sub.get("value") if sub.get("value") is not None else "",
                _status_for_metric(sub),
                sub.get("unit", "ratio"),
                sub.get("numerator") if sub.get("numerator") is not None else "",
                sub.get("denominator") if sub.get("denominator") is not None else "",
                sub.get("missing_count", 0),
                sub.get("exclusion_count", 0),
                "micro_turn_average",
                sub.get("notes", ""),
            ]
            writer.writerow([_csv_safe_cell(c) for c in row_vals])

        # Retrieval single-view metrics
        for rkey in (
            "retrieval_recall_over_labeled",
            "retrieval_precision_among_returned",
            "retrieval_fixed_precision_at_k",
        ):
            rval = dict(metrics.get(rkey) or {})
            row_vals = base_meta + [
                "retrieval",
                rval.get("name", rkey),
                rval.get("value") if rval.get("value") is not None else "",
                _status_for_metric(rval),
                rval.get("unit", "ratio"),
                rval.get("numerator") if rval.get("numerator") is not None else "",
                rval.get("denominator") if rval.get("denominator") is not None else "",
                rval.get("missing_count", 0),
                rval.get("exclusion_count", 0),
                "micro_turn_average",
                rval.get("notes", ""),
            ]
            writer.writerow([_csv_safe_cell(c) for c in row_vals])

        # Human answer-quality review status row
        rubric = metrics.get("rubric_summary")
        hr_sys = ((summary.get("human_review_summary") or {}).get("per_system") or {}).get(sys_name) or {}
        adj_count = hr_sys.get("adjudicated_count", 0)
        elig_count = hr_sys.get("eligible_responses", "")
        pend_count = hr_sys.get("pending_count", "")
        is_synth = bool((summary.get("human_review_summary") or {}).get("contains_synthetic_test_labels"))
        if rubric is None:
            hr_note = "Pending human answer-quality review."
            hr_status = summary.get("rubric_review_status", "pending_human_review")
            vc: dict[str, Any] = {}
        else:
            vc = dict(rubric.get("verdict_counts") or {})
            hr_status = "test_synthetic_partial_or_adjudicated" if is_synth else summary.get("rubric_review_status", "partial_in_review")
            hr_note = (
                f"adjudicated={adj_count}/{elig_count}; pending={pend_count}; "
                f"correct={vc.get('correct', 0)}; partial={vc.get('partially_correct', 0)}; "
                f"incorrect={vc.get('incorrect', 0)}; unscorable={vc.get('unscorable', 0)}; "
                f"strict_correct_rate_scorable={rubric.get('strict_correct_rate_scorable')}; "
                f"contains_synthetic_test_labels={is_synth}"
            )
        writer.writerow(
            [
                _csv_safe_cell(c)
                for c in (
                    base_meta
                    + [
                        "human_reviewed_quality",
                        "human_answer_quality_rubric",
                        "" if rubric is None else rubric.get("strict_correct_rate_scorable", ""),
                        hr_status,
                        "ratio_strict_correct_scorable",
                        "" if rubric is None else vc.get("correct", 0),
                        "" if rubric is None else rubric.get("scorable_judgments", ""),
                        pend_count if rubric is not None else "",
                        "" if rubric is None else vc.get("unscorable", 0),
                        "adjudicated_response_average",
                        hr_note,
                    ]
                )
            ]
        )

        # Efficiency rows
        eff = dict(metrics.get("efficiency") or {})
        for ekey, eunit in (
            ("total_tokens_exact", "tokens"),
            ("known_total_tokens_subtotal", "tokens"),
            ("wall_clock_ms_mean_known", "ms"),
            ("total_model_calls", "calls"),
            ("repair_and_retry_calls", "calls"),
        ):
            eval_val = eff.get(ekey)
            estat = "measured" if eval_val is not None else "unknown"
            writer.writerow(
                [
                    _csv_safe_cell(c)
                    for c in (
                        base_meta
                        + [
                            "efficiency",
                            ekey,
                            eval_val if eval_val is not None else "",
                            estat,
                            eunit,
                            "",
                            eff.get("total_runs", ""),
                            eff.get("incomplete_telemetry_runs", 0),
                            "",
                            "system_run_aggregate",
                            f"warm_runs={eff.get('warm_runs', 0)}; cold_runs={eff.get('cold_runs', 0)}",
                        ]
                    )
                ]
            )

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="experiment-{experiment_id}-summary.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )
