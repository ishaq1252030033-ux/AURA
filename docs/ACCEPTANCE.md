# AURA Module Acceptance Criteria

This document defines concrete, observable verification checks for Modules 0 through 15. A module is considered **complete** only when all of its acceptance checks pass against real running code and recorded outputs.

---

## Module 0: Foundation
- [x] Monorepo directories exist (`apps/web`, `apps/api`, `datasets`, `infra`, `scripts`, `docs`) with clear organization and preserved existing workspace files.
- [x] Contract and engineering docs exist: `AGENTS.md`, `docs/PROJECT_SPEC.md`, `docs/API_CONTRACT.md`, `docs/VERSIONS.md`, `docs/BUILD_STATUS.md`, `docs/ACCEPTANCE.md`.
- [x] Frontend (`apps/web`) and backend (`apps/api`) dependency manifests and lockfiles (`pnpm-lock.yaml`, `uv.lock`) are present and locked install succeeds.
- [x] Frontend TypeScript strict check (`pnpm run typecheck`) and production build (`pnpm run build`) succeed with zero errors.
- [x] Backend imports cleanly and serves `GET /api/health` without requiring PostgreSQL or Ollama, returning typed JSON identifying `liveness_only: true`.
- [x] FastAPI OpenAPI documentation (`/docs`, `/openapi.json`) is accessible.
- [x] Vite dev proxy forwards `/api/health` from frontend dev server to backend API, and the setup screen renders the live connection result and handles backend-unavailable errors cleanly.

## Module 1: GUI and Application Shell
- [x] Application shell renders navigation routes for all product screens: `AURA`, `S1`, `S2`, `S3`, `S4`, `Evaluation`, `Documents`, `Settings` (with `/` redirecting to `/aura`).
- [x] Layout includes responsive sidebar navigation (`232px` desktop / drawer on narrow viewports), system badges, and truthful empty states without broken routes or horizontal overflow (`1440`, `1024`, `768`, `390`, `360` px).
- [x] AURA screen includes the split chat workspace (`760px` max message width) and resizable 3-tab User-State & Response-Plan inspector (`360px` default, `Your preferences`, `This response`, `Changes`, drawer on narrow viewports).
- [x] Strict TypeScript check, Vite production build (with dev preview excluded), backend health tests, and browser route/interaction checks pass.

## Module 2: Database and Migrations
- [x] PostgreSQL with `pgvector` extension (`pgvector/pgvector:0.8.7-pg16` via `infra/docker-compose.yml` on `127.0.0.1:5433`) starts cleanly and accepts connections.
- [x] SQLAlchemy models and Alembic initial migration (`0001_initial_schema`) cover `users`, `sessions`, `conversations`, `tasks`, `runs`, `model_calls`, `messages`, `state_items`, `state_events`, `documents`, `document_chunks`, `experiments`, `case_runs`, `memory_embeddings`, `evaluation_labels`, `jobs`, and `idempotency_records`.
- [x] Alembic initial migration applies (`alembic upgrade head`) on a fresh DB and exercises clean rollback (`alembic downgrade base` -> `upgrade head`) in a disposable test DB (`aura_test_db`).
- [x] All 9 real PostgreSQL integration tests (`tests/test_db_integration.py`) pass (cross-owner composite FKs, constraints, atomic rollback, optimistic revisions, idempotency, concurrency, `pgvector` nearest-neighbor).
- [x] Live container restart persistence check (`scripts/verify_db_persistence.py`) confirms records survive `restart postgres` without volume deletion.
- [x] `GET /api/health/ready` returns `HTTP 200` (`status: "ready"`) when PostgreSQL + `pgvector` + migrations are satisfied and `HTTP 503` during DB outage, and Settings UI displays ready/not-ready status accurately.

## Module 3: Login and Information Controls
- [x] User registration, login, logout, and authenticated `/api/auth/me` endpoints work with Argon2id hashed passwords and HttpOnly server-side cookie sessions + CSRF protection.
- [x] All user-owned tables enforce `user_id` isolation (users cannot read or mutate another user's data).
- [x] Information controls (`state_capture_enabled`, `memory_retention_enabled`, state export, preference clearing, safe conversation/account deletion) persist and govern subsequent turns.
- [x] Settings UI allows managing account session, information controls, and the fixed S4 user profile.

## Module 4: Ollama Adapter
- [x] Shared model adapter connects to server-configured `OLLAMA_BASE_URL` (`127.0.0.1:11434`) and supports `qwen2.5:1.5b` (dev, verified) and `qwen2.5:3b` (experiment, pulled & smoke-tested).
- [x] Adapter captures exact prompt tokens, completion tokens, total tokens, monotonic latency (`ms`), TTFT (`ms`), Ollama nanosecond->millisecond durations, model digest, frozen config, accounting completeness, and retry/repair counts on every `model_call` and `run`.
- [x] `GET /api/models/status`, `GET /api/health/ready`, and bounded `POST /api/models/test` (+ `/stream`) report reachability, installed/missing models, metadata, and Settings "Model connection test" diagnostics cleanly.
- [x] Automated deterministic transport/coordinator/budget tests and live `qwen2.5:1.5b` tests verify streaming UTF-8 chunking, schema-constrained JSON + bounded repair, cancellation, concurrency/queue limits, timeouts, missing/unreachable errors, and context trimming.

## Module 5: State Manager
- [x] Deterministic state resolver implements the 6 state fields (`answer_length`, `language`, `example_style`, `knowledge_level`, `current_goal`, `urgency`) and all 9 metadata fields.
- [x] Precedence unit tests verify: current explicit instructions override persistent values; newer explicit persistent values supersede older conflicts; inferred habits never overwrite explicit values; turn/task overrides preserve underlying persistent values upon expiry/completion.
- [x] Every state mutation records an immutable `state_event` row with `revision`, `change_reason`, and before/after values.

## Module 6: Preference Extraction
- [x] Versioned extraction prompt (`extract-v2.0.0`) and schema (`extract-schema-v1.2.0`) extract structured preference candidates, scopes (`turn`, `task`, `persistent`), confidence, source spans, clause-level semantic evidence, and explicit vs. inferred classification, with 3-stage traceability (`raw_model`, `validated_repaired`, `final_pipeline`).
- [x] Malformed or invalid LLM outputs trigger at most one bounded repair attempt (`<= 1` total repair call) followed by conservative deterministic rescue/fallback without crashing or corrupting state; extraction and repair token usage/latency are recorded on `runs` + `model_calls`.
- [x] Integration tests (`tests/test_extraction.py`, `tests/test_ollama_live.py`) verify temporary vs. persistent overrides, task-scoped rules, missing-context clarifications, mixed-clause & self-correction handling, concurrent edit/clear/forget/delete races, cross-conversation ordering, capture-disabled skipping, and diagnostic preview/apply isolation.
- [x] Live rendered Settings "Extraction diagnostic" browser UI verification passed via locked `playwright==1.65.3` (`e2e` extra) against Chromium across desktop (`1440x900`) and mobile (`390x844`) viewports with zero application console/page errors or horizontal overflow.

## Module 7: Retrieval and Tools
- [x] Sentence Transformers embedding service (`sentence-transformers/all-MiniLM-L6-v2` pinned to revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, CPU-only, 384d normalized) generates normalized embeddings stored in `pgvector` (`memory_embeddings` and `document_chunks`) alongside `extract-v2.0.1` (`reg-10` `12/12` on `dev_extraction_regression_v2.jsonl`).
- [x] Document ingestion via durable PostgreSQL `SKIP LOCKED` worker (`python -m app.worker`) and isolated PDF subprocess chunks uploaded `.txt`/`.md`/`.pdf` files (`chunk-v1.0.0`, `224` tokens / `32` overlap), persists `document_chunks` rows with embeddings, and supports cancellation, retry, and deletion with `storage_cleanups` retry accounting.
- [x] `calculator` tool (`apps/api/app/tools/calculator.py`, `POST /api/tools/calculator`) evaluates safe arithmetic expressions deterministically via allowlisted AST with zero `eval` and explicit error handling (`0` LLM tokens).
- [x] `document_rag` tool (`apps/api/app/tools/document_rag.py`, `POST /api/documents/search`, `POST /api/documents/ask`) retrieves top-k user-scoped chunks with page/line/section citations (`SourceViewerDialog`), prompt-injection isolation (`<DOCUMENT_EVIDENCE>`), and explicit `insufficient_evidence` handling, verified via automated tests, `scripts/eval_retrieval_dev.py`, and live desktop + mobile Playwright browser runs.

## Module 8: AURA Agent Pipeline
- [x] LangGraph workflow executes `extract → update state → retrieve → plan → act → respond → finalize` end-to-end.
- [x] Versioned planning/response prompts (`plan-v1.0.0`, `respond-v1.0.2`) produce a structured Response Plan persisted on `run`.
- [x] Token usage, latency, and `done_reason` from every LLM call (extract, plan, repair, respond) are retained on `model_calls` and summed onto the `run` record (`Message.is_truncated` persisted and displayed across reloads).
- [x] `POST /api/conversations/{id}/messages` (returns `202 Accepted` with `run_id` and persisted `user_message` for non-blocking worker execution) paired with `GET /api/runs/{id}`, `GET /api/runs/{id}/events` (SSE + `after_seq`, emitting `state_updated` post-commit), and `GET /api/conversations/{id}` returns assistant message, response plan, state diffs, retrieved items, tool calls, and run telemetry.

## Module 9: Baselines (S1–S4)
- [x] S1 (current question only), S2 (recent history, max 20 messages), S3 (retrieved conversation memory with inline indexing barrier), and S4 (fixed user profile frozen at conversation creation) share the exact same model, generation config, common task instructions (`respond-v1.0.2`), canonical `document_rag` citation validation & 4-state failure taxonomy, tool definitions (`calculator`, `document_rag`), and context/output ceilings (`num_ctx=4096`, `num_predict=512`) as AURA.
- [x] Automated boundary & RAG citation tests (`tests/test_baseline_boundaries.py`, `tests/test_rag_citations_chat.py`) inspect serialized model requests, verify canonical answer-level `cited_source_ids` across all five systems, enforce clear separation between `no_relevant_evidence_retrieved`, `evidence_insufficient_for_question`, `generation_failed`, and `citation_validation_failed`, and confirm `S1`–`S4` never mutate `state_item` or `state_event`.
- [x] All baseline turns persist `run` and `model_calls` telemetry with token usage, `done_reason`, latency, and `retrieval_result` provenance, verified via live 5-system smoke comparison (`scripts/eval_baselines_smoke.py` -> `datasets/dev_baselines_smoke_v2_results.json`), full pytest regression (`76 passed, 0 failed`), and multi-system Playwright UI checks (`PLAYWRIGHT_M9_UI_OK`).

## Module 10: Frontend Integration
- [x] Live AURA chat updates the User-State & Response-Plan panel per turn, allows inline state inspection/override/forgetting, highlights historical turn inspection with `"Return to latest"`, truthfully explains erased snapshots after `Clear saved preferences`, and displays state event history.
- [x] S1–S4 screens run live chats against their respective backend pipelines with strict system/owner URL guards, S4 frozen snapshot immutability, bounded message pagination (`"Load older messages"`), message `"Copy"`, stopped-turn `"Retry"`, and queued-worker watchdog alerts.
- [x] Documents screen supports upload progress, worker ingestion status, search/ask diagnostics, `"Cited sources"` + passage-checking disclaimer, `"View source"` (`SourceViewerDialog`), and deletion with cross-tab composer pruning.
- [x] Settings screen persists information controls, JSON export, preference clearing, permanent account deletion, S4 profile edits, and worker/model/DB readiness (`GET /api/health/ready`), verified via `scripts/verify_module10_acceptance.py` against the production `vite preview` bundle (`PLAYWRIGHT_M10_ALL_OK`, `PW_M10_LEFTOVERS=0`, WCAG AA `axe-core` 0 critical/serious violations across desktop & mobile).

## Module 11: Dataset and Metrics
- [x] Versioned candidate benchmark dataset (`datasets/benchmark_v1/`, `eval-case-v1.0.0`, `120` synthetic cases / `449` turns across `dev` `30`, `validation` `30`, and `held_out_candidate` `60`) covers all 7 primary categories across every split, paired with `9` split-isolated fictional document fixtures (`datasets/fixtures/m11_v1/`), passing schema, evidence, and zero cross-split/legacy leakage checks (`python -m app.evaluation validate|summary|validate-evidence|leakage-audit`).
- [x] Deterministic + rubric metric evaluators (`apps/api/app/evaluation/metrics.py` & `docs/EVALUATION_PROTOCOL.md`) compute dual-denominator (`all_eligible_attempted` and `conditional_completed_only`) accuracy for state/evolution/precedence, tool selection, exact calculator values, retrieval precision/recall/zero-denominator handling, citation provenance separate from factual entailment, explicit constraints (without the legacy 900-char heuristic), incomplete telemetry (`None` not `0`), and human judgment rubrics.
- [x] Non-stateful systems (`S1`–`S4`) deterministically receive `N/A` (`applicable: false, value: null`) for all internal state metrics.
- [ ] **Human Review & Release Sealing (Pending Human Action)**: Two independent reviewers must complete `datasets/reviews/m11_v1_review_template.jsonl` / `.csv` per `docs/ANNOTATION_GUIDE.md` and adjudicate any disagreements so `python -m app.evaluation seal-release` can seal the reviewed research release (currently intentionally blocked pending human review).

## Module 12: Experiment Runner
- [x] Experiment runner executes reproducible batch runs across selected systems (`aura`, `s1`–`s4`) with server-enforced mode/release gates (`development_smoke`, `validation`, `research`), frozen manifest (`dataset_version`, hashes, `prompt_bundle_version`, resolved `model_digest`, `generation_config`, `execution_seed`), pre-start/resume drift checks, runtime consumption of frozen `generation_config`, DB/trigger-enforced `CaseRun -> Run` principal-scope integrity (`0012_module12_caserun_ownership`), and isolated non-login evaluation principals.
- [x] Durable single-worker-safe `execute_experiment_step` scheduling tracks progress (`completed`/`failed`/`blocked`/`cancelled`), enforces mutual exclusion & stale-worker lease fencing, handles worker restart recovery without replaying partial state-mutating turns, honors cooperative cancellation while preserving partial cost telemetry, and stores full `run`/`model_calls`/`case_runs` records + Module 11 dual-denominator (`all_eligible_attempted` / `conditional_completed_only`) and `N/A` summaries in PostgreSQL.
- [x] Experiments are repeatable from the same configuration and report recorded database outcomes only (verified via deterministic integration tests and preserved 3-case live `qwen2.5:1.5b` smoke export `datasets/results/m12_dev_smoke_v1.json` plus post-fix `dev_conflict_013` live reproduction `datasets/results/m12_dev_conflict_013_repro_v2.json`).

## Module 13: Evaluation UI
- [x] Evaluation screen connects to real persisted `/api/evaluation/*` endpoints, triggers/starts/cancels/resumes experiments with bounded polling (`?experiment=` URL sync), and renders Recharts comparisons + accessible table alternative from recorded database runs only.
- [x] Comparison tables clearly distinguish `N/A` (baselines for structured state), `0.0%` (measured zero), `Undefined` (`0/0`), `Unknown` (missing telemetry), `Pending human review`, and `Not run`, with attempted-vs-completed denominator toggle and zero overall composite score.
- [x] Export downloads complete JSON reports and formula-safe summary CSVs including version metadata, units, numerators/denominators, missing-value states, and export scope; case/turn inspector exposes historical snapshots, evaluator-only annotations, unanswerable distinctions, and evaluation-scoped source passages.
- [x] Playwright + `axe-core` end-to-end tests on `vite preview` verify core UI flows, cross-account isolation, responsive viewports (`1440×900` down to `360×780`), and WCAG 2A/2AA compliance (`PLAYWRIGHT_M13_EVALUATION_OK`).

## Module 14: Deployment
- [x] Production multi-stage Dockerfiles (`apps/api/Dockerfile`, `apps/web/Dockerfile` pinning exact `@sha256:` registry digests), `.dockerignore`, CPU-only `uv.lock` (`torch==2.15.0+cpu`), and isolated Compose configs (`infra/docker-compose.deploy.yml`, `infra/docker-compose.https.yml`, `infra/docker-compose.portable-ollama.yml`) bring up `postgres` (`pgvector/pgvector:0.8.7-pg16@sha256:...`), one-shot `migrate` (`python -m app.db.migrate_cli`), `api`, `worker` (`python -m app.worker`), and Caddy 2 `web` cleanly with healthchecks and zero exposed internal ports.
- [x] Reverse proxy (`/api/*` without SSE buffering, SPA fallback), loopback HTTP Configuration A (`127.0.0.1:8080`, containerized AURA API/worker using host Ollama `http://host.docker.internal:11434`), and HTTPS Configuration B (`caddy:2.11.9-alpine` `:80` → `{$AURA_PUBLIC_ORIGIN}{uri}` `308` redirect preserving query strings & custom ports while ignoring untrusted `Host`, HSTS, `Secure` cookies, `AURA_ENV=production` guard) verified end-to-end via strict Python CA (`caddy_root.crt`), Playwright Chromium SPKI allowlist, restart persistence, and worker recovery (`M14_DEPLOY_VERIFY_OK`, `M14_CORRECTIONS_VERIFY_OK`).
- [x] Deployment runbook (`docs/DEPLOYMENT.md`), explicit `scripts/bootstrap_deploy.ps1`, quiesced checksummed `scripts/backup_deploy.ps1` + isolated `scripts/restore_deploy.ps1` verification (`aura_verify_restore`), lazy-split SPA bundle (`1,077.57 kB` → `490.24 kB` entry), and GitHub Actions CI workflow (`.github/workflows/ci.yml`) verified against `96 passed, 4 skipped` backend tests (`aura_test_db`, including `8/8` `test_module14_deployment.py`), `alembic check`, and OpenAPI/TypeScript contract parity (with live containerized Ollama pull/execution explicitly recorded as unverified/blocked on this host's `C:` disk space).

## Module 15: Final Acceptance and Research Deliverables
- [x] End-to-end verification suite (pytest `98 passed, 4 skipped`, OpenAPI/TS contracts, Vite production build, and live containerized Playwright E2E `M15_E2E_ALL_OK`) passes across application functionality, ablations, blinded answer-review workflow, and supported local deployment (host Ollama).
- [x] Final deliverables, user/handover/demo documentation, architecture diagram, presentation outline, and clean SHA-256 release manifest (`docs/FINAL_ACCEPTANCE.md`, `docs/RELEASE_MANIFEST.json`) completed honestly without fabricated metrics.
- [ ] **Research Execution & Human Review (Pending Human Action)**: Recorded held-out `qwen2.5:3b` benchmark experiments (`AURA`, `S1`–`S4`, and 3 ablations) plus blinded human answer-quality review require independent dual human dataset review and `seal-release` first.
- [ ] **Optional Scope / Unverified Host Config**: Portable containerized Ollama pull/inference remains unverified due to host `C:` disk space/I/O limits; public domain hosting was not performed (out of scope).
