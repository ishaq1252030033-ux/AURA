"""Deterministic unit and validation tests for Module 11 datasets, leakage audits, scorers, and review sealing."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.evaluation.cli import main as eval_cli_main
from app.evaluation.dataset_contract import (
    ALL_PRIMARY_CATEGORIES,
    ALL_SPLITS,
    EvaluationCase,
    extract_model_visible_case_payload,
)
from app.evaluation.metrics import (
    HumanJudgmentRecord,
    ObservedModelCall,
    ObservedTurnRun,
    evaluate_system_runs,
)
from app.evaluation.review import (
    export_review_templates,
    seal_dataset_release,
    validate_reviews_against_cases,
)
from app.evaluation.validation import (
    DEFAULT_DATASET_DIR,
    DEFAULT_FIXTURES_DIR,
    audit_dataset_leakage,
    validate_dataset_and_evidence,
)


def _sample_case_dict(
    *,
    case_id: str = "dev_unit_001",
    family_id: str = "fam_unit_01",
    split: str = "dev",
    category: str = "tool_and_answerability",
    extra_turn_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    turns = [
        {
            "turn_id": "t1",
            "turn_number": 1,
            "user_message": "Keep answers concise from now on. Also note staging cluster=alpha-7.",
            "expected_effective_state": {
                "answer_length": {"value": "concise", "scope": "persistent"}
            },
            "expected_state_outcome": "update",
            "allowed_tools": ["direct"],
            "answerability": "not_applicable",
            "expected_answer_facts": ["alpha-7"],
            "conversational_recall_facts": ["alpha-7"],
            "annotation_notes": "EVAL_SECRET_T1_NOTE",
        },
        {
            "turn_id": "t2",
            "turn_number": 2,
            "user_message": "Calculate (12 * 5) + 4.",
            "expected_effective_state": {
                "answer_length": {"value": "concise", "scope": "persistent"}
            },
            "expected_state_outcome": "no_op",
            "allowed_tools": ["calculator"],
            "expected_calculator_expression": "(12 * 5) + 4",
            "expected_calculator_value": 64.0,
            "answerability": "answerable",
            "expected_answer_facts": ["64"],
            "metric_eligibility": {
                "state_accuracy": True,
                "tool_selection": True,
                "calculator_exact": True,
                "answer_rubric": True,
            },
        },
        {
            "turn_id": "t3",
            "turn_number": 3,
            "user_message": "Recall the cluster from turn 1.",
            "expected_effective_state": {
                "answer_length": {"value": "concise", "scope": "persistent"}
            },
            "expected_state_outcome": "no_op",
            "allowed_tools": ["direct"],
            "answerability": "answerable",
            "expected_answer_facts": ["alpha-7"],
            "conversational_recall_facts": ["alpha-7"],
            "relevant_memory_turn_ids": ["t1"],
            "metric_eligibility": {
                "state_accuracy": True,
                "tool_selection": True,
                "retrieval_quality": True,
                "answer_rubric": True,
            },
            **(extra_turn_override or {}),
        },
    ]
    return {
        "schema_version": "eval-case-v1.0.0",
        "case_id": case_id,
        "scenario_family_id": family_id,
        "split": split,
        "primary_category": category,
        "description": "Controlled unit test case for Module 11 contracts.",
        "initial_conditions": {
            "aura_initial_state": [],
            "s4_initial_profile": None,
            "require_s4_aura_parity": False,
            "shared_setup_messages": [],
            "available_fixture_ids": [],
            "default_selected_fixture_ids": [],
        },
        "turns": turns,
        "provenance": {
            "origin": "synthetic",
            "generator_version": "unit-v1",
            "created_at": "2026-12-11T00:00:00Z",
        },
        "review": {
            "human_reviewed": False,
            "review_status": "pending_review",
            "review_records": [],
        },
    }


def test_contract_rejects_invalid_state_unknown_fields_and_future_turn_refs() -> None:
    # Unknown extra field rejected
    bad_extra = _sample_case_dict()
    bad_extra["unknown_extra"] = 123
    with pytest.raises(ValidationError):
        EvaluationCase.model_validate(bad_extra)

    # Unsupported state key rejected
    bad_key = _sample_case_dict()
    bad_key["turns"][0]["expected_effective_state"] = {
        "favorite_color": {"value": "blue", "scope": "persistent"}
    }
    with pytest.raises(ValidationError):
        EvaluationCase.model_validate(bad_key)

    # Unsupported state value rejected
    bad_val = _sample_case_dict()
    bad_val["turns"][0]["expected_effective_state"] = {
        "answer_length": {"value": "mega_long", "scope": "persistent"}
    }
    with pytest.raises(ValidationError):
        EvaluationCase.model_validate(bad_val)

    # Future-turn memory reference rejected (t2 referencing t3)
    bad_future = _sample_case_dict()
    bad_future["turns"][1]["relevant_memory_turn_ids"] = ["t3"]
    with pytest.raises(ValidationError, match="future-turn"):
        EvaluationCase.model_validate(bad_future)

    # Same-turn self-reference rejected (t2 referencing t2)
    bad_self = _sample_case_dict()
    bad_self["turns"][1]["relevant_memory_turn_ids"] = ["t2"]
    with pytest.raises(ValidationError, match="future-turn"):
        EvaluationCase.model_validate(bad_self)

    # Unanswerable turn without missing_fact rejected
    bad_unans = _sample_case_dict()
    bad_unans["turns"][2]["answerability"] = "unanswerable"
    bad_unans["turns"][2]["missing_fact"] = None
    with pytest.raises(ValidationError, match="missing_fact"):
        EvaluationCase.model_validate(bad_unans)

    # S4/AURA initial parity mismatch rejected
    bad_parity = _sample_case_dict()
    bad_parity["initial_conditions"]["require_s4_aura_parity"] = True
    bad_parity["initial_conditions"]["aura_initial_state"] = [
        {"field_key": "answer_length", "value": "concise", "scope": "persistent"}
    ]
    bad_parity["initial_conditions"]["s4_initial_profile"] = {
        "answer_length": "detailed",
        "knowledge_level": "intermediate",
        "language": "en",
        "example_style": "code_first",
    }
    with pytest.raises(ValidationError, match="parity mismatch"):
        EvaluationCase.model_validate(bad_parity)


def test_model_visible_payload_strips_all_evaluator_only_fields() -> None:
    raw = _sample_case_dict()
    raw["turns"][2]["missing_fact"] = None
    raw["turns"][2]["annotation_notes"] = "FORBIDDEN_EVALUATOR_HINT_999"
    raw["turns"][2]["expected_answer_facts"] = ["SECRET_EXPECTED_FACT_777"]
    case = EvaluationCase.model_validate(raw)

    visible = extract_model_visible_case_payload(case)
    serialized = json.dumps(visible)
    for secret in (
        "FORBIDDEN_EVALUATOR_HINT_999",
        "SECRET_EXPECTED_FACT_777",
        "EVAL_SECRET_T1_NOTE",
        "expected_effective_state",
        "allowed_tools",
        "relevant_memory_turn_ids",
        "answerability",
        "review_status",
    ):
        assert secret not in serialized


def test_candidate_dataset_passes_all_validation_evidence_and_leakage_checks() -> None:
    cases, fixtures, report = validate_dataset_and_evidence(
        dataset_dir=DEFAULT_DATASET_DIR,
        fixtures_dir=DEFAULT_FIXTURES_DIR,
    )
    assert report.ok, report.errors
    assert report.cases_loaded == 120
    assert report.counts_by_split == {"dev": 30, "validation": 30, "held_out_candidate": 60}
    assert report.fixtures_loaded == 9

    for sp in ALL_SPLITS:
        for cat in ALL_PRIMARY_CATEGORIES:
            assert report.split_category_matrix[sp][cat]["cases"] >= 4

    leak = audit_dataset_leakage(
        cases, fixtures, datasets_root=DEFAULT_DATASET_DIR.parent, jaccard_threshold=0.72
    )
    assert leak.ok, leak.to_dict()
    assert leak.cross_split_family_collisions == []
    assert leak.cross_split_fixture_collisions == []
    assert leak.cross_split_exact_message_collisions == []
    assert leak.cross_split_exact_conversation_collisions == []
    assert leak.legacy_dev_exact_overlaps == []


def test_broken_passage_duplicate_id_and_cross_split_family_rejected(tmp_path: Path) -> None:
    ds_dir = tmp_path / "ds"
    fx_dir = tmp_path / "fx"
    shutil.copytree(DEFAULT_DATASET_DIR, ds_dir)
    shutil.copytree(DEFAULT_FIXTURES_DIR, fx_dir)
    (ds_dir / "manifest.json").unlink()  # test direct content checks separate from manifest hash

    # Inject a broken verbatim passage into dev.jsonl
    dev_path = ds_dir / "dev.jsonl"
    dev_lines = dev_path.read_text(encoding="utf-8").splitlines()
    first_obj = json.loads(dev_lines[0])
    # Also test cross-split scenario family collision with validation.jsonl
    val_lines = (ds_dir / "validation.jsonl").read_text(encoding="utf-8").splitlines()
    val_obj = json.loads(val_lines[0])
    first_obj["scenario_family_id"] = val_obj["scenario_family_id"]
    # Add nonexistent fixture passage reference
    first_obj["initial_conditions"]["available_fixture_ids"] = ["fx_dev_harborgrid"]
    first_obj["turns"][0]["expected_document_evidence"] = [
        {
            "fixture_id": "fx_dev_harborgrid",
            "verbatim_passage": "THIS PASSAGE DOES NOT EXIST IN HARBORGRID SPEC.",
            "section_or_line_ref": "Section 1",
        }
    ]
    dev_lines[0] = json.dumps(first_obj)
    dev_path.write_text("\n".join(dev_lines) + "\n", encoding="utf-8")

    cases, fixtures, rep = validate_dataset_and_evidence(dataset_dir=ds_dir, fixtures_dir=fx_dir)
    assert not rep.ok
    joined = "\n".join(rep.errors)
    assert "verbatim passage not found" in joined
    assert "spans multiple splits" in joined

    leak = audit_dataset_leakage(cases, fixtures, datasets_root=tmp_path)
    assert not leak.ok
    assert len(leak.cross_split_family_collisions) == 1


def test_metrics_na_denominators_failed_runs_citation_separation_and_no_900_char_heuristic() -> None:
    case_dict = _sample_case_dict()
    # Add a RAG citation turn cleanly
    case_dict["initial_conditions"]["available_fixture_ids"] = ["fx_unit"]
    case_dict["turns"][2] = {
        "turn_id": "t3",
        "turn_number": 3,
        "user_message": "Summarize key points concisely in your own words from the doc.",
        "selected_document_refs": ["fx_unit"],
        "expected_effective_state": {
            "answer_length": {"value": "concise", "scope": "persistent"}
        },
        "expected_state_outcome": "no_op",
        "allowed_tools": ["document_rag"],
        "answerability": "answerable",
        "expected_answer_facts": ["alpha-7"],
        "relevant_memory_turn_ids": ["t1"],
        "expected_document_evidence": [
            {
                "fixture_id": "fx_unit",
                "verbatim_passage": "Cluster alpha-7 operates at port 7000.",
                "section_or_line_ref": "Section 1",
            }
        ],
        "metric_eligibility": {
            "state_accuracy": True,
            "tool_selection": True,
            "retrieval_quality": True,
            "citation_validity": True,
            "answer_rubric": True,
        },
    }
    case = EvaluationCase.model_validate(case_dict)

    # AURA runs: t1 completed (>900 chars generic prose must NOT fail explicit_constraints!),
    # t2 FAILED (must stay in all_eligible_attempted denominator!),
    # t3 completed with empty retrieval (precision_among_returned=None) + valid citation provenance on invented doc vs retrieved!
    long_generic_concise_prose = "concise summary " * 80  # >1200 chars, no explicit max_words constraint
    aura_runs = [
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t1",
            system_type="aura",
            status="completed",
            condition="cold",
            effective_state={"answer_length": {"value": "concise", "scope": "persistent"}},
            selected_action="direct",
            answer_text=long_generic_concise_prose,
            model_calls=[
                ObservedModelCall(
                    purpose="extraction", prompt_tokens=100, completion_tokens=20, total_tokens=120, status="completed"
                ),
                ObservedModelCall(
                    purpose="answer", prompt_tokens=150, completion_tokens=60, total_tokens=210, status="completed"
                ),
            ],
            wall_clock_ms=420,
            queue_wait_ms=15,
        ),
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t2",
            system_type="aura",
            status="failed",
            condition="warm",
            selected_action=None,
            model_calls=[
                ObservedModelCall(
                    purpose="planning",
                    attempt_number=1,
                    status="failed",
                    prompt_tokens=90,
                    completion_tokens=None,
                    total_tokens=None,
                    accounting_complete=False,
                )
            ],
            wall_clock_ms=210,
        ),
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t3",
            system_type="aura",
            status="completed",
            condition="warm",
            effective_state={"answer_length": {"value": "concise", "scope": "persistent"}},
            selected_action="document_rag",
            retrieved_memory_turn_ids=[],
            retrieved_fixture_ids=[],
            retrieved_source_ids=["doc:1:c0"],
            cited_source_ids=["doc:1:c0"],
            model_calls=[
                ObservedModelCall(
                    purpose="answer", prompt_tokens=200, completion_tokens=50, total_tokens=250, status="completed"
                )
            ],
            wall_clock_ms=300,
        ),
    ]

    # S1 baseline runs: identical turns, no structured state
    s1_runs = [
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t1",
            system_type="s1",
            status="completed",
            selected_action="direct",
            answer_text="Noted.",
            model_calls=[
                ObservedModelCall(
                    purpose="answer", prompt_tokens=80, completion_tokens=10, total_tokens=90, status="completed"
                )
            ],
            wall_clock_ms=120,
        ),
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t2",
            system_type="s1",
            status="completed",
            selected_action="calculator",
            calculator_value=64.0,
            answer_text="64",
            model_calls=[
                ObservedModelCall(
                    purpose="answer", prompt_tokens=80, completion_tokens=10, total_tokens=90, status="completed"
                )
            ],
            wall_clock_ms=110,
        ),
        ObservedTurnRun(
            case_id=case.case_id,
            turn_id="t3",
            system_type="s1",
            status="completed",
            selected_action="document_rag",
            retrieved_source_ids=["doc:1:c0"],
            cited_source_ids=["doc:1:c0"],
            answer_text="Unsupported hallucinated answer despite valid citation ID.",
            model_calls=[
                ObservedModelCall(
                    purpose="answer", prompt_tokens=100, completion_tokens=20, total_tokens=120, status="completed"
                )
            ],
            wall_clock_ms=140,
        ),
    ]

    # Human judgments mark t3 S1 as incorrect factual support despite valid citation ID
    judgments = [
        HumanJudgmentRecord(
            case_id=case.case_id,
            turn_id="t3",
            system_type="s1",
            reviewer_id="rev_a",
            verdict="incorrect",
            preference_adhered=False,
            factually_grounded=False,
            correct_abstention=False,
        )
    ]

    rep_aura = evaluate_system_runs(
        system_type="aura", cases=[case], runs=aura_runs, retrieval_k=4
    )
    rep_s1 = evaluate_system_runs(
        system_type="s1", cases=[case], runs=s1_runs, retrieval_k=4, judgments=judgments
    )

    # Baselines MUST report N/A (`applicable=False`, `value=None`) for ALL internal state metrics
    for metric in rep_s1.state_metrics.values():
        assert metric.applicable is False
        assert metric.value is None

    # AURA internal state: 2 of 3 turns completed with concise (`t2` failed -> numerator 2 / denominator 3)
    assert rep_aura.state_metrics["state_field_value_scope_accuracy"].applicable is True
    assert rep_aura.state_metrics["state_field_value_scope_accuracy"].numerator == 2.0
    assert rep_aura.state_metrics["state_field_value_scope_accuracy"].denominator == 3.0

    # Failed turn t2 reduces all_eligible_attempted tool & calculator metrics instead of being hidden
    assert rep_aura.tool_selection.all_eligible_attempted.numerator == 2.0
    assert rep_aura.tool_selection.all_eligible_attempted.denominator == 3.0
    assert rep_aura.tool_selection.conditional_completed_only.numerator == 2.0
    assert rep_aura.tool_selection.conditional_completed_only.denominator == 2.0
    assert rep_aura.calculator_exact.all_eligible_attempted.value == 0.0
    assert rep_aura.calculator_exact.conditional_completed_only.value is None  # zero completed calc turns -> None!

    # Empty retrieval leaves precision_among_returned undefined (None) cleanly
    assert rep_aura.retrieval_empty_count == 1
    assert rep_aura.retrieval_undefined_precision_cases == 1
    assert rep_aura.retrieval_precision_among_returned.value is None
    assert rep_aura.retrieval_fixed_precision_at_k.denominator == 4.0

    # No arbitrary 900-char heuristic applied
    assert rep_aura.explicit_constraints.all_eligible_attempted.value is None

    # Incomplete telemetry keeps total_tokens_exact=None while retaining known subtotals
    assert rep_aura.efficiency.failed_runs == 1
    assert rep_aura.efficiency.incomplete_telemetry_runs == 1
    assert rep_aura.efficiency.total_tokens_exact is None
    assert rep_aura.efficiency.known_total_tokens_subtotal == 580
    assert rep_aura.efficiency.cold_runs == 1
    assert rep_aura.efficiency.warm_runs == 2

    # Citation provenance valid (1.0) even when human judgment records factual error (0.0)
    assert rep_s1.citation_id_validity.all_eligible_attempted.value == 1.0
    assert rep_s1.rubric_summary is not None
    assert rep_s1.rubric_summary["strict_correct_rate_all"] == 0.0


def test_review_disagreements_tampered_hashes_and_unreviewed_block_release(tmp_path: Path) -> None:
    ds_dir = tmp_path / "ds"
    fx_dir = tmp_path / "fx"
    rev_dir = tmp_path / "reviews"
    rel_dir = tmp_path / "releases"
    shutil.copytree(DEFAULT_DATASET_DIR, ds_dir)
    shutil.copytree(DEFAULT_FIXTURES_DIR, fx_dir)

    # 1. Empty exported template refuses seal_dataset_release
    csv_out = rev_dir / "tpl.csv"
    jsonl_out = rev_dir / "tpl.jsonl"
    exported = export_review_templates(
        dataset_dir=ds_dir, fixtures_dir=fx_dir, out_csv=csv_out, out_jsonl=jsonl_out
    )
    assert exported == 120
    with pytest.raises(ValueError, match="unreviewed"):
        seal_dataset_release(
            release_version="v1.0.0-bad",
            dataset_dir=ds_dir,
            fixtures_dir=fx_dir,
            review_path=jsonl_out,
            release_dir=rel_dir,
        )

    # 2. Disagreement across all cases without adjudication blocks validation
    cases, _, _ = validate_dataset_and_evidence(dataset_dir=ds_dir, fixtures_dir=fx_dir)
    now_iso = datetime.now(timezone.utc).isoformat()
    disagreed_lines = []
    for idx, c in enumerate(cases):
        r1 = {
            "reviewer_id": "human_alice",
            "reviewed_at": now_iso,
            "decision": "approved",
            "scope_correct": True,
            "ground_truth_correct": True,
            "tools_correct": True,
            "evidence_correct": True,
            "category_split_ok": True,
            "duplicate_clearance": True,
            "notes": "",
        }
        r2 = {
            "reviewer_id": "human_bob",
            "reviewed_at": now_iso,
            "decision": "needs_revision" if idx == 0 else "approved",
            "scope_correct": False if idx == 0 else True,
            "ground_truth_correct": True,
            "tools_correct": True,
            "evidence_correct": True,
            "category_split_ok": True,
            "duplicate_clearance": True,
            "notes": "Scope check differed" if idx == 0 else "",
        }
        disagreed_lines.append(
            json.dumps({"case_id": c.case_id, "reviewer_1": r1, "reviewer_2": r2, "adjudication": None})
        )
    disagreed_file = rev_dir / "disagreed.jsonl"
    disagreed_file.write_text("\n".join(disagreed_lines) + "\n", encoding="utf-8")

    rev_rep = validate_reviews_against_cases(cases, disagreed_file)
    assert not rev_rep.ok
    assert len(rev_rep.disagreements_needing_adjudication) == 1

    # 3. Adding independent adjudicator resolves disagreement cleanly and enables sealing
    first = json.loads(disagreed_lines[0])
    first["adjudication"] = {
        "adjudicator_id": "human_carol",
        "adjudicated_at": now_iso,
        "final_decision": "approved",
        "resolved_fields": ["decision", "scope_correct"],
        "resolution_notes": "Confirmed turn override scope aligns with specification.",
    }
    disagreed_lines[0] = json.dumps(first)
    adjudicated_file = rev_dir / "adjudicated.jsonl"
    adjudicated_file.write_text("\n".join(disagreed_lines) + "\n", encoding="utf-8")

    sealed = seal_dataset_release(
        release_version="v1.0.0-reviewed",
        dataset_dir=ds_dir,
        fixtures_dir=fx_dir,
        review_path=adjudicated_file,
        release_dir=rel_dir,
    )
    assert sealed["human_reviewed"] is True
    assert sealed["cases_count"] == 120

    # Refuses overwriting already-sealed release
    with pytest.raises(ValueError, match="already exists"):
        seal_dataset_release(
            release_version="v1.0.0-reviewed",
            dataset_dir=ds_dir,
            fixtures_dir=fx_dir,
            review_path=adjudicated_file,
            release_dir=rel_dir,
        )

    # 4. Modifying a fixture file invalidates recorded manifest.json hash
    (fx_dir / "dev_harborgrid_telemetry.md").write_text(
        "# Modified HarborGrid\nTampered content breaking SHA-256 parity.\n", encoding="utf-8"
    )
    _, _, tampered_rep = validate_dataset_and_evidence(dataset_dir=ds_dir, fixtures_dir=fx_dir)
    assert not tampered_rep.ok
    assert any("SHA-256 mismatch" in err for err in tampered_rep.errors)

    # 5. CLI smoke invocation against real candidate dataset succeeds
    assert (
        eval_cli_main(
            ["validate", "--dataset-dir", str(DEFAULT_DATASET_DIR), "--fixtures-dir", str(DEFAULT_FIXTURES_DIR)]
        )
        == 0
    )
