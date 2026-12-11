"""Executable deterministic evaluation scorers, N/A state rules, and efficiency contracts (Module 11)."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.evaluation.ablations import AllSystemName, AURA_VARIANT_SYSTEMS
from app.evaluation.dataset_contract import EvaluationCase, EvaluationTurn, ToolOption

SystemName = AllSystemName
STATEFUL_SYSTEMS: frozenset[SystemName] = frozenset(AURA_VARIANT_SYSTEMS)  # type: ignore[arg-type]
RunOutcomeStatus = Literal["completed", "failed", "cancelled"]
ExecutionCondition = Literal["cold", "warm"]
RubricVerdict = Literal["correct", "partially_correct", "incorrect", "unscorable"]


class ObservedModelCall(BaseModel):
    """Telemetry captured for a single LLM invocation inside a turn run."""

    model_config = ConfigDict(extra="forbid")

    purpose: Literal["diagnostic", "extraction", "planning", "answer", "repair", "citation_repair"]
    attempt_number: int = Field(default=1, ge=1)
    status: Literal["completed", "failed", "cancelled", "timed_out"]
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    accounting_complete: bool = True
    queue_wait_ms: int | None = Field(default=None, ge=0)
    wall_clock_ms: int | None = Field(default=None, ge=0)


class ObservedTurnRun(BaseModel):
    """Normalized recorded execution output for one turn of an EvaluationCase on one system."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    turn_id: str
    system_type: SystemName
    status: RunOutcomeStatus
    done_reason: str | None = None
    is_truncated: bool = False
    condition: ExecutionCondition = "warm"

    # AURA structured state (MUST remain None for baselines s1-s4)
    effective_state: dict[str, dict[str, str]] | None = None
    overridden_persistent_state: dict[str, dict[str, str]] | None = None
    state_outcome: Literal["update", "no_op", "clarification_needed"] | None = None

    # Planning & tool execution
    selected_action: ToolOption | None = None
    calculator_value: float | None = None
    calculator_error_code: str | None = None

    # Retrieval & citations
    retrieved_memory_turn_ids: list[str] = Field(default_factory=list)
    retrieved_fixture_ids: list[str] = Field(default_factory=list)
    retrieved_source_ids: list[str] = Field(default_factory=list)
    cited_source_ids: list[str] = Field(default_factory=list)
    rag_outcome: str | None = None
    insufficient_evidence: bool | None = None

    # Answer & resources
    answer_text: str = ""
    model_calls: list[ObservedModelCall] = Field(default_factory=list)
    wall_clock_ms: int | None = Field(default=None, ge=0)
    queue_wait_ms: int | None = Field(default=None, ge=0)
    embedding_ms: int | None = Field(default=None, ge=0)
    stage_durations_ms: dict[str, int] = Field(default_factory=dict)


class HumanJudgmentRecord(BaseModel):
    """Human rubric judgment for open-ended answer quality, preference adherence, and abstention."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    turn_id: str
    system_type: SystemName
    reviewer_id: str
    verdict: RubricVerdict
    preference_adhered: bool | None = None
    factually_grounded: bool | None = None
    correct_abstention: bool | None = None
    notes: str = ""


class MetricValue(BaseModel):
    """Self-describing metric result preserving N/A, undefined zero-denominator, and exclusions."""

    model_config = ConfigDict(extra="forbid")

    name: str
    value: float | None
    applicable: bool = True
    numerator: float | None = None
    denominator: float | None = None
    unit: str = "ratio"
    exclusion_count: int = 0
    missing_count: int = 0
    notes: str = ""


class DualDenominatorMetric(BaseModel):
    """Pairs full attempted-turn denominator with completed-only conditional denominator."""

    model_config = ConfigDict(extra="forbid")

    name: str
    all_eligible_attempted: MetricValue
    conditional_completed_only: MetricValue


class EfficiencySummary(BaseModel):
    """Aggregated resource and latency accounting preserving unknown/incomplete telemetry honestly."""

    model_config = ConfigDict(extra="forbid")

    system_type: SystemName
    total_runs: int
    completed_runs: int
    failed_runs: int
    cancelled_runs: int
    truncated_runs: int
    total_model_calls: int
    repair_and_retry_calls: int
    known_prompt_tokens_subtotal: int
    known_completion_tokens_subtotal: int
    known_total_tokens_subtotal: int
    total_tokens_exact: int | None
    incomplete_telemetry_runs: int
    known_wall_clock_ms_subtotal: int
    wall_clock_ms_mean_known: float | None
    known_queue_wait_ms_subtotal: int
    known_embedding_ms_subtotal: int
    cold_runs: int
    warm_runs: int


class SystemEvaluationReport(BaseModel):
    """Complete deterministic score bundle for one system across a benchmark case collection."""

    model_config = ConfigDict(extra="forbid")

    system_type: SystemName
    state_metrics: dict[str, MetricValue]
    tool_selection: DualDenominatorMetric
    calculator_exact: DualDenominatorMetric
    retrieval_precision_among_returned: MetricValue
    retrieval_fixed_precision_at_k: MetricValue
    retrieval_recall_over_labeled: MetricValue
    retrieval_empty_count: int
    retrieval_undefined_precision_cases: int
    citation_id_validity: DualDenominatorMetric
    explicit_constraints: DualDenominatorMetric
    efficiency: EfficiencySummary
    rubric_summary: dict[str, Any] | None = None


def _na_metric(name: str, system_type: SystemName) -> MetricValue:
    return MetricValue(
        name=name,
        value=None,
        applicable=False,
        numerator=None,
        denominator=None,
        unit="ratio",
        notes=f"N/A: '{system_type}' exposes no structured internal user state.",
    )


def _ratio_metric(
    name: str,
    *,
    num: int,
    den: int,
    unit: str = "ratio",
    exclusion_count: int = 0,
    missing_count: int = 0,
    notes: str = "",
) -> MetricValue:
    return MetricValue(
        name=name,
        value=round(num / den, 4) if den > 0 else None,
        applicable=True,
        numerator=float(num),
        denominator=float(den),
        unit=unit,
        exclusion_count=exclusion_count,
        missing_count=missing_count,
        notes=notes if den > 0 else (notes or "Undefined: zero eligible denominator."),
    )


def _is_turn_state_match(turn: EvaluationTurn, run: ObservedTurnRun) -> bool:
    if run.status != "completed" or run.effective_state is None:
        return False
    for fk, expected in turn.expected_effective_state.items():
        actual = run.effective_state.get(fk)
        if not actual:
            return False
        if actual.get("value") != expected.value or actual.get("scope") != expected.scope:
            return False
    for fk, exp_pers in turn.expected_overridden_persistent.items():
        actual_pers = (run.overridden_persistent_state or {}).get(fk)
        if not actual_pers:
            return False
        if actual_pers.get("value") != exp_pers.value:
            return False
    return True


def _check_explicit_constraints(turn: EvaluationTurn, run: ObservedTurnRun) -> tuple[bool, bool]:
    """Evaluate only explicit machine-checkable turn constraints (returns `(eligible, passed)`)."""
    checkable_req = [c for c in turn.required_properties if c.kind != "rubric_requirement"]
    checkable_forb = [c for c in turn.forbidden_properties if c.kind != "rubric_requirement"]
    if not checkable_req and not checkable_forb:
        return False, False
    if run.status != "completed":
        return True, False

    lowered = run.answer_text.lower()
    word_count = len(re.findall(r"\S+", run.answer_text))

    for c in checkable_req:
        if c.kind == "contains_any":
            if not any(v.lower() in lowered for v in c.values):
                return True, False
        elif c.kind == "max_words" and c.limit is not None:
            if word_count > c.limit:
                return True, False
        elif c.kind == "min_words" and c.limit is not None:
            if word_count < c.limit:
                return True, False
        elif c.kind == "must_abstain":
            if not run.insufficient_evidence:
                return True, False

    for c in checkable_forb:
        if c.kind == "not_contains_any":
            if any(v.lower() in lowered for v in c.values):
                return True, False

    return True, True


def summarize_efficiency(
    system_type: SystemName,
    runs: list[ObservedTurnRun],
) -> EfficiencySummary:
    completed = sum(1 for r in runs if r.status == "completed")
    failed = sum(1 for r in runs if r.status == "failed")
    cancelled = sum(1 for r in runs if r.status == "cancelled")
    truncated = sum(1 for r in runs if r.is_truncated or r.done_reason == "length")

    total_calls = 0
    repair_retry_calls = 0
    known_p = 0
    known_c = 0
    known_t = 0
    incomplete_runs = 0
    known_wall = 0
    wall_count = 0
    known_queue = 0
    known_emb = 0
    cold_runs = sum(1 for r in runs if r.condition == "cold")
    warm_runs = sum(1 for r in runs if r.condition == "warm")

    for r in runs:
        run_incomplete = False
        if not r.model_calls and r.status in ("failed", "cancelled"):
            run_incomplete = True
        for c in r.model_calls:
            total_calls += 1
            if c.attempt_number > 1 or c.purpose in ("repair", "citation_repair"):
                repair_retry_calls += 1
            if not c.accounting_complete or c.total_tokens is None:
                run_incomplete = True
            if c.prompt_tokens is not None:
                known_p += c.prompt_tokens
            if c.completion_tokens is not None:
                known_c += c.completion_tokens
            if c.total_tokens is not None:
                known_t += c.total_tokens
            elif c.prompt_tokens is not None and c.completion_tokens is not None:
                known_t += c.prompt_tokens + c.completion_tokens
        if run_incomplete:
            incomplete_runs += 1
        if r.wall_clock_ms is not None:
            known_wall += r.wall_clock_ms
            wall_count += 1
        if r.queue_wait_ms is not None:
            known_queue += r.queue_wait_ms
        if r.embedding_ms is not None:
            known_emb += r.embedding_ms

    return EfficiencySummary(
        system_type=system_type,
        total_runs=len(runs),
        completed_runs=completed,
        failed_runs=failed,
        cancelled_runs=cancelled,
        truncated_runs=truncated,
        total_model_calls=total_calls,
        repair_and_retry_calls=repair_retry_calls,
        known_prompt_tokens_subtotal=known_p,
        known_completion_tokens_subtotal=known_c,
        known_total_tokens_subtotal=known_t,
        total_tokens_exact=known_t if incomplete_runs == 0 else None,
        incomplete_telemetry_runs=incomplete_runs,
        known_wall_clock_ms_subtotal=known_wall,
        wall_clock_ms_mean_known=round(known_wall / wall_count, 2) if wall_count else None,
        known_queue_wait_ms_subtotal=known_queue,
        known_embedding_ms_subtotal=known_emb,
        cold_runs=cold_runs,
        warm_runs=warm_runs,
    )


def score_human_rubric_judgments(
    judgments: list[HumanJudgmentRecord],
) -> dict[str, Any]:
    counts: Counter[str] = Counter(j.verdict for j in judgments)
    total = len(judgments)
    scorable = total - counts["unscorable"]
    pref_eligible = [j for j in judgments if j.preference_adhered is not None]
    abst_eligible = [j for j in judgments if j.correct_abstention is not None]
    return {
        "total_judgments": total,
        "scorable_judgments": scorable,
        "verdict_counts": {
            "correct": counts["correct"],
            "partially_correct": counts["partially_correct"],
            "incorrect": counts["incorrect"],
            "unscorable": counts["unscorable"],
        },
        "strict_correct_rate_all": round(counts["correct"] / total, 4) if total else None,
        "strict_correct_rate_scorable": round(counts["correct"] / scorable, 4) if scorable else None,
        "preference_adherence_rate": (
            round(sum(1 for j in pref_eligible if j.preference_adhered) / len(pref_eligible), 4)
            if pref_eligible
            else None
        ),
        "abstention_accuracy": (
            round(sum(1 for j in abst_eligible if j.correct_abstention) / len(abst_eligible), 4)
            if abst_eligible
            else None
        ),
    }


def evaluate_system_runs(
    *,
    system_type: SystemName,
    cases: list[EvaluationCase],
    runs: list[ObservedTurnRun],
    retrieval_k: int = 4,
    judgments: list[HumanJudgmentRecord] | None = None,
) -> SystemEvaluationReport:
    """Compute all Module 11 metrics deterministically for a single system."""
    run_map: dict[tuple[str, str], ObservedTurnRun] = {
        (r.case_id, r.turn_id): r for r in runs if r.system_type == system_type
    }
    system_runs = [r for r in runs if r.system_type == system_type]

    # State metrics (N/A for non-stateful baselines s1-s4)
    if system_type not in STATEFUL_SYSTEMS:
        state_metrics = {
            "state_field_value_scope_accuracy": _na_metric("state_field_value_scope_accuracy", system_type),
            "latest_preference_accuracy": _na_metric("latest_preference_accuracy", system_type),
            "case_preference_evolution_accuracy": _na_metric("case_preference_evolution_accuracy", system_type),
            "conflict_override_resolution_accuracy": _na_metric(
                "conflict_override_resolution_accuracy", system_type
            ),
        }
    else:
        field_num = field_den = 0
        latest_num = latest_den = 0
        evo_num = evo_den = 0
        conf_num = conf_den = 0
        missing_state_runs = 0

        for case in cases:
            case_evo_eligible = any(t.metric_eligibility.preference_evolution for t in case.turns)
            case_evo_ok = True
            for turn in case.turns:
                run = run_map.get((case.case_id, turn.turn_id))
                if turn.metric_eligibility.state_accuracy and (
                    turn.expected_effective_state or turn.expected_overridden_persistent
                ):
                    if run is None or run.effective_state is None:
                        missing_state_runs += 1
                    # Field-level counts
                    keys_for_turn = len(turn.expected_effective_state)
                    field_den += keys_for_turn
                    if run and run.status == "completed" and run.effective_state is not None:
                        for fk, exp in turn.expected_effective_state.items():
                            act = run.effective_state.get(fk)
                            if act and act.get("value") == exp.value and act.get("scope") == exp.scope:
                                field_num += 1
                    turn_ok = bool(run and _is_turn_state_match(turn, run))
                    if turn.turn_number == len(case.turns):
                        latest_den += 1
                        if turn_ok:
                            latest_num += 1
                    if turn.metric_eligibility.conflict_resolution:
                        conf_den += 1
                        if turn_ok:
                            conf_num += 1
                    if turn.metric_eligibility.preference_evolution and not turn_ok:
                        case_evo_ok = False
                elif turn.metric_eligibility.preference_evolution and (
                    run is None or not _is_turn_state_match(turn, run)
                ):
                    case_evo_ok = False

            if case_evo_eligible:
                evo_den += 1
                if case_evo_ok:
                    evo_num += 1

        state_metrics = {
            "state_field_value_scope_accuracy": _ratio_metric(
                "state_field_value_scope_accuracy",
                num=field_num,
                den=field_den,
                missing_count=missing_state_runs,
            ),
            "latest_preference_accuracy": _ratio_metric(
                "latest_preference_accuracy", num=latest_num, den=latest_den
            ),
            "case_preference_evolution_accuracy": _ratio_metric(
                "case_preference_evolution_accuracy", num=evo_num, den=evo_den
            ),
            "conflict_override_resolution_accuracy": _ratio_metric(
                "conflict_override_resolution_accuracy", num=conf_num, den=conf_den
            ),
        }

    # Tool selection, calculator, explicit constraints & citation provenance (dual denominators)
    tool_all_num = tool_all_den = tool_comp_num = tool_comp_den = 0
    calc_all_num = calc_all_den = calc_comp_num = calc_comp_den = 0
    cite_all_num = cite_all_den = cite_comp_num = cite_comp_den = 0
    cons_all_num = cons_all_den = cons_comp_num = cons_comp_den = 0

    ret_tp = 0
    ret_returned = 0
    ret_expected = 0
    ret_query_count = 0
    ret_empty_count = 0
    ret_undef_prec = 0

    for case in cases:
        for turn in case.turns:
            run = run_map.get((case.case_id, turn.turn_id))

            # Tool selection
            if turn.metric_eligibility.tool_selection:
                tool_all_den += 1
                if run and run.status == "completed":
                    tool_comp_den += 1
                    if run.selected_action in turn.allowed_tools:
                        tool_all_num += 1
                        tool_comp_num += 1

            # Calculator exact accuracy
            if turn.metric_eligibility.calculator_exact and turn.expected_calculator_value is not None:
                calc_all_den += 1
                if run and run.status == "completed":
                    calc_comp_den += 1
                    if (
                        run.calculator_value is not None
                        and math.isfinite(run.calculator_value)
                        and abs(run.calculator_value - turn.expected_calculator_value) <= 1e-4
                    ):
                        calc_all_num += 1
                        calc_comp_num += 1

            # Retrieval quality (both memory turn IDs and document fixtures)
            if turn.metric_eligibility.retrieval_quality:
                ret_query_count += 1
                expected_mem = set(turn.relevant_memory_turn_ids)
                expected_fix = {ev.fixture_id for ev in turn.expected_document_evidence}
                ret_expected += len(expected_mem) + len(expected_fix)

                obs_mem = set(run.retrieved_memory_turn_ids) if run else set()
                obs_fix = set(run.retrieved_fixture_ids) if run else set()
                n_returned = len(obs_mem) + len(obs_fix)
                ret_returned += n_returned
                if n_returned == 0:
                    ret_empty_count += 1
                    ret_undef_prec += 1
                ret_tp += len(expected_mem & obs_mem) + len(expected_fix & obs_fix)

            # Citation-ID provenance validity (distinct from claim-level factual support)
            if turn.metric_eligibility.citation_validity:
                cite_all_den += 1
                if run and run.status == "completed":
                    cite_comp_den += 1
                    retrieved_set = set(run.retrieved_source_ids)
                    cited = run.cited_source_ids
                    all_valid_ids = bool(cited) and all(cid in retrieved_set for cid in cited)
                    if all_valid_ids:
                        cite_all_num += 1
                        cite_comp_num += 1

            # Explicit machine-checkable constraints (never arbitrary generic prose checks)
            if run is not None:
                elig, passed = _check_explicit_constraints(turn, run)
                if elig:
                    cons_all_den += 1
                    if run.status == "completed":
                        cons_comp_den += 1
                        if passed:
                            cons_all_num += 1
                            cons_comp_num += 1

    return SystemEvaluationReport(
        system_type=system_type,
        state_metrics=state_metrics,
        tool_selection=DualDenominatorMetric(
            name="tool_selection_accuracy",
            all_eligible_attempted=_ratio_metric(
                "tool_selection_accuracy_all", num=tool_all_num, den=tool_all_den
            ),
            conditional_completed_only=_ratio_metric(
                "tool_selection_accuracy_completed", num=tool_comp_num, den=tool_comp_den
            ),
        ),
        calculator_exact=DualDenominatorMetric(
            name="calculator_exact_accuracy",
            all_eligible_attempted=_ratio_metric(
                "calculator_exact_all", num=calc_all_num, den=calc_all_den
            ),
            conditional_completed_only=_ratio_metric(
                "calculator_exact_completed", num=calc_comp_num, den=calc_comp_den
            ),
        ),
        retrieval_precision_among_returned=_ratio_metric(
            "retrieval_precision_among_returned",
            num=ret_tp,
            den=ret_returned,
            notes="Undefined (None) when zero items were returned across eligible retrieval queries.",
        ),
        retrieval_fixed_precision_at_k=_ratio_metric(
            f"retrieval_precision_at_{retrieval_k}_fixed_den",
            num=ret_tp,
            den=retrieval_k * ret_query_count,
            notes=f"Fixed denominator = {retrieval_k} * {ret_query_count} eligible retrieval queries.",
        ),
        retrieval_recall_over_labeled=_ratio_metric(
            "retrieval_recall_over_labeled_relevant",
            num=ret_tp,
            den=ret_expected,
            notes="Ratio of labeled relevant memory/document targets retrieved.",
        ),
        retrieval_empty_count=ret_empty_count,
        retrieval_undefined_precision_cases=ret_undef_prec,
        citation_id_validity=DualDenominatorMetric(
            name="citation_id_provenance_validity",
            all_eligible_attempted=_ratio_metric(
                "citation_id_validity_all",
                num=cite_all_num,
                den=cite_all_den,
                notes="Provenance check only: cited IDs belong to retrieved sources; does NOT establish factual entailment.",
            ),
            conditional_completed_only=_ratio_metric(
                "citation_id_validity_completed",
                num=cite_comp_num,
                den=cite_comp_den,
                notes="Provenance check only among completed runs; does NOT establish factual entailment.",
            ),
        ),
        explicit_constraints=DualDenominatorMetric(
            name="explicit_constraint_pass_rate",
            all_eligible_attempted=_ratio_metric(
                "explicit_constraint_all", num=cons_all_num, den=cons_all_den
            ),
            conditional_completed_only=_ratio_metric(
                "explicit_constraint_completed", num=cons_comp_num, den=cons_comp_den
            ),
        ),
        efficiency=summarize_efficiency(system_type, system_runs),
        rubric_summary=(
            score_human_rubric_judgments(
                [j for j in judgments if j.system_type == system_type]
            )
            if judgments is not None
            else None
        ),
    )
