# AURA Technical Handover

**Project Root**: `d:\AURA`  
**Current Schema Migration**: `0013_module15_ablation_variants` (`down_revision = 0012_module12_caserun_ownership`)  
**Repository VCS Note**: `d:\AURA` is currently not initialized as a Git repository (`git_available: false`); releases rely on explicit SHA-256 checksums recorded in manifests and release artifacts.

---

## 1. Environment & Service Topology

| Component | Configuration / Location | Verification Notes |
|---|---|---|
| Frontend (`apps/web`) | React 19 + TypeScript (strict) + Vite 8 + Tailwind v4 + TanStack Query + Recharts | TypeScript generated from `docs/openapi.json` via `pnpm run check:contract`; zero preview fixtures in production build |
| Backend API (`apps/api`) | FastAPI + Pydantic v2 + SQLAlchemy + Alembic + LangGraph (`uvicorn app.main:app`) | Python 3.13.1 via `python -m uv` (`uv.lock` pinned) |
| Durable Worker | `python -m app.worker.document_worker` | Postgres lease/heartbeat fencing (`worker_heartbeats`, `jobs`), handles chat, RAG indexing, cleanup, and experiment execution |
| Database (`infra/.env`) | PostgreSQL 16 + `pgvector` (`0.8.7-pg16`) on `127.0.0.1:5433` (`aura_db` dev, `aura_test_db` disposable pytest DB) | Host PostgreSQL on port `5432` untouched |
| Model Runtime (Supported) | Local host Ollama (`127.0.0.1:11434`, container gateway via `host.docker.internal:11434`) | `qwen2.5:1.5b` (`65ec0654...`) dev default; `qwen2.5:3b` (`357c53fb...`) primary research config |
| Model Runtime (Optional Portable) | `infra/docker-compose.deploy.yml` `--profile portable-ollama` (`ollama/ollama:0.40.21`) | Config & digest pin validated; live containerized pull/inference **unverified** due to `C:` free-space/disk I/O limits |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` (rev `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`) | CPU runtime (`torch==2.15.0+cpu`), 384 dims, L2-normalized cosine similarity, `chunk-v1.0.0` |

---

## 2. Canonical Architectural Boundaries

1. **Ownership & Erasure (`apps/api/app/services/`)**:
   - All routes enforce `ownership.py` checks; evaluation principals (`__eval_*`) use `is_evaluation_principal=True` and cannot authenticate as web users.
   - `clear_saved_preferences` hard-deletes `StateItem`, `StateEvent`, `StateKeyBarrier`, `MemoryEmbedding`, scrubs `Run` / `RunEvent` snapshots, cancels pending extraction jobs, and increments `User.memory_generation` so old transcripts cannot recreate cleared preferences.
   - `delete_account_permanently` cascades across `EvaluationLabel`, `CaseRun`, evaluation principals, documents, storage cleanup queues, runs, sessions, and `User`.
2. **AURA vs. Baselines & Ablations (`apps/api/app/agent/graph.py`, `apps/api/app/baselines/`, `apps/api/app/evaluation/ablations.py`)**:
   - **S1–S4** share identical model configuration, prompt formatting, tools, and output ceilings, while isolating memory (`S1` question only, `S2` up to 20 messages, `S3` vector memory, `S4` creation-time frozen profile) and NEVER reading/writing `state_items` or `state_events`.
   - **Module 15 Ablations** (`ablation-specs-v1.0.0`):
     - `aura_no_update`: keeps seeded state/planning/tools/memory; disables dynamic extraction and state writes.
     - `aura_no_conflict_resolution`: keeps extraction, barriers, ownership, and planning; replaces precedence stacking with flat last-write-wins (`conflict_resolution_mode="flat_last_write_wins"`).
     - `aura_no_state_planning`: keeps extraction, precedence updates, and response-stage state adherence; withholds structured `effective_state_snapshot` and `extraction_result` from `plan_node`.
3. **Human Answer-Review Pipeline (`apps/api/app/evaluation/answer_review.py`)**:
   - Separate from dataset case-release review (`review.py`).
   - Uses `opaque_response_id`, deterministic experiment-seeded row shuffle, `response_content_sha256`, and `manifest_config_hash` to enforce system-label blinding and detect stale/drifted reviews.
   - Enforces independent adjudicators (`ADJUDICATOR_NOT_INDEPENDENT`), formula-safe CSV export (`sanitize_csv_cell`), bounded uploads (`10 MiB` / `10,000` rows), immutable revision logs in `EvaluationLabel`, and opt-in gating (`allow_synthetic_test`) for synthetic QA judgments.

---

## 3. Operational Commands

### Backend Development & Tests
```powershell
cd d:\AURA\apps\api
python -m uv sync --frozen
python -m uv run --no-sync alembic upgrade head
python -m uv run --no-sync alembic check
python -m uv run --no-sync pytest -v   # requires AURA_TEST_DATABASE_URL pointing to aura_test_db
```

### API Contract & Frontend Verification
```powershell
cd d:\AURA\apps\api
python -m uv run --no-sync python d:\AURA\scripts\export_openapi.py --check
cd d:\AURA\apps\web
pnpm run check:contract
pnpm run typecheck
pnpm run build
```

### Containerized Local Deployment (`infra/docker-compose.deploy.yml`)
- **Bootstrap & Provision**: `.\scripts\bootstrap_deploy.ps1` (initializes `infra/.env.deploy` secrets without printing them, verifies pinned embedding snapshot and host Ollama models).
- **Migrate & Start**: `docker compose -p aura-deploy --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml up -d` (runs one-shot `migrate` before `api` and `worker`).
- **Backup & Restore**: `.\scripts\backup_deploy.ps1` and `.\scripts\restore_deploy.ps1` (verified restore on an isolated stack; always back up before upgrading).

### Research CLI Commands (`python -m app.evaluation.cli`)
- Dataset validation & sealing: `validate`, `summary`, `validate-evidence`, `leakage-audit`, `export-review-template`, `validate-reviews`, `seal-release`
- Experiment execution: `run-experiment`, `experiment-status`, `cancel-experiment`, `resume-experiment`, `export-experiment`
- Generated-answer review: `export-answer-review-packet`, `import-answer-reviews`, `answer-review-status`

---

## 4. Research Handoff Checklist (Human Action Required Before Publication)

All application and evaluation tooling is complete and locally verified. Execute these **8 research steps** before running final experiments or reporting findings:
1. **Export Candidate Dataset Review Packet**: Run `export-review-template` for the 120 synthetic candidate cases (449 turns across `dev` / `validation` / `held_out_candidate`).
2. **Conduct Independent Dual Human Dataset Review**: Assign two independent human annotators to validate case instructions, expected state transitions, tool labels, and document evidence across all 120 cases (never auto-approve candidate labels).
3. **Adjudicate Dataset Disagreements**: Resolve disagreements cleanly through a third independent adjudicator and run `validate-reviews`.
4. **Seal Reviewed Dataset Release**: Run `seal-release` to freeze hashes and unlock `validation` and `held_out` research execution gates.
5. **Run Validation & Primary Held-Out + Ablation Experiments**: Execute `validation` (configuration verification with frozen `qwen2.5:3b`) followed by `research` runs covering `AURA`, `S1–S4`, and the three ablation variants (`aura_no_update`, `aura_no_conflict_resolution`, `aura_no_state_planning`).
6. **Export Blinded Answer-Review Packets**: Run `export-answer-review-packet` (omitting system labels and retaining the owner mapping separately) on experiment outputs.
7. **Complete Independent Dual Human Answer Scoring & Adjudication**: Have two human reviewers score generated responses against `answer-rubric-v1.0.0`, resolve disagreements via an independent adjudicator, and import results via `import-answer-reviews` (without synthetic flags).
8. **Populate Final Empirical Tables & Archive Verified Bundle**: Replace pending placeholders in `docs/PROJECT_REPORT_DRAFT.md`, `docs/PAPER_DRAFT.md`, and `docs/PRESENTATION_OUTLINE.md` with observed research numbers and archive the final release bundle.
