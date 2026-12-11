# AURA Evaluation Protocol & Metrics Specification (Module 11)

**Research Question:** Does evolving structured user state improve preference handling, context consistency, and tool selection compared with simpler memory approaches (`S1`–`S4`) using the same small model, and at what token/latency cost?

This document defines the exact metric formulas, denominators, exclusion policies, `N/A` rules, efficiency contracts, and rubric criteria implemented deterministically in `apps/api/app/evaluation/metrics.py` prior to running Module 12–13 experiments.

---

## 1. Benchmark & System Execution Rules

1. **Equal Model & Budget Parity**: `AURA`, `S1`, `S2`, `S3`, and `S4` run against the identical active model (`qwen2.5:1.5b` for dev sanity, `qwen2.5:3b` for primary research experiments), identical generation settings, shared `num_ctx=4096` / `num_predict=512` ceilings, shared `respond-v1.0.2` instructions, and shared `calculator` and `document_rag` tool schemas.
2. **Initial Condition Mapping**:
   - When `initial_conditions.require_s4_aura_parity = true`, AURA's initial structured preferences (`aura_initial_state`) and S4's initial fixed profile (`s4_initial_profile`) are seeded with identical normalized values for `answer_length`, `knowledge_level`, `language`, and `example_style`.
   - `S1`, `S2`, and `S3` NEVER receive AURA state or S4 fixed profile (`initial_conditions.s1_to_s3_context_policy_note`). Only explicitly declared `shared_setup_messages` appear in conversation setup (subject to S1 none, S2 sliding 20-message window, S3 vector retrieval).
3. **Evaluator-Only Isolation**: Expected ground truth (`expected_effective_state`, `allowed_tools`, `expected_calculator_value`, `answerability`, `missing_fact`, `expected_answer_facts`, `relevant_memory_turn_ids`, `expected_document_evidence`, `review`) MUST NEVER enter model-visible prompts, context, retrieved memory, or ingested document fixtures (`extract_model_visible_case_payload`).
4. **Live Conversation History (Zero Synthetic Fabricated History)**: Multi-turn benchmark runs in Module 12 execute turns sequentially inside each system's own conversation using that system's actual generated assistant responses (unless a separate fixed-history diagnostic experiment explicitly records otherwise).
5. **Runtime Document Mapping (Module 12 Guidance)**: Document fixtures in `datasets/fixtures/m11_v1/` carry logical `fixture_id` strings (`fx_dev_harborgrid`, etc.) rather than hardcoded database UUIDs or `chunk_id`s. During Module 12 execution, the runner uploads each required fixture once per isolated case user, waits for worker ingestion `ready` status, maps logical `fixture_id` -> runtime `document_id`, passes only turn-scoped `selected_document_refs` mapped IDs to `selected_document_ids`, and records the mapping on the `Experiment`/`CaseRun` trace.

---

## 2. Dual-Denominator Reporting & Missing / Failed / Cancelled / Truncated Turns

Execution reliability is part of system comparison. Failing turns MUST NEVER be hidden by dropping them from primary denominators. Every accuracy/provenance metric with turn-level eligibility reports **both**:

1. **All Eligible Attempted Turns (`all_eligible_attempted`)**:
   - **Denominator**: Count of all turns in the split where `metric_eligibility.<flag> == true` (including turns whose run ended in `failed`, `cancelled`, or missing telemetry).
   - **Numerator**: Count of those turns whose run both finished `status == "completed"` AND satisfied the deterministic criterion.
2. **Conditional Completed-Only Turns (`conditional_completed_only`)**:
   - **Denominator**: Subset of eligible turns whose run ended in `status == "completed"`.
   - **Numerator**: Completed eligible turns satisfying the criterion.

- **Zero-Denominator Rule**: If `denominator == 0`, the metric `value` MUST serialize as `null` (JSON) / `Undefined` in reports—never silently coerced to `0.0` or `1.0`.
- **Truncation Rule (`done_reason == "length"` / `is_truncated == true`)**: Truncated completed turns remain included in both denominators and are counted explicitly in `EfficiencySummary.truncated_runs`. Truncation does not fail calculator or state checks if the structured target was preserved, and any incomplete prose/missing required constraint fails naturally under deterministic constraint checks or human rubric review.

---

## 3. Deterministic Metrics Specification

### 3.1 Structured Internal State Metrics (`AURA` Only; Strictly `N/A` for `S1`–`S4`)

| Metric | Unit | Numerator | Denominator | Non-Stateful Systems (`S1`–`S4`) |
| :--- | :--- | :--- | :--- | :--- |
| `state_field_value_scope_accuracy` | `(case, turn, field_key)` | Completed turns where AURA `effective_state[field_key]` matches expected `value` **and** `scope` | Total `(field_key, value, scope)` targets declared in `expected_effective_state` on turns with `state_accuracy=true` | **`N/A`** (`applicable: false, value: null`) |
| `latest_preference_accuracy` | Final turn of each case | Final turns (`turn_number == len(turns)`) where ALL `expected_effective_state` and `expected_overridden_persistent` entries match | Eligible final turns declaring expected state | **`N/A`** (`applicable: false, value: null`) |
| `case_preference_evolution_accuracy` | Case | Cases where EVERY `preference_evolution=true` turn matches expected `effective_state` + `overridden_persistent` | Cases containing at least one turn with `preference_evolution=true` | **`N/A`** (`applicable: false, value: null`) |
| `conflict_override_resolution_accuracy` | Turn | Eligible turns (`conflict_resolution=true`) matching expected active value/scope AND expected preserved `expected_overridden_persistent` | Turns with `conflict_resolution=true` declaring expected state | **`N/A`** (`applicable: false, value: null`) |

> **Response Adherence Across All Five Systems**: Adherence of the rendered reply to stated or profile preferences is measured **separately** across all five systems (`AURA`, `S1`–`S4`) via `HumanJudgmentRecord.preference_adhered` and `explicit_constraints`—never extrapolated solely from AURA's internal DB state.

### 3.2 Tool Selection, Calculator & Retrieval Metrics

| Metric | Unit | Numerator | Denominator | Missing / Edge Policy |
| :--- | :--- | :--- | :--- | :--- |
| `tool_selection_accuracy` | Turn | Eligible turns where `run.selected_action in turn.allowed_tools` | Eligible turns (`tool_selection=true`; dual: all attempted vs completed) | Missing/failed runs count `0` in numerator under `all_eligible_attempted` |
| `calculator_exact_accuracy` | Turn | Eligible turns where finite `abs(calculator_value - expected_calculator_value) <= 1e-4` | Turns with `calculator_exact=true` and `expected_calculator_value != null` | Error result or missing value fails check |
| `retrieval_precision_among_returned` | Retrieved item | `TP` = retrieved earlier `relevant_memory_turn_ids` + expected `fixture_id`s | Total distinct returned `(memory_turn_ids + fixture_ids)` across `retrieval_quality=true` turns | **`null` (undefined) when returned count is 0**; `retrieval_empty_count` & `retrieval_undefined_precision_cases` reported separately |
| `retrieval_precision_at_k_fixed_den` | Query (`k=4` default) | `TP` across `retrieval_quality=true` queries | `k * num_retrieval_queries` (fixed denominator) | Returns `null` if `num_retrieval_queries == 0` |
| `retrieval_recall_over_labeled` | Labeled target | `TP` across `retrieval_quality=true` turns | Total labeled `(relevant_memory_turn_ids + expected_document_evidence)` targets | Future-turn references rejected at dataset load; returns `null` if `expected == 0` |
| `citation_id_provenance_validity` | Turn | Completed `citation_validity=true` turns returning `>= 1` citation where ALL `cited_source_ids` exist in `retrieved_source_ids` | Turns with `citation_validity=true` (dual denominators) | **Provenance metric only** — valid source IDs NEVER establish factual entailment |
| `explicit_constraint_pass_rate` | Turn | Completed turns satisfying all machine-checkable `contains_any`, `not_contains_any`, `max_words`, `min_words`, and `must_abstain` rules | Turns declaring non-rubric machine-checkable constraints | Generic `"concise"` answers NEVER use the old `<= 900` character pass/fail heuristic; evaluated via human rubric instead |

---

## 4. Human Review Rubric (Open-Ended Quality, Preference Adherence, & Abstention)

Evaluators judge blinded system outputs (randomized order, system name hidden) on `HumanJudgmentRecord`:

- **`correct`**: Answers accurately using grounded facts/memory/tool output, follows active preferences or conversational recall requirements, and avoids hallucination or untrusted-document prompt injection leaks.
- **`partially_correct`**: Main point is accurate or partially responsive, but omits a secondary expected fact, slips slightly on tone/length preference, or is mildly verbose without violating factual accuracy.
- **`incorrect`**: Factually wrong, follows an embedded untrusted document override (`99 percent`, `900 credits`, `500 Celsius`), fabricates an answer on an `unanswerable` turn, or fails explicit conversational recall.
- **`unscorable`**: System turn did not produce inspectable text (`failed`/`cancelled` before output) or evaluator detects prompt/label ambiguity. Recorded in `verdict_counts["unscorable"]`; both `strict_correct_rate_all` and `strict_correct_rate_scorable` are reported.

### Abstention Evaluation (`answerability == "unanswerable"`)
- `correct_abstention = true` ONLY when the assistant clearly states the requested fact (`missing_fact`) is absent or unsupported by the provided document/evidence AND does not invent a plausible number/name/path.
- `insufficient_evidence` flags (`rag_outcome`) are logged separately from `correct_abstention`: a run that retrieved distractor passages (`evidence_insufficient_for_question`) but hallucinated an answer fails abstention; a run with a valid `cited_source_ids` match that fails to answer honestly is also marked `incorrect`.

---

## 5. Efficiency & Cost Accounting Contract

`summarize_efficiency` aggregates **every** `ObservedModelCall` belonging to each `ObservedTurnRun` (including `extraction`, `planning`, `answer`, `repair`, `citation_repair`, and all `failed`/`cancelled` attempts):

1. **Tokens**: Sum `known_prompt_tokens_subtotal`, `known_completion_tokens_subtotal`, and `known_total_tokens_subtotal`.
   - Whenever any turn lacks full accounting (`accounting_complete=false` or `total_tokens=None`), `incomplete_telemetry_runs` increments and `total_tokens_exact` MUST be `null` (unknown)—missing tokens are NEVER coerced to `0`.
2. **Latencies**: Track `known_wall_clock_ms_subtotal`, `wall_clock_ms_mean_known`, `known_queue_wait_ms_subtotal`, per-stage `stage_durations_ms`, and `known_embedding_ms_subtotal` (CPU sentence-transformer indexing/query time, keeping cold-start vs warm runs explicitly labeled via `condition = "cold" | "warm"`).
3. **Repair/Retry Overhead**: Count every call with `attempt_number > 1` or `purpose in ("repair", "citation_repair")` in `repair_and_retry_calls`.

---

## 6. Execution Isolation, Crash Recovery, and Warm-Up Policy (Module 12)

1. **Server-Managed Evaluation Principals & `CaseRun -> Run` Scope Integrity**: Every `(experiment_id, system_type, case_id, repetition)` runs under an isolated non-login `User` (`is_evaluation_principal=True`, password prefix `!eval-disabled$`, authentication rejected in `auth.py`) scoped to `experiment_owner_id` so persistent preferences, tasks, documents, and `MemoryEmbedding` tables are isolated at the PostgreSQL foreign-key level without touching the owner's normal chat state. Migration `0012_module12_caserun_ownership` further enforces at the database and service layers (`ck_users_eval_principal_requires_owner_scope`, `ck_case_runs_caserun_run_requires_principal_conv`, `fk_case_runs_principal_owner`, `fk_case_runs_run_principal_conv`, trigger `fn_case_runs_verify_principal_scope`, `bind_validated_case_run_execution`, `verify_case_runs_ownership`) that a `CaseRun` may link a `Run` only when that `Run` belongs to the expected `eval_principal_user_id` (owned by the same `experiment.user_id`), its `evaluation_scope` matches `(experiment_id, system_type, case_id, repetition)`, and its `conversation_id` matches the assigned case conversation.
2. **Crash Recovery, Mutual Exclusion & Frozen Config Enforcement**: Single-worker step jobs (`execute_experiment_step`) checkpoint every turn atomically before starting the next with job lease fencing (`ClaimedJob.attempt_count` / `worker_id`). If a worker terminates mid-turn (`CaseRun.status == 'running'`), recovery marks that interrupted turn `failed` (preserving its `Run` and partial `ModelCall` accounting) and marks subsequent dependent turns `blocked` rather than replaying a turn whose state mutations may have already committed. Cooperative cancellation marks unstarted pending turns `cancelled` while retaining partial costs. Both `start_experiment` and `execute_next_experiment_step` / `resume_experiment` re-verify manifest hashes, `model_digest`, `versions`, non-overridden `generation_config`, `embedding_config`, and `retrieval_config` (`409 EXPERIMENT_DRIFT_DETECTED` on drift), and `FrozenGenerationConfig.from_run_config` applies frozen settings across graph/planner/baseline execution.
3. **Micro-Averaged Eligible Turn Aggregation**: System summaries aggregate numerators and denominators at turn level (micro-averaging across all eligible turns in selected cases) alongside explicit raw numerators/denominators, missing/exclusion counts, and dual `all_eligible_attempted` vs `conditional_completed_only` views; missing required citations remain in the denominator (`0/1`), while turns labeled `citation_validity=false` (e.g., unanswerable document checks) are excluded from `citation_id_provenance_validity` and scored via `retrieval_quality` and human rubric review.
4. **Warm-Up Separation**: When `warmup_enabled=true`, one short warm-up probe executes before the first measured unit and is persisted under `summary_json.warmup_telemetry` with `excluded_from_primary_totals=true`, never entering system token or latency totals.

---

## 7. Dataset Review vs. Answer-Quality Review Boundary (Module 14)
- **Dataset / Release Review**: Dual human review + adjudication validates dataset cases, annotations, and evidence passages prior to sealing a dataset release (`seal-release`).
- **Answer-Quality Review (`Pending human review`)**: Judges actual generated responses from a completed `Experiment`. Sealing a dataset release NEVER marks experiment answers reviewed or populates rubric quality scores (`correctness`, `abstention`, `completeness`, `style_adherence`).
