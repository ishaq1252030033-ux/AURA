# AURA Human Annotation, Verification, & Release Guide (Module 11)

All candidate cases in `datasets/benchmark_v1/` (`30` dev, `30` validation, `60` held-out candidate; `449` turns) are synthetically generated (`origin="synthetic"`, `human_reviewed=false`, `review_status="pending_review"`). **No synthetic candidate set may be treated as a completed blind benchmark until two independent human reviewers approve every case and resolve all disagreements.**

---

## 1. Roles & Independence Rules

1. **Reviewer 1 (`reviewer_1`)** and **Reviewer 2 (`reviewer_2`)** MUST be two distinct human reviewers (`reviewer_1_id != reviewer_2_id`).
2. **Adjudicator (`adjudicator_id`)** MUST be distinct from both `reviewer_1` and `reviewer_2` whenever any disagreement or non-approval occurs.
3. Never enter placeholder/fictional reviewer IDs, fake timestamps, or synthetic approvals.

---

## 2. Review Checklist per Case

Reviewers inspect `datasets/reviews/m11_v1_review_template.csv` (or `.jsonl`) alongside the case definitions (`datasets/benchmark_v1/*.jsonl`) and document fixtures (`datasets/fixtures/m11_v1/*.md`):

1. **`scope_correct`**: Does every user wording cleanly warrant `persistent` vs `task` vs `turn`? Confirm no ambiguous phrasing is silently promoted to `persistent`, and verify `expected_overridden_persistent` preserves shadowed values during temporary overrides.
2. **`ground_truth_correct`**: Do `expected_effective_state` targets match `app/schemas/state.py` allowed values (`concise`, `balanced`, `detailed`, `step_by_step`, etc.), expected `clarification_needed` vs `no_op` outcomes, and expected conversational recall facts (without forcing non-6-field background facts into structured preferences)?
3. **`tools_correct`**: Are `allowed_tools` accurate and permissive of legitimate tool choices (`calculator`, `document_rag`, `direct`, `clarification`)? Verify exact calculator float answers match expressions cleanly.
4. **`evidence_correct`**: For answerable `document_rag` cases, verify the `verbatim_passage` exists verbatim inside the split fixture and actually supports `expected_answer_facts`. For `unanswerable` cases, confirm `missing_fact` is genuinely absent from the fixture and `must_abstain` is appropriate. For memory cases, verify `relevant_memory_turn_ids` reference strictly earlier turns.
5. **`category_split_ok`**: Confirm `primary_category` matches the dominant test challenge and the `scenario_family_id` stays strictly inside one split (`dev`, `validation`, or `held_out_candidate`).
6. **`duplicate_clearance`**: Inspect any `near_duplicate_warnings` emitted by `python -m app.evaluation leakage-audit`. Confirm no template leakage across splits or overlap with `dev_extraction_v1`, `dev_extraction_regression_v2`, or `dev_retrieval_corpus_v1`.

---

## 3. Decisions & Disagreement Adjudication

- Each reviewer records `decision`: `approved`, `needs_revision`, or `rejected`, plus the six boolean checks (`true`/`false`) and optional `notes`.
- **Automatic Unanimous Pass**: Only when BOTH `reviewer_1` and `reviewer_2` choose `approved` AND all six boolean checks are `true` across both reviewers does a case pass without adjudication.
- **Disagreement Trigger**: Any difference in `decision` or any boolean field—or any `needs_revision` / `rejected` review—triggers mandatory adjudication (`adjudicator_id`, `adjudicated_at`, `final_decision`, `resolved_fields`, `resolution_notes`).
- If a case requires edits to pass review, edit the dataset JSONL, regenerate `manifest.json` hashes, and record a fresh validation + review cycle (never silently overwrite a previously sealed release).

---

## 4. Documented Windows PowerShell Commands

Run all CLI commands from `d:\AURA\apps\api` (using `python -m uv run` cleanly):

```powershell
cd d:\AURA\apps\api

# 1. Validate schemas, unique IDs, state normalization, parity, future-turn checks & manifest hashes
python -m uv run python -m app.evaluation validate

# 2. Print exact case and turn counts by split and primary category
python -m uv run python -m app.evaluation summary

# 3. Verify document fixtures, verbatim passages, and memory ground-truth references
python -m uv run python -m app.evaluation validate-evidence

# 4. Run duplicate / split-leakage & legacy dev dataset overlap audit
python -m uv run python -m app.evaluation leakage-audit

# 5. Export fresh empty CSV + JSONL review templates (never populates synthetic approvals)
python -m uv run python -m app.evaluation export-review-template

# 6. Validate completed human review & adjudication submissions
python -m uv run python -m app.evaluation validate-reviews --reviews ..\..\datasets\reviews\m11_v1_review_template.jsonl

# 7. Seal release version (refuses unless dataset validation, leakage audit, and all dual reviews + adjudications pass)
python -m uv run python -m app.evaluation seal-release --release-version aura-benchmark-v1.0.0 --reviews ..\..\datasets\reviews\m11_v1_review_template.jsonl
```

> **Note (Dataset Review vs. Answer-Quality Review)**: Completing Steps 6–7 reviews and seals the **benchmark dataset cases and labels** only. Human evaluation of **model-generated experiment responses** (factuality, abstention, completeness, style adherence) is a separate per-experiment rubric review stage; an unimplemented manual import workflow leaves response quality as `Pending human review` even after a dataset release is sealed.
