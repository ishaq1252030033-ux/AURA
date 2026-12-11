"""Reproducible experiment release gates, frozen manifests, scheduling, and drift checks (Module 12)."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import (
    AURA_GRAPH_VERSION,
    AURA_PLAN_PROMPT_VERSION,
    AURA_PLAN_SCHEMA_VERSION,
    AURA_RESPOND_PROMPT_VERSION,
)
from app.baselines.context import get_baseline_policy
from app.core.config import Settings
from app.core.errors import ApiError
from app.evaluation.dataset_contract import (
    EVAL_CASE_SCHEMA_VERSION,
    EVAL_MANIFEST_SCHEMA_VERSION,
    DatasetSplit,
    DocumentFixture,
    EvaluationCase,
)
from app.evaluation.ablations import build_ablation_config_for_systems
from app.evaluation.metrics import SystemName
from app.evaluation.review import RELEASE_SCHEMA_VERSION
from app.evaluation.validation import (
    DEFAULT_DATASET_DIR,
    DEFAULT_DATASETS_ROOT,
    DEFAULT_FIXTURES_DIR,
    load_benchmark_cases,
    load_fixtures_from_dir,
    sha256_file,
    validate_dataset_and_evidence,
)
from app.extraction.contracts import EXTRACTION_PROMPT_VERSION, EXTRACTION_SCHEMA_VERSION
from app.retrieval.config import RetrievalConfig

ExperimentMode = Literal["development_smoke", "validation", "research"]

CANDIDATE_DATASET_VERSION = "aura-benchmark-v1.0.0-candidate"
EXPERIMENT_MANIFEST_SCHEMA_VERSION = "exp-manifest-v1.0.0"
RUNNER_VERSION = "exp-runner-v1.0.0"
SCORER_VERSION = "eval-metrics-v1.0.0"
CALCULATOR_VERSION = "calculator-ast-v1.0.0"
DOCUMENT_RAG_VERSION = "document-rag-v1.0.0"
RAG_SYNTHESIS_VERSION = "rag-diagnostic-v1.0.0"
SMOKE_MAX_CASES = 10


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def sha256_canonical(data: Any) -> str:
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def inspect_code_revision() -> dict[str, Any]:
    """Inspect current Git revision/dirty state honestly without inventing a clean commit."""
    repo_root = (
        Path(__file__).resolve().parents[4]
        if len(Path(__file__).resolve().parents) > 4
        else Path(__file__).resolve().parents[2]
    )
    git_dir = repo_root / ".git"
    if not git_dir.exists():
        return {
            "git_available": False,
            "commit": None,
            "dirty": None,
            "note": "No .git repository directory present in workspace root.",
        }
    try:
        head_proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if head_proc.returncode != 0:
            return {
                "git_available": True,
                "commit": None,
                "dirty": None,
                "note": f"Git HEAD unavailable: {head_proc.stderr.strip()[:160] or 'no commits'}",
            }
        commit = head_proc.stdout.strip()
        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        dirty = bool(status_proc.stdout.strip()) if status_proc.returncode == 0 else None
        return {
            "git_available": True,
            "commit": commit,
            "dirty": dirty,
            "note": "dirty working tree" if dirty else "clean working tree",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "git_available": False,
            "commit": None,
            "dirty": None,
            "note": f"Git inspection failed cleanly: {type(exc).__name__}",
        }


def sanitize_environment_metadata(settings: Settings) -> dict[str, Any]:
    """Capture non-sensitive reproducibility environment metadata (never DB URLs/secrets)."""
    parsed_ollama = urlparse(settings.ollama_base_url)
    host_only = parsed_ollama.hostname or "localhost"
    port = parsed_ollama.port
    ollama_endpoint = f"{parsed_ollama.scheme or 'http'}://{host_only}:{port}" if port else f"{parsed_ollama.scheme or 'http'}://{host_only}"
    return {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "aura_env": settings.aura_env,
        "embedding_device": settings.embedding_device,
        "ollama_endpoint": ollama_endpoint,
    }


@dataclass
class ResolvedDatasetSelection:
    """Validated, release-gate-checked cases and fixtures ready for manifest freezing."""

    mode: ExperimentMode
    split: DatasetSplit
    dataset_version: str
    dataset_release_version: str | None
    dataset_status: str
    dataset_dir: Path
    fixtures_dir: Path
    cases: list[EvaluationCase]
    selected_cases: list[EvaluationCase]
    fixtures: dict[str, DocumentFixture]
    dataset_hashes: dict[str, str]
    fixture_hashes: dict[str, str]
    review_hash: str | None
    release_hash: str | None
    dataset_hash: str


class ScheduledExecutionUnit(BaseModel):
    """Single deterministic `(execution_order, system_type, case_id, repetition)` schedule item."""

    model_config = ConfigDict(extra="forbid")

    execution_order: int = Field(..., ge=1)
    system_type: SystemName
    case_id: str
    repetition: int = Field(..., ge=1)
    turn_count: int = Field(..., ge=1)
    case_seed: int


def list_registered_datasets(
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Return catalog of server-registered candidate and sealed benchmark datasets."""
    rel_dir = releases_dir or (DEFAULT_DATASETS_ROOT / "releases")
    entries: list[dict[str, Any]] = []

    manifest_path = dataset_dir / "manifest.json"
    if manifest_path.is_file():
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries.append(
            {
                "dataset_version": str(raw_manifest.get("dataset_version") or CANDIDATE_DATASET_VERSION),
                "release_version": None,
                "status": "candidate_unreviewed",
                "human_reviewed": bool(raw_manifest.get("human_reviewed", False)),
                "review_status": str(raw_manifest.get("review_status") or "pending_review"),
                "allowed_modes": ["development_smoke"],
                "counts_by_split": raw_manifest.get("counts_by_split") or {},
                "turns_by_split": raw_manifest.get("turns_by_split") or {},
                "counts_by_category": raw_manifest.get("counts_by_category") or {},
                "created_at": raw_manifest.get("created_at"),
                "notes": (
                    "Synthetic candidate benchmark; only dev split is executable in "
                    "development_smoke mode until human review and sealing complete."
                ),
            }
        )

    if rel_dir.is_dir():
        for manifest_file in sorted(rel_dir.glob("*/release_manifest.json")):
            try:
                rel_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                entries.append(
                    {
                        "dataset_version": str(rel_data.get("release_version") or manifest_file.parent.name),
                        "release_version": str(rel_data.get("release_version") or manifest_file.parent.name),
                        "status": "sealed_release",
                        "human_reviewed": bool(rel_data.get("human_reviewed", False)),
                        "review_status": "approved" if rel_data.get("human_reviewed") else "pending_review",
                        "allowed_modes": ["development_smoke", "validation", "research"],
                        "counts_by_split": rel_data.get("counts_by_split") or {},
                        "turns_by_split": {},
                        "counts_by_category": rel_data.get("counts_by_category") or {},
                        "created_at": rel_data.get("sealed_at_utc"),
                        "notes": f"Sealed release manifest ({manifest_file.parent.name}).",
                    }
                )
            except Exception:
                continue

    return entries


def resolve_and_gate_experiment_dataset(
    *,
    mode: ExperimentMode,
    split: DatasetSplit,
    dataset_version: str = CANDIDATE_DATASET_VERSION,
    dataset_release_version: str | None = None,
    case_ids: list[str] | None = None,
    max_cases: int | None = None,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> ResolvedDatasetSelection:
    """Enforce execution-mode & release gates strictly in backend service layer."""
    rel_root = releases_dir or (DEFAULT_DATASETS_ROOT / "releases")

    if split == "held_out_candidate" and mode != "research":
        raise ApiError(
            status_code=422,
            code="RELEASE_GATE_REJECTED",
            message="Held-out split cannot be executed in development_smoke or validation modes.",
        )

    if mode == "development_smoke":
        if split != "dev":
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message="development_smoke mode only permits split='dev'.",
            )
    elif mode == "validation":
        if split != "validation":
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message="validation mode only permits split='validation'.",
            )
        if not dataset_release_version:
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message=(
                    "validation mode requires a reviewed/sealed dataset_release_version; "
                    "unreviewed candidate data cannot be executed in validation mode."
                ),
            )
    elif mode == "research":
        if not dataset_release_version:
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message=(
                    "research mode requires a valid sealed dataset_release_version; "
                    "candidate datasets are rejected."
                ),
            )

    review_hash: str | None = None
    release_hash: str | None = None
    dataset_status = "candidate_unreviewed"

    if dataset_release_version is not None:
        release_manifest_path = (rel_root / dataset_release_version / "release_manifest.json").resolve()
        try:
            release_manifest_path.relative_to(rel_root.resolve())
        except ValueError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_RELEASE_VERSION",
                message="Invalid dataset_release_version path.",
            ) from exc

        if not release_manifest_path.is_file():
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message=f"Sealed release '{dataset_release_version}' was not found.",
            )
        rel_payload = json.loads(release_manifest_path.read_text(encoding="utf-8"))
        if rel_payload.get("release_schema_version") != RELEASE_SCHEMA_VERSION:
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message="Release manifest schema version is invalid.",
            )
        if not rel_payload.get("human_reviewed"):
            raise ApiError(
                status_code=422,
                code="RELEASE_GATE_REJECTED",
                message="Release is not human-reviewed.",
            )
        release_hash = sha256_file(release_manifest_path)

        _, _, case_hashes_now = load_benchmark_cases(dataset_dir)
        _, _, fx_hashes_now = load_fixtures_from_dir(fixtures_dir)
        live_hashes = {**case_hashes_now, **fx_hashes_now}
        recorded_hashes = rel_payload.get("file_hashes") or {}
        for rel_name, expected_hash in recorded_hashes.items():
            if rel_name == "reviews_file":
                review_hash = str(expected_hash)
                continue
            current_hash = live_hashes.get(rel_name)
            if current_hash != expected_hash:
                raise ApiError(
                    status_code=422,
                    code="RELEASE_HASH_MISMATCH",
                    message=(
                        f"Sealed release artifact '{rel_name}' hash mismatch "
                        "(artifact modified after release sealing)."
                    ),
                )

        cases, fixtures, val_report = validate_dataset_and_evidence(
            dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
        )
        if not val_report.ok:
            raise ApiError(
                status_code=422,
                code="DATASET_VALIDATION_FAILED",
                message="Dataset or fixture validation failed.",
                details={"errors": val_report.errors[:10]},
            )
        dataset_status = "sealed_release"
    else:
        if dataset_version != CANDIDATE_DATASET_VERSION:
            raise ApiError(
                status_code=422,
                code="DATASET_NOT_FOUND",
                message=f"Unknown dataset_version '{dataset_version}'.",
            )
        cases, case_errs, case_hashes = load_benchmark_cases(dataset_dir)
        fixtures, fx_errs, fx_hashes = load_fixtures_from_dir(fixtures_dir)
        if case_errs or fx_errs:
            raise ApiError(
                status_code=422,
                code="DATASET_VALIDATION_FAILED",
                message="Dataset or fixtures failed schema validation.",
                details={"errors": (case_errs + fx_errs)[:10]},
            )
        val_report_hashes = {**case_hashes, **fx_hashes}
        # Preserve exact full split file hashes while isolating selected split cases
        _, _, evidence_report = validate_dataset_and_evidence(
            dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
        )
        if not evidence_report.ok:
            raise ApiError(
                status_code=422,
                code="DATASET_VALIDATION_FAILED",
                message="Dataset evidence validation failed.",
                details={"errors": evidence_report.errors[:10]},
            )
        dataset_hashes = case_hashes
        fixture_hashes = fx_hashes
        dataset_status = "development_evidence_unreviewed"

    if dataset_release_version is not None:
        _, _, case_hashes = load_benchmark_cases(dataset_dir)
        _, _, fx_hashes = load_fixtures_from_dir(fixtures_dir)
        dataset_hashes = case_hashes
        fixture_hashes = fx_hashes
        val_report_hashes = {**case_hashes, **fx_hashes}

    split_cases = [c for c in cases if c.split == split]
    if not split_cases:
        raise ApiError(
            status_code=422,
            code="EMPTY_CASE_SELECTION",
            message=f"No cases found in split '{split}'.",
        )

    by_id = {c.case_id: c for c in split_cases}
    if case_ids:
        unknown = [cid for cid in case_ids if cid not in by_id]
        if unknown:
            raise ApiError(
                status_code=422,
                code="INVALID_CASE_IDS",
                message=f"Selected case IDs not found in split '{split}': {unknown}",
                details={"unknown_case_ids": unknown},
            )
        selected_cases = [by_id[cid] for cid in dict.fromkeys(case_ids)]
    else:
        limit = max_cases if max_cases is not None else (3 if mode == "development_smoke" else len(split_cases))
        selected_cases = split_cases[:limit]

    if max_cases is not None and len(selected_cases) > max_cases:
        selected_cases = selected_cases[:max_cases]

    if mode == "development_smoke" and len(selected_cases) > SMOKE_MAX_CASES:
        raise ApiError(
            status_code=422,
            code="SMOKE_BUDGET_EXCEEDED",
            message=f"development_smoke allows at most {SMOKE_MAX_CASES} cases per experiment.",
        )

    if not selected_cases:
        raise ApiError(
            status_code=422,
            code="EMPTY_CASE_SELECTION",
            message="No evaluation cases selected.",
        )

    dataset_hash = sha256_canonical(
        {
            "dataset_version": dataset_version,
            "release_version": dataset_release_version,
            "file_hashes": val_report_hashes,
        }
    )
    return ResolvedDatasetSelection(
        mode=mode,
        split=split,
        dataset_version=dataset_version,
        dataset_release_version=dataset_release_version,
        dataset_status=dataset_status,
        dataset_dir=dataset_dir,
        fixtures_dir=fixtures_dir,
        cases=cases,
        selected_cases=selected_cases,
        fixtures=fixtures,
        dataset_hashes=dataset_hashes,
        fixture_hashes=fixture_hashes,
        review_hash=review_hash,
        release_hash=release_hash,
        dataset_hash=dataset_hash,
    )


def build_execution_schedule(
    *,
    cases: list[EvaluationCase],
    systems: list[SystemName],
    repetitions: int,
    execution_seed: int,
) -> list[ScheduledExecutionUnit]:
    """Build reproducible, seeded, counterbalanced execution units `(case, system, repetition)`."""
    units: list[ScheduledExecutionUnit] = []
    rng = random.Random(execution_seed)
    order_idx = 0
    for rep in range(1, repetitions + 1):
        case_order = list(cases)
        rng.shuffle(case_order)
        for case_idx, case in enumerate(case_order):
            # Rotate system ordering cleanly across cases & repetitions for parity
            offset = (case_idx + (rep - 1)) % len(systems)
            rotated_systems = systems[offset:] + systems[:offset]
            for sys_idx, sys_name in enumerate(rotated_systems):
                order_idx += 1
                unit_seed = (execution_seed * 100003 + rep * 1009 + case_idx * 37 + sys_idx) & 0x7FFFFFFF
                units.append(
                    ScheduledExecutionUnit(
                        execution_order=order_idx,
                        system_type=sys_name,
                        case_id=case.case_id,
                        repetition=rep,
                        turn_count=len(case.turns),
                        case_seed=unit_seed,
                    )
                )
    return units


def resolve_generation_profile(
    *,
    settings: Settings,
    model_name: str,
    model_digest: str | None,
    temperature: float | None = None,
    num_ctx: int | None = None,
    num_predict: int | None = None,
    seed: int | None = None,
    max_concurrent_executions: int = 1,
) -> dict[str, Any]:
    """Build frozen shared generation parameters identical across all systems in an experiment."""
    overrides: list[str] = []
    if temperature is not None:
        overrides.append("temperature")
    if num_ctx is not None:
        overrides.append("num_ctx")
    if num_predict is not None:
        overrides.append("num_predict")
    if seed is not None:
        overrides.append("seed")
    return {
        "model_name": model_name,
        "model_digest": model_digest,
        "custom_overrides": overrides,
        "temperature": settings.ollama_temperature if temperature is None else temperature,
        "num_ctx": settings.ollama_num_ctx if num_ctx is None else num_ctx,
        "num_predict": settings.ollama_max_tokens if num_predict is None else num_predict,
        "seed": settings.ollama_seed if seed is None else seed,
        "keep_alive": settings.ollama_keep_alive,
        "connect_timeout_seconds": settings.ollama_connect_timeout_seconds,
        "read_timeout_seconds": settings.ollama_read_timeout_seconds,
        "total_timeout_seconds": settings.ollama_timeout_seconds,
        "max_retries": settings.ollama_max_retries,
        "structured_repair_attempts": settings.ollama_structured_repair_attempts,
        "aura_plan_max_tokens": settings.aura_plan_max_tokens,
        "rag_answer_max_tokens": settings.rag_answer_max_tokens,
        "max_concurrent_executions": max_concurrent_executions,
    }


def resolve_versions_bundle(settings: Settings) -> dict[str, Any]:
    """Capture every prompt, schema, graph, context-policy, tool, and scorer version."""
    return {
        "manifest_schema_version": EXPERIMENT_MANIFEST_SCHEMA_VERSION,
        "runner_version": RUNNER_VERSION,
        "scorer_version": SCORER_VERSION,
        "case_schema_version": EVAL_CASE_SCHEMA_VERSION,
        "dataset_manifest_schema_version": EVAL_MANIFEST_SCHEMA_VERSION,
        "aura_graph_version": AURA_GRAPH_VERSION,
        "aura_prompt_bundle_version": settings.aura_prompt_bundle_version,
        "baseline_prompt_bundle_version": settings.baseline_prompt_bundle_version,
        "extraction_prompt_version": EXTRACTION_PROMPT_VERSION,
        "extraction_schema_version": EXTRACTION_SCHEMA_VERSION,
        "plan_prompt_version": AURA_PLAN_PROMPT_VERSION,
        "plan_schema_version": AURA_PLAN_SCHEMA_VERSION,
        "respond_prompt_version": AURA_RESPOND_PROMPT_VERSION,
        "rag_synthesis_version": RAG_SYNTHESIS_VERSION,
        "s1_context_version": get_baseline_policy("s1").context_method_version,
        "s2_context_version": get_baseline_policy("s2").context_method_version,
        "s3_context_version": get_baseline_policy("s3").context_method_version,
        "s4_context_version": get_baseline_policy("s4").context_method_version,
        "s4_profile_schema_version": settings.s4_profile_schema_version,
        "calculator_version": CALCULATOR_VERSION,
        "document_rag_version": DOCUMENT_RAG_VERSION,
    }


def build_experiment_manifest(
    *,
    experiment_id: str,
    owner_user_id: str,
    selection: ResolvedDatasetSelection,
    systems: list[SystemName],
    repetitions: int,
    execution_seed: int,
    warmup_enabled: bool,
    generation_profile: dict[str, Any],
    settings: Settings,
    schedule: list[ScheduledExecutionUnit],
) -> tuple[dict[str, Any], str]:
    """Create immutable experiment manifest dictionary and its deterministic config_hash."""
    retrieval_cfg = RetrievalConfig.from_settings(settings)
    s3_retrieval_cfg = RetrievalConfig.from_settings(
        settings,
        namespace_policy=settings.s3_retrieval_namespace_policy,  # type: ignore[arg-type]
    )
    versions = resolve_versions_bundle(settings)
    ablation_config = build_ablation_config_for_systems([str(s) for s in systems])
    manifest: dict[str, Any] = {
        "manifest_schema_version": EXPERIMENT_MANIFEST_SCHEMA_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "experiment_id": experiment_id,
        "owner_user_id": owner_user_id,
        "mode": selection.mode,
        "split": selection.split,
        "dataset_status": selection.dataset_status,
        "dataset_version": selection.dataset_version,
        "dataset_release_version": selection.dataset_release_version,
        "dataset_hash": selection.dataset_hash,
        "dataset_file_hashes": selection.dataset_hashes,
        "fixture_file_hashes": selection.fixture_hashes,
        "review_hash": selection.review_hash,
        "release_hash": selection.release_hash,
        "selected_case_ids": [c.case_id for c in selection.selected_cases],
        "systems": list(systems),
        "ablation_config": ablation_config,
        "repetitions": repetitions,
        "execution_seed": execution_seed,
        "per_repetition_seeds": {
            str(r): (execution_seed + (r - 1) * 1009) for r in range(1, repetitions + 1)
        },
        "model_name": generation_profile["model_name"],
        "model_digest": generation_profile["model_digest"],
        "generation_config": generation_profile,
        "versions": versions,
        "embedding_config": {
            "model_name": settings.embedding_model_name,
            "model_revision": settings.embedding_model_revision,
            "dimension": settings.embedding_dimension,
            "device": settings.embedding_device,
            "batch_size": settings.embedding_batch_size,
            "chunking_version": settings.embedding_chunking_version,
            "chunk_max_tokens": settings.embedding_chunk_max_tokens,
            "chunk_overlap_tokens": settings.embedding_chunk_overlap_tokens,
        },
        "retrieval_config": {
            "document_and_aura_memory": retrieval_cfg.model_dump(mode="json"),
            "s2_history_max_messages": settings.s2_history_max_messages,
            "s3_memory": s3_retrieval_cfg.model_dump(mode="json"),
        },
        "initial_profile_protocol": {
            "aura": "Seed initial structured preferences into isolated principal state_items prior to Turn 1.",
            "s4": "Seed initial fixed profile on isolated principal and freeze snapshot on Conversation creation.",
            "s1_to_s3": "No structured state or fixed profile injected; shared_setup_messages only if declared.",
        },
        "tool_config": {
            "calculator_version": CALCULATOR_VERSION,
            "document_rag_version": DOCUMENT_RAG_VERSION,
            "shared_tool_allowlist": ["calculator", "document_rag"],
        },
        "concurrency_and_warmup_policy": {
            "max_concurrent_inference_executions": generation_profile["max_concurrent_executions"],
            "warmup_enabled": warmup_enabled,
            "warmup_excluded_from_primary_totals": True,
        },
        "execution_order": [u.model_dump(mode="json") for u in schedule],
        "code_revision": inspect_code_revision(),
        "environment": sanitize_environment_metadata(settings),
    }

    hash_basis = {
        "mode": manifest["mode"],
        "split": manifest["split"],
        "dataset_hash": manifest["dataset_hash"],
        "selected_case_ids": manifest["selected_case_ids"],
        "systems": manifest["systems"],
        "ablation_config": manifest["ablation_config"],
        "repetitions": manifest["repetitions"],
        "execution_seed": manifest["execution_seed"],
        "generation_config": manifest["generation_config"],
        "versions": manifest["versions"],
        "embedding_config": manifest["embedding_config"],
        "retrieval_config": manifest["retrieval_config"],
    }
    return manifest, sha256_canonical(hash_basis)


def verify_manifest_for_resume(
    *,
    manifest: dict[str, Any],
    settings: Settings,
    current_model_digest: str | None = None,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    releases_dir: Path | None = None,
) -> None:
    """Reject starting or resuming if prompt/version, model tag/digest, retrieval/gen defaults, or dataset drifted."""
    drifts: list[str] = []

    expected_versions = manifest.get("versions") or {}
    current_versions = resolve_versions_bundle(settings)
    for k, expected_v in expected_versions.items():
        if current_versions.get(k) != expected_v:
            drifts.append(f"version.{k}: recorded={expected_v!r} vs current={current_versions.get(k)!r}")

    if "ablation_config" in manifest:
        expected_ablation = build_ablation_config_for_systems(
            [str(s) for s in (manifest.get("systems") or [])]
        )
        if manifest.get("ablation_config") != expected_ablation:
            drifts.append("ablation_config: recorded ablation variant specification drifted from code definition")

    recorded_model = manifest.get("model_name")
    recorded_digest = manifest.get("model_digest")
    if current_model_digest and recorded_digest and current_model_digest != recorded_digest:
        drifts.append(
            f"model_digest({recorded_model}): recorded={recorded_digest!r} vs current={current_model_digest!r}"
        )

    recorded_gen = manifest.get("generation_config") or {}
    custom_overrides = set(recorded_gen.get("custom_overrides") or [])
    if "temperature" not in custom_overrides and recorded_gen.get("temperature") is not None:
        if float(recorded_gen["temperature"]) != float(settings.ollama_temperature):
            drifts.append(
                f"generation.temperature: recorded={recorded_gen['temperature']!r} vs current={settings.ollama_temperature!r}"
            )
    if "num_ctx" not in custom_overrides and recorded_gen.get("num_ctx") is not None:
        if int(recorded_gen["num_ctx"]) != int(settings.ollama_num_ctx):
            drifts.append(
                f"generation.num_ctx: recorded={recorded_gen['num_ctx']!r} vs current={settings.ollama_num_ctx!r}"
            )
    if "num_predict" not in custom_overrides and recorded_gen.get("num_predict") is not None:
        if int(recorded_gen["num_predict"]) != int(settings.ollama_max_tokens):
            drifts.append(
                f"generation.num_predict: recorded={recorded_gen['num_predict']!r} vs current={settings.ollama_max_tokens!r}"
            )
    if "seed" not in custom_overrides and "seed" in recorded_gen:
        if recorded_gen["seed"] != settings.ollama_seed:
            drifts.append(
                f"generation.seed: recorded={recorded_gen['seed']!r} vs current={settings.ollama_seed!r}"
            )
    for gen_k, set_val in (
        ("aura_plan_max_tokens", settings.aura_plan_max_tokens),
        ("rag_answer_max_tokens", settings.rag_answer_max_tokens),
        ("structured_repair_attempts", settings.ollama_structured_repair_attempts),
    ):
        if gen_k in recorded_gen and recorded_gen[gen_k] != set_val:
            drifts.append(f"generation.{gen_k}: recorded={recorded_gen[gen_k]!r} vs current={set_val!r}")

    recorded_emb = manifest.get("embedding_config") or {}
    for emb_k, emb_val in (
        ("model_name", settings.embedding_model_name),
        ("model_revision", settings.embedding_model_revision),
        ("dimension", settings.embedding_dimension),
        ("device", settings.embedding_device),
        ("chunking_version", settings.embedding_chunking_version),
        ("chunk_max_tokens", settings.embedding_chunk_max_tokens),
        ("chunk_overlap_tokens", settings.embedding_chunk_overlap_tokens),
    ):
        if emb_k in recorded_emb and recorded_emb.get(emb_k) != emb_val:
            drifts.append(f"embedding.{emb_k}: recorded={recorded_emb.get(emb_k)!r} vs current={emb_val!r}")

    recorded_ret = manifest.get("retrieval_config") or {}
    if "s2_history_max_messages" in recorded_ret and recorded_ret["s2_history_max_messages"] != settings.s2_history_max_messages:
        drifts.append(
            f"retrieval.s2_history_max_messages: recorded={recorded_ret['s2_history_max_messages']!r} vs current={settings.s2_history_max_messages!r}"
        )
    doc_ret = recorded_ret.get("document_and_aura_memory") or {}
    for ret_k, ret_val in (
        ("top_k", settings.retrieval_default_top_k),
        ("min_similarity", settings.retrieval_min_similarity),
        ("max_tokens", settings.retrieval_max_tokens),
        ("namespace_policy", settings.retrieval_namespace_policy),
    ):
        if ret_k in doc_ret and doc_ret.get(ret_k) != ret_val:
            drifts.append(f"retrieval.{ret_k}: recorded={doc_ret.get(ret_k)!r} vs current={ret_val!r}")
    s3_ret = recorded_ret.get("s3_memory") or {}
    if "namespace_policy" in s3_ret and s3_ret.get("namespace_policy") != settings.s3_retrieval_namespace_policy:
        drifts.append(
            f"retrieval.s3_namespace_policy: recorded={s3_ret.get('namespace_policy')!r} vs current={settings.s3_retrieval_namespace_policy!r}"
        )

    # Re-verify file hashes on disk for reproducibility
    _, _, current_case_hashes = load_benchmark_cases(dataset_dir)
    _, _, current_fx_hashes = load_fixtures_from_dir(fixtures_dir)
    for fname, exp_hash in (manifest.get("dataset_file_hashes") or {}).items():
        if current_case_hashes.get(fname) != exp_hash:
            drifts.append(f"dataset_file.{fname}: hash drifted from frozen manifest")
    for fname, exp_hash in (manifest.get("fixture_file_hashes") or {}).items():
        if current_fx_hashes.get(fname) != exp_hash:
            drifts.append(f"fixture_file.{fname}: hash drifted from frozen manifest")

    rel_ver = manifest.get("dataset_release_version")
    if rel_ver and manifest.get("release_hash"):
        rel_root = releases_dir or (DEFAULT_DATASETS_ROOT / "releases")
        rel_file = rel_root / str(rel_ver) / "release_manifest.json"
        if not rel_file.is_file() or sha256_file(rel_file) != manifest["release_hash"]:
            drifts.append(f"release_manifest({rel_ver}): missing or modified")

    if drifts:
        raise ApiError(
            status_code=409,
            code="EXPERIMENT_DRIFT_DETECTED",
            message="Cannot start or resume experiment because frozen configuration, model digest, or dataset changed.",
            details={"drifts": drifts},
        )
