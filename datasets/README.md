# AURA Evaluation Datasets

This directory stores both earlier development calibration artifacts (preserved untouched) and the Module 11 versioned research candidate dataset (`benchmark_v1/`).

## Directory Layout
- `benchmark_v1/` — Candidate benchmark dataset (`aura-benchmark-v1.0.0-candidate`, `origin="synthetic"`, `human_reviewed=false`, `review_status="pending_review"`):
  - `manifest.json` — Split/category counts and SHA-256 checksums across case files and fixtures
  - `dev.jsonl` (`30` cases / `112` turns)
  - `validation.jsonl` (`30` cases / `112` turns)
  - `held_out_candidate.jsonl` (`60` cases / `225` turns; held out from inference and prompt tuning pending human review)
- `fixtures/m11_v1/` — `9` fictional, non-sensitive Markdown fixtures split-isolated (`dev_*`, `val_*`, `ho_*`) with `fixtures_manifest.json`
- `reviews/` — Blank dual-reviewer & adjudication templates (`m11_v1_review_template.csv` and `m11_v1_review_template.jsonl`; zero synthetic approvals)
- Earlier dev artifacts (preserved unchanged): `dev_extraction_v1*`, `dev_extraction_regression_v2*`, `dev_retrieval_*`, `dev_baselines_smoke_v1/v2_results.json`.

See [docs/EVALUATION_PROTOCOL.md](../docs/EVALUATION_PROTOCOL.md) and [docs/ANNOTATION_GUIDE.md](../docs/ANNOTATION_GUIDE.md) for metric contracts and review/release CLI commands.
