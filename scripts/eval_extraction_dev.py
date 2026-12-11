"""Evaluate Module 6 real-model preference extraction across separated stages and models.

Usage (from d:\\AURA\\apps\\api):
    python -m uv run python ../../scripts/eval_extraction_dev.py --model qwen2.5:1.5b --out ../../datasets/dev_extraction_v1_results_v2_1_5b.json --baseline ../../datasets/dev_extraction_v1_results.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "apps" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import InferenceLease, User
from app.db.session import create_db_engine
from app.extraction.contracts import (
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractionInput,
    MinimalCorrectionContext,
    ModelExtractionOutput,
)
from app.extraction.service import extract_preferences
from app.extraction.validator import normalize_extracted_value
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import FrozenGenerationConfig, OllamaAdapter


def _load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        trimmed = line.strip()
        if trimmed:
            cases.append(json.loads(trimmed))
    return cases


def _tuple_matches(pred_props: list[dict[str, Any]], exp_props: list[dict[str, Any]]) -> tuple[bool, int, int]:
    """Compare predicted vs expected (key, value, scope) sets (handling '*' wildcard for free-text goal)."""
    def _match_one(p: dict[str, Any], e: dict[str, Any]) -> bool:
        if p.get("field_key") != e["field_key"] or p.get("scope") != e["scope"]:
            return False
        if e["value"] == "*":
            return bool(str(p.get("value", "")).strip())
        return p.get("value") == e["value"]

    matched_expected = set()
    matched_pred = 0
    for p in pred_props:
        for idx, e in enumerate(exp_props):
            if idx not in matched_expected and _match_one(p, e):
                matched_expected.add(idx)
                matched_pred += 1
                break

    exact = matched_pred == len(pred_props) and len(matched_expected) == len(exp_props)
    return exact, matched_pred, len(matched_expected)


def _extract_raw_model_stage(initial_raw: str | None) -> tuple[str, list[dict[str, Any]], bool]:
    """Parse initial attempt-1 JSON output cleanly without validators, repair, or fallback."""
    if not initial_raw:
        return "no_op", [], True
    try:
        parsed = ModelExtractionOutput.model_validate(json.loads(initial_raw))
    except Exception:
        return "no_op", [], True

    if parsed.needs_clarification and not parsed.proposals:
        return "clarification_needed", [], False

    raw_props: list[dict[str, Any]] = []
    for p in parsed.proposals:
        norm_val = p.value
        try:
            norm_val = normalize_extracted_value(p.field_key, p.value)
        except Exception:
            pass
        raw_props.append(
            {
                "field_key": p.field_key,
                "value": norm_val,
                "scope": p.scope,
                "classification": p.classification,
                "source_span": p.source_span,
            }
        )
    out = "proposed" if raw_props else "no_op"
    return out, raw_props, False


def _compute_stage_metrics(records: list[dict[str, Any]], *, stage: str) -> dict[str, Any]:
    """Compute exact metrics separately for `raw_model`, `validated_repaired`, or `final_pipeline`."""
    total = len(records)
    exact_case_matches = 0
    tp = 0
    fp = 0
    fn = 0
    noop_cases = 0
    noop_false_positives = 0
    scope_correct = 0
    scope_total = 0
    valid_json_cases = 0
    repaired_cases = 0
    fallback_cases = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    latencies: list[int] = []

    for rec in records:
        exp_outcome = rec["expected_outcome"]
        exp_props = rec["expected_proposals"]
        stage_data = rec["stages"][stage]
        pred_outcome = stage_data["outcome"]
        pred_props = stage_data["proposals"]

        if not rec["raw_failed_json"]:
            valid_json_cases += 1
        if rec["repair_attempted"]:
            repaired_cases += 1
        if rec["deterministic_fallback_used"]:
            fallback_cases += 1

        prompt_tokens += rec["prompt_tokens"]
        completion_tokens += rec["completion_tokens"]
        total_tokens += rec["total_tokens"]
        latencies.append(rec["latency_ms"])

        exact_props, matched_p, matched_e = _tuple_matches(pred_props, exp_props)
        if pred_outcome == exp_outcome and exact_props:
            exact_case_matches += 1

        tp += matched_p
        fp += len(pred_props) - matched_p
        fn += len(exp_props) - matched_e

        if exp_outcome in ("no_op", "clarification_needed") and not exp_props:
            noop_cases += 1
            if len(pred_props) > 0:
                noop_false_positives += 1

        pred_by_key = {p["field_key"]: p for p in pred_props}
        for e in exp_props:
            p = pred_by_key.get(e["field_key"])
            if p is not None:
                scope_total += 1
                if p.get("scope") == e["scope"]:
                    scope_correct += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    sorted_lat = sorted(latencies)
    p95_idx = min(len(sorted_lat) - 1, max(0, int(0.95 * len(sorted_lat)))) if sorted_lat else 0

    return {
        "stage": stage,
        "cases_total": total,
        "exact_match_count": exact_case_matches,
        "exact_match_rate": round(exact_case_matches / total, 4) if total else 0.0,
        "update_tp": tp,
        "update_fp": fp,
        "update_fn": fn,
        "update_precision": round(precision, 4),
        "update_recall": round(recall, 4),
        "noop_cases": noop_cases,
        "noop_false_positives": noop_false_positives,
        "noop_false_positive_rate": round(noop_false_positives / noop_cases, 4) if noop_cases else 0.0,
        "scope_correct": scope_correct,
        "scope_evaluated": scope_total,
        "scope_accuracy": round(scope_correct / scope_total, 4) if scope_total else 0.0,
        "json_valid_cases": valid_json_cases,
        "json_validity_rate": round(valid_json_cases / total, 4) if total else 0.0,
        "repaired_cases": repaired_cases,
        "repair_rate": round(repaired_cases / total, 4) if total else 0.0,
        "fallback_cases": fallback_cases,
        "fallback_rate": round(fallback_cases / total, 4) if total else 0.0,
        "prompt_tokens_total": prompt_tokens,
        "completion_tokens_total": completion_tokens,
        "total_tokens": total_tokens,
        "mean_latency_ms": round(statistics.mean(latencies), 1) if latencies else 0.0,
        "median_latency_ms": round(statistics.median(latencies), 1) if latencies else 0.0,
        "p95_latency_ms": sorted_lat[p95_idx] if sorted_lat else 0,
    }


def _resolve_cli_path(raw: str) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    if raw.startswith("."):
        return (Path.cwd() / p).resolve()
    return (_REPO_ROOT / p).resolve()


async def _run_eval(args: argparse.Namespace) -> int:
    settings = Settings()
    test_db_url = settings.sqlalchemy_database_url.rsplit("/", 1)[0] + "/aura_test_db"
    dataset_path = _resolve_cli_path(args.dataset)
    out_path = _resolve_cli_path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cases = _load_cases(dataset_path)
    target_model = args.model or settings.ollama_dev_model

    engine = create_db_engine(settings, url_override=test_db_url)
    coordinator = PostgresInferenceCoordinator(engine_provider=lambda: engine)
    adapter = OllamaAdapter(settings=settings, coordinator=coordinator)

    frozen_cfg = FrozenGenerationConfig.from_settings(
        settings,
        model_override=target_model,
        max_tokens_override=512,
        temperature_override=0.0,
        seed_override=42,
        use_seed_override=True,
    )

    records: list[dict[str, Any]] = []
    conv_id = uuid.uuid4()

    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        eval_user = User(
            username=f"eval_dev_{uuid.uuid4().hex[:8]}",
            password_hash=hash_password("EvalTempPassword123!", settings),
            is_active=True,
        )
        db.add(eval_user)
        db.commit()
        user_id = eval_user.id

    model_info_dict: dict[str, Any] = {"name": target_model}
    try:
        meta = await adapter.show_model(target_model, settings=settings)
        model_info_dict = {
            "name": meta.name,
            "digest": meta.digest,
            "parameter_size": meta.parameter_size,
            "quantization_level": meta.quantization_level,
            "context_length": meta.context_length,
        }

        for idx, case in enumerate(cases, start=1):
            prior_ctx = (
                MinimalCorrectionContext.model_validate(case["prior_context"])
                if case.get("prior_context") is not None
                else None
            )
            task_id = uuid.uuid4() if case.get("active_task_goal") else None
            ext_in = ExtractionInput(
                user_id=user_id,
                message_id=uuid.uuid4(),
                message_text=case["input"],
                conversation_id=conv_id,
                task_id=task_id,
                active_task_goal=case.get("active_task_goal"),
                source_sequence_num=idx,
                source_created_at=datetime.now(timezone.utc),
                memory_generation=1,
                prior_context=prior_ctx,
            )

            res = await extract_preferences(
                extraction_input=ext_in,
                adapter=adapter,
                settings=settings,
                config_override=frozen_cfg,
                require_bound_task=False,
            )

            p_tok = sum(a.prompt_tokens or 0 for a in res.attempts)
            c_tok = sum(a.completion_tokens or 0 for a in res.attempts)
            t_tok = sum(a.total_tokens or 0 for a in res.attempts)
            lat = sum(a.latency_ms for a in res.attempts)

            trace = res.stage_trace
            raw_out, raw_props, raw_failed_json = _extract_raw_model_stage(
                trace.initial_raw_output if trace else res.raw_model_output
            )
            val_rep_out = trace.validated_repaired_outcome if trace else res.outcome
            val_rep_props = [
                {
                    "field_key": p.field_key,
                    "value": p.value,
                    "scope": p.scope,
                    "classification": p.classification,
                    "source_span": p.source_span,
                }
                for p in (trace.validated_repaired_proposals if trace else res.proposals)
            ]
            final_props = [
                {
                    "field_key": p.field_key,
                    "value": p.value,
                    "scope": p.scope,
                    "classification": p.classification,
                    "source_span": p.source_span,
                }
                for p in res.proposals
            ]

            exact_final, _, _ = _tuple_matches(final_props, case["expected_proposals"])
            passed_final = res.outcome == case["expected_outcome"] and exact_final

            exact_valrep, _, _ = _tuple_matches(val_rep_props, case["expected_proposals"])
            passed_valrep = val_rep_out == case["expected_outcome"] and exact_valrep

            records.append(
                {
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "input": case["input"],
                    "expected_outcome": case["expected_outcome"],
                    "expected_proposals": case["expected_proposals"],
                    "outcome": res.outcome,
                    "method": res.method,
                    "proposals": final_props,
                    "passed": passed_final,
                    "passed_validated_repaired": passed_valrep,
                    "raw_failed_json": raw_failed_json,
                    "repair_attempted": trace.repair_attempted if trace else False,
                    "repair_succeeded": trace.repair_succeeded if trace else False,
                    "deterministic_fallback_used": trace.deterministic_fallback_used if trace else False,
                    "deterministic_corrections_applied": (
                        trace.deterministic_corrections_applied if trace else []
                    ),
                    "warnings": res.validation_warnings,
                    "initial_raw_output": trace.initial_raw_output if trace else res.raw_model_output,
                    "repaired_raw_output": trace.repaired_raw_output if trace else None,
                    "stages": {
                        "raw_model": {"outcome": raw_out, "proposals": raw_props},
                        "validated_repaired": {"outcome": val_rep_out, "proposals": val_rep_props},
                        "final_pipeline": {"outcome": res.outcome, "proposals": final_props},
                    },
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "total_tokens": t_tok,
                    "latency_ms": lat,
                }
            )
            tag = "PASS" if passed_final else "FAIL"
            vr_tag = "PASS" if passed_valrep else "FAIL"
            print(
                f"[{idx:02d}/{len(cases)}] {case['case_id']} (final={tag}[{res.method}], val_rep={vr_tag}, {lat}ms): "
                f"out={res.outcome} props={[(p['field_key'], p['value'], p['scope']) for p in final_props]}"
            )
    finally:
        await adapter.aclose()
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            db.execute(delete(InferenceLease).where(InferenceLease.user_id == user_id))
            db.execute(delete(User).where(User.id == user_id))
            db.commit()
        engine.dispose()

    comparison: dict[str, Any] | None = None
    if args.baseline:
        base_path = _resolve_cli_path(args.baseline)
        if base_path.exists():
            base_data = json.loads(base_path.read_text(encoding="utf-8"))
            base_by_id = {r["case_id"]: bool(r["passed"]) for r in base_data.get("records", [])}
            fixed = [r["case_id"] for r in records if r["passed"] and base_by_id.get(r["case_id"]) is False]
            regressed = [r["case_id"] for r in records if not r["passed"] and base_by_id.get(r["case_id"]) is True]
            still_failing = [r["case_id"] for r in records if not r["passed"] and base_by_id.get(r["case_id"]) is False]
            comparison = {
                "baseline_file": str(base_path.relative_to(_REPO_ROOT)),
                "baseline_exact_match": base_data.get(
                    "final_pipeline_metrics", base_data.get("pipeline_metrics", {})
                ).get("exact_match_rate"),
                "fixed_cases": fixed,
                "regressed_cases": regressed,
                "still_failing_cases": still_failing,
            }

    summary = {
        "dataset": str(dataset_path.relative_to(_REPO_ROOT)),
        "prompt_version": EXTRACTION_PROMPT_VERSION,
        "schema_version": EXTRACTION_SCHEMA_VERSION,
        "model": target_model,
        "model_metadata": model_info_dict,
        "generation_config": frozen_cfg.to_dict(),
        "raw_model_metrics": _compute_stage_metrics(records, stage="raw_model"),
        "validated_repaired_metrics": _compute_stage_metrics(records, stage="validated_repaired"),
        "final_pipeline_metrics": _compute_stage_metrics(records, stage="final_pipeline"),
        "baseline_comparison": comparison,
        "failures": [r for r in records if not r["passed"]],
        "records": records,
    }

    out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n--- RAW MODEL METRICS (Attempt 1, Unvalidated) ---")
    print(json.dumps(summary["raw_model_metrics"], indent=2))
    print("\n--- VALIDATED + SINGLE-REPAIR METRICS (No Deterministic Rescue) ---")
    print(json.dumps(summary["validated_repaired_metrics"], indent=2))
    print("\n--- FINAL PIPELINE METRICS (Complete Module 6) ---")
    print(json.dumps(summary["final_pipeline_metrics"], indent=2))
    if comparison:
        print("\n--- BEFORE/AFTER COMPARISON ---")
        print(json.dumps(comparison, indent=2))
    print(f"\nSaved detailed results + {len(summary['failures'])} failure(s) to {out_path}")
    return 0


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Evaluate Module 6 extraction stages on dev cases.")
    p.add_argument("--model", default="qwen2.5:1.5b", help="Ollama model tag to evaluate")
    p.add_argument("--dataset", default="datasets/dev_extraction_v1.jsonl", help="Dataset JSONL path")
    p.add_argument(
        "--out",
        default="datasets/dev_extraction_v1_results_v2_1_5b.json",
        help="Output JSON artifact path",
    )
    p.add_argument(
        "--baseline",
        default="datasets/dev_extraction_v1_results.json",
        help="Optional baseline results JSON for per-case before/after diff",
    )
    return p.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run_eval(_parse_args())))
