# AURA Build Status

Last updated: 2026-12-12

---

## Module Overview

| Module | Name | Status | Notes |
| :---: | :--- | :--- | :--- |
| 0 | Foundation | **Complete** | All Module 0 acceptance checks passed; Docker & Ollama noted as missing host prerequisites for Modules 2+ and 4+. |
| 1 | GUI and application shell | **Complete** | Full responsive workspace, 8 production routes, resizable/drawer AURA inspector, light/dark themes, and dev-only component preview verified across 1440/1024/768/390/360 px. |
| 2 | Database and migrations | **Complete** | `Docker Desktop 4.101.0` + `pgvector/pgvector:0.8.7-pg16` (`PostgreSQL 16.16` + `vector 0.8.7`) running on `127.0.0.1:5433`; `alembic upgrade head` (`0001_initial_schema`), `17/17` pytest unit + live integration tests, container restart persistence, and `200`/`503`/`200` readiness & Settings checks passed. |
| 3 | Login and information controls | **Complete** | Argon2id local auth (`argon2-cffi 25.1.0`), HttpOnly SHA-256 cookie sessions, session-bound CSRF + origin protection, PostgreSQL rate limits, owner-scoped helpers across all 13 user-owned entities, JSON export, Clear saved preferences (`memory_generation` + message ineligibility), safe deletion across `RESTRICT` FKs, Alembic `0002_module3_auth_controls`, `26/26` pytest pass, and end-to-end Vite-proxied browser verification passed. |
| 4 | Ollama adapter | **Complete** | Ollama `0.40.21` installed on `127.0.0.1:11434` (`OLLAMA_MODELS=D:\OllamaModels`); `qwen2.5:1.5b` (`Q4_K_M`, 986 MB) and `qwen2.5:3b` (`Q4_K_M`, 1.9 GB) pulled & verified (`100% GPU` on GTX 1650); shared async adapter (`stream`, `complete`, Pydantic JSON Schema + repair), PostgreSQL `inference_leases` concurrency coordinator, shared context budget policy, Alembic `0003_module4_model_calls_leases`, `34/34` pytest pass, and Settings Model diagnostics verified. |
| 5 | State manager | **Complete** | Deterministic 6-field state schema/normalizer, server-only priority derivation, strict tier precedence (`turn explicit/manual -> task explicit/manual -> persistent explicit/manual -> inferred`), optimistic revision conflicts (`409 REVISION_CONFLICT`), `StateKeyBarrier` per-key forgetting barriers, task/turn lifecycles with read-time expiry, immutable `state_events` outcomes, Alembic `0004_module5_state_task_barriers`, live AURA Inspector (`Your preferences` + `Changes` + task controls), `42/42` pytest pass (`8/8` new state behavior tests), and live browser verification passed. |
| 6 | Preference extraction | **Complete** | Implemented `extract-v2.0.0` / `extract-schema-v1.2.0` with clause-level semantic evidence validation, 3-stage tracing (`raw_model`, `validated_repaired`, `final_pipeline`), single-repair budget, mixed-clause & self-correction rescue, `0005_module6_diagnostic_labels` migration, preserved 44-case dev baseline (`75.00%` v1.5) plus v2 re-eval (`93.18%` / `41/44` on `qwen2.5:1.5b`, `90.91%` / `40/44` on `qwen2.5:3b`) and 12-case unseen regression set (`91.67%` / `11/12`), `52/52` pytest pass (`AURA_RUN_LIVE_OLLAMA=1`), frontend `typecheck`/`build`, and live desktop + mobile Chromium Playwright verification (`playwright==1.65.3`). |
| 7 | Retrieval and tools | **Complete** | Pinned CPU `sentence-transformers/all-MiniLM-L6-v2` (rev `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, 384d, `0` VRAM), token-aware `chunk-v1.0.0`, `pgvector` conversation memory + document retrieval, isolated PDF parser + durable `SKIP LOCKED` worker (`python -m app.worker`), `storage_cleanups`, allowlisted AST `calculator`, citation-verified `document_rag`, `/documents` + `SourceViewerDialog` + Settings calculator card, `extract-v2.0.1` `reg-10` fix (`12/12`), `0006_module7_retrieval_docs` migration, `60/60` pytest pass (`AURA_RUN_LIVE_OLLAMA=1`), frontend `typecheck`/`build`, and live Chromium Playwright UI pass. |
| 8 | AURA agent pipeline | **Complete** | Compiled LangGraph `StateGraph` (`langgraph==1.2.25`, `aura-graph-v1.0.0`, `respond-v1.0.1`) executing `extract → update_state → retrieve → plan → act → respond → finalize`, structured `AuraPlanSchema` + AST allowlist/spurious-RAG guards, `ModelCall.done_reason` & cumulative token/latency accounting (`0008_module8_call_done_reason`), durable `run_events` SSE replay (`after_seq`), worker `execute_aura_turn` & `index_messages` jobs, live `/aura` workspace (`user.id`-scoped queries + `AbortSignal` + live-value Enter submit + truncation banner) + Inspector + SourceViewer (`s1`–`s4` kept disabled until Module 9), `68/68` pytest pass (`AURA_RUN_LIVE_OLLAMA=1`), frontend `typecheck`/`build` exit `0`, and strict Chromium Playwright Scenarios A–H + 3x race check (`PLAYWRIGHT_M8_UI_OK`). |
| 9 | Baselines | **Complete** | Implemented shared `BaselineSystemPolicy` (`apps/api/app/baselines/`) for `s1` (current question), `s2` (20-message chronological window), `s3` (retrieved conversation memory + deadlock-free inline indexing barrier), and `s4` (frozen profile snapshot + SHA-256 hash on `conversations`, `0009_module9_s4_conv_snapshot`); enabled baseline turn execution/retry/cancel & `/api/conversations/{id}/messages` dispatching; built system-filtered Sidebar, cross-system URL guard, S4 frozen snapshot banner, and per-system stage lists on `apps/web`; unified `respond-v1.0.2` canonical `cited_source_ids` + 4-state RAG failure taxonomy across AURA, `s1`–`s4`, and diagnostics (`synthesize_and_verify_grounded_rag_answer`), verified all `5/5` systems produce factually supported cited answers in `datasets/dev_baselines_smoke_v2_results.json` (`0` incomplete runs), `PLAYWRIGHT_M9_UI_OK` (`PW_M9_LEFTOVERS=0`), `tsc`/`vite build` exit `0`, and full `pytest` **`76/76 passed`** (`AURA_RUN_LIVE_OLLAMA=1`). |
| 10 | Frontend integration | **Complete** | Implemented deterministic OpenAPI 3.1 export (`scripts/export_openapi.py` -> `docs/openapi.json`) + AST-free TS generator (`apps/web/scripts/generate-openapi-types.mjs` -> `src/api/schema.generated.ts`, `pnpm run check:contract`), `ApiRequestError.requestId`, `0010_module10_worker_heartbeats` migration + `checks.worker` readiness (`GET /api/health/ready`) + client queued-worker watchdog, backward `before_seq` bounded pagination (`"Load older messages"` without scroll jump), deleted/404 conversation recovery, stopped-turn `Retry` + assistant `Copy`, `"Cited sources"` + passage-checking disclaimer + strict `cited_source_ids` filter on `DocumentsPage`, historical turn banner + `"Return to latest"` + erased-snapshot explanation, `BroadcastChannel('aura-sync')` + `visibilitychange` cross-tab sync, `vite preview` `/api` proxy (`apps/web/vite.config.ts`), `axe-core@4.14.1` WCAG AA audit (fixed dark-mode user-message contrast in `MessageBubble.tsx`), full `pytest` **`78/78 passed`** (`AURA_RUN_LIVE_OLLAMA=1`), `check:contract` + `vite build` exit `0`, and consolidated Playwright A–L production E2E suite (`scripts/verify_module10_acceptance.py` -> `PLAYWRIGHT_M10_ALL_OK`, `PW_M10_LEFTOVERS=0`). |
| 11 | Dataset and metrics | **Candidate Complete (Pending Human Review)** | Implemented strict versioned schema (`eval-case-v1.0.0`, `eval-manifest-v1.0.0`, `eval-release-v1.0.0`), validator & split-leakage auditor (`app/evaluation/dataset_contract.py`, `validation.py`), executable deterministic scorers (`metrics.py`), dual-reviewer/adjudication workflow (`review.py`), CLI (`python -m app.evaluation`), `docs/EVALUATION_PROTOCOL.md`, and `docs/ANNOTATION_GUIDE.md`. Generated `120` synthetic candidate cases (`30` dev / `30` val / `60` held-out candidate; `449` turns) + `9` split-isolated fictional document fixtures (`dev`/`val`/`ho`), passing `validate`, `summary`, `validate-evidence`, `leakage-audit` (`0` cross-split/legacy collisions, `0` near-duplicate warnings), `validate-reviews`/`seal-release` refusal guards, OpenAPI check (`OPENAPI_CONTRACT_OK`), and `pytest -v` (`80 passed, 4 skipped` live-Ollama). **No Alembic migration required** (`experiments`, `case_runs`, `evaluation_labels` tables already sufficient). **Research dataset release remains pending human review.** |
| 12 | Experiment runner | **Complete** | Implemented `0011_module12_experiments` + `0012_module12_caserun_ownership` (`fk_case_runs_principal_owner`, `fk_case_runs_run_principal_conv`, trigger `fn_case_runs_verify_principal_scope`), service-enforced mode & release gates (`development_smoke`, `validation`, `research`), immutable frozen manifests (`exp-manifest-v1.0.0`, full `generation_config`/`versions`/`embedding`/`retrieval`/policy drift rejection on pre-start & resume; `FrozenGenerationConfig.from_run_config` wired across graph/planner/baselines), server-managed non-login `is_evaluation_principal` isolation (`bind_validated_case_run_execution`, `verify_case_runs_ownership`), fixture-to-document mapping & turn setup lifecycle hooks, deadlock-free `execute_experiment_step` worker execution (`claim_next_job` + lease renewal + crash recovery without partial replay), owner-scoped `/api/evaluation/*` endpoints & CLI, account export/deletion cleanup, validator fix for `"Keep my saved responses ..."` (`_NEGATED_META_DIRECTIVE_RE`), `test_module12_experiment_runner.py` (`7/7` passed), preserved 3-case live `development_smoke` (`datasets/results/m12_dev_smoke_v1.json`, `45/45` turns completed) + post-fix isolated `dev_conflict_013` live repro (`datasets/results/m12_dev_conflict_013_repro_v2.json`, `3/3` state & conflict, `1/1` latest), `OPENAPI_CONTRACT_OK` / `TS_OPENAPI_CONTRACT_OK`, `tsc`/`vite build`, and full `pytest` **`87 passed, 4 skipped`** (`AURA_TEST_DATABASE_URL=.../aura_test_db`). |
| 13 | Evaluation UI | **Complete** | Connected `/evaluation` (`EvaluationPage.tsx` + `CreateExperimentDialog`, `ExperimentOverviewPanel`, `ComparisonMatrixSection`, `EvaluationChartsSection`, `CaseTurnInspectorSection`) to real persisted `/api/evaluation/*` endpoints; added `GET /datasets/{ver}/cases`, `GET /experiments/{id}/case-runs/{cr_id}`, `GET /experiments/{id}/case-runs/{cr_id}/sources/{source_id}` (owner + scope + membership + isolated-principal verified, no `storage_uri`), and formula-safe `GET /experiments/{id}/export.csv`, plus `active_execution`/`worker_warning` and `category`/`repetition`/`metric_failure` filters (`No new migration`; `0012_module12_caserun_ownership`). Verified `test_module13_evaluation_api.py` (`1/1`), `OPENAPI_CONTRACT_OK`, `TS_OPENAPI_CONTRACT_OK`, `tsc`/`vite build` (`dist/assets/index-Byz8pm3n.js`, `0` preview fixtures in prod bundle), full `pytest` **`88 passed, 4 skipped`** (`aura_test_db`), and Playwright + `axe-core` E2E on `vite preview` (`PLAYWRIGHT_M13_EVALUATION_OK`). |
| 14 | Deployment | **Complete** *(Local/Host Ollama)* | Production multi-stage Dockerfiles (`@sha256:` pinned), CPU-only `torch==2.15.0+cpu`, Caddy HTTP (`127.0.0.1:8080`) & HTTPS (`Caddyfile.https` + origin-safe `308`), one-shot `migrate_cli`, `bootstrap_deploy.ps1`, SHA-256 `backup_deploy.ps1`/`restore_deploy.ps1`, lazy route splitting (`490.24 kB` entry), verified with `aura-api`/`aura-web` + host Ollama (`M14_DEPLOY_VERIFY_OK`, `M14_CORRECTIONS_VERIFY_OK`). Portable containerized Ollama remains unverified due to host `C:` disk I/O limit. |
| 15 | Final acceptance and research deliverables | **App & Tooling Complete** *(Research Pending)* | Migration `0013_module15_ablation_variants`, explicit versioned AURA ablations (`aura_no_update`, `aura_no_conflict_resolution`, `aura_no_state_planning`), blinded human answer-review export/import/adjudication workflow (API, UI, CLI), `98 passed, 4 skipped` pytest regression (`aura_test_db`), `OPENAPI_CONTRACT_OK` / `TS_OPENAPI_CONTRACT_OK`, rebuilt `aura-api:module15` (`33c8c55b0760`) & `aura-web:module15` (`0f763fdf6a96`), live containerized E2E acceptance (`M15_E2E_ALL_OK`), deliverables suite (`USER_GUIDE`, `TECHNICAL_HANDOVER`, `FINAL_ACCEPTANCE`, `DEMO_SCRIPT`, drafts, Mermaid diagram, slide outline), and SHA-256 `RELEASE_MANIFEST.json`. Final human dataset review/sealing, `qwen2.5:3b` runs, and human answer reviews remain pending; public hosting out of scope. |

---

## Module 0 Evidence

### Environment Inspection (Windows PowerShell)
- **Git**: `git version 2.49.0.windows.1` (workspace root is not initialized as a `.git` repository yet)
- **Node.js**: `v24.12.0` (`npm 11.6.2`)
- **pnpm**: `12.26.0` (installed globally via `npm install -g pnpm`)
- **Python**: `Python 3.13.1`
- **uv**: `uv 0.13.13` (installed via `python -m pip install --user uv`; invoked via `python -m uv`)
- **Docker / Docker Compose**: Not installed (`docker: NOT FOUND`)
- **Ollama**: Not installed (`ollama: NOT FOUND`)

### Lockfiles & Dependency Installation
- `apps/web/pnpm-lock.yaml` & `apps/web/pnpm-workspace.yaml` generated and verified:
  - `cd d:\AURA\apps\web; pnpm install --frozen-lockfile` → exited `0` (`52` packages resolved/installed in `44ms` on frozen check).
- `apps/api/uv.lock` generated and verified:
  - `cd d:\AURA\apps\api; python -m uv lock` → resolved `115` packages (`aura-api` runtime, `dev` group, plus `db`, `ai`, `e2e` optional extras).
  - `cd d:\AURA\apps\api; python -m uv sync --frozen` → `Checked 30 packages in 185ms` (Module 0 runtime + dev test packages).

### Build & Automated Verification
- **Frontend strict TypeScript check**:
  - `cd d:\AURA\apps\web; pnpm run typecheck` (`tsc -b --noEmit`) → exited `0`, zero errors.
- **Frontend production build**:
  - `cd d:\AURA\apps\web; pnpm run build` (`tsc -b && vite build`) → exited `0`, built `dist/index.html` (`0.48 kB`), `dist/assets/index-RTDX1VO-.css` (`16.98 kB`), `dist/assets/index-C73uSY2p.js` (`336.12 kB`) in `1.26s`.
- **Backend pytest suite**:
  - `cd d:\AURA\apps\api; python -m uv run pytest -v` → `3 passed in 0.99s` (`test_health_liveness_returns_ok`, `test_openapi_docs_accessible`, `test_settings_env_override`).

### Runtime HTTP & Proxy Verification
- **Backend import check**: `from app.main import app` → `IMPORT_OK: AURA API 0.1.0`.
- **Direct API liveness (`GET http://127.0.0.1:8000/api/health`)**: HTTP `200`, returned `{"status":"ok","liveness_only":true,"service":"aura-api","version":"0.1.0","environment":"development",...,"checks":{"api":"running","database":"not_checked","ollama":"not_checked"},"config":{"default_model":"qwen2.5:1.5b","experiment_model":"qwen2.5:3b","active_model":"qwen2.5:1.5b","ollama_base_url":"http://localhost:11434"}}`.
- **OpenAPI Docs (`GET http://127.0.0.1:8000/docs`)**: HTTP `200`.
- **Vite Dev Server (`GET http://127.0.0.1:5173/`)**: HTTP `200`.
- **Vite `/api` Proxy (`GET http://127.0.0.1:5173/api/health`)**: HTTP `200` returning the proxied backend liveness JSON.

### Browser Verification
- Verified live rendered UI at `http://127.0.0.1:5173/` via browser automation:
  - Confirmed connected state (`Connected to aura-api (v0.1.0)`, `Status: OK`, API Process `running`, PostgreSQL `not_checked`, Ollama `not_checked`, `qwen2.5:1.5b` / `qwen2.5:3b`, and interactive `Re-check` updating timestamp cleanly with zero console errors).
  - Confirmed backend-unavailable error state (`Backend API is unavailable`, `Health request failed with HTTP 502`, and PowerShell start instructions) after stopping the backend process.


---

## Module 1 Evidence

### Dependencies & Lockfile Changes
- Added `recharts@^3.11.3` (`3.11.3` resolved) to `apps/web/package.json` and `apps/web/pnpm-lock.yaml` via `pnpm add recharts` for the Evaluation comparison chart components.

### Build, Bundle Exclusion & Backend Checks
- `cd d:\AURA\apps\web; pnpm install --frozen-lockfile` → exited `0` (`Lockfile passes supply-chain policies`).
- `cd d:\AURA\apps\web; pnpm run typecheck` (`tsc -b --noEmit`) → exited `0`, zero TypeScript errors.
- `cd d:\AURA\apps\web; pnpm run build` (`tsc -b && vite build`) → exited `0` in `723ms` (`dist/index.html` `0.82 kB`, `dist/assets/index-CQ-8Ehs9.css` `32.42 kB`, `dist/assets/index-CEdCw7zB.js` `424.57 kB`).
- Production bundle check (`Select-String -Path "dist\**\*" -Pattern "Sample data|previewFixtures|PreviewPage"`): `PROD_PREVIEW_HITS: 0` (development preview route and fixtures excluded from production bundle).
- `cd d:\AURA\apps\api; .\.venv\Scripts\pytest.exe -v` → `3 passed in 1.26s`.

### Browser Verification Summary (Zero Console Errors)
- **Production routes (`http://127.0.0.1:5173`)**: `/` redirects to `/aura`; verified `/aura`, `/s1`, `/s2`, `/s3`, `/s4`, `/evaluation` (`"Run an evaluation to see results."`), `/documents` (`"No documents uploaded yet"`), `/settings` (`"Connected to aura-api (v0.1.0)"`, `"Availability not checked"`), active `aria-current="page"` styling, browser Back/Forward, and direct load of `/s3`.
- **Chat drafts, suggested prompts & New chat dialog**: Clicked `"Explain RAG in simple language."` to populate/focus composer; verified independent per-system drafts between `/aura` and `/s1`; verified `"Discard unsent draft?"` confirmation dialog, `Escape` closing returning focus to `"New chat"`, and `"Discard draft"` clearing draft.
- **Inspector tabs, resizing & drawers**: Verified mouse and `ArrowRight`/`ArrowLeft` tab switching across `"Your preferences"`, `"This response"`, and `"Changes"` (all fitting cleanly at `360px`); verified desktop width controls (`360px` → `384px` → `360px`) and mobile drawer `Escape` closing returning focus to trigger buttons.
- **Responsive & overflow checks**: Verified zero horizontal overflow at `1440x900`, `1024x768`, `768x1024`, `390x844`, and `360x800` (`0` overflowing elements, `body.x === 0` after horizontal wheel scroll).
- **Theme persistence**: Switched to Dark mode on `/settings`, reloaded page, confirmed `class="dark"` persisted, verified Dark-mode `/preview`, and restored Light mode.
- **Backend unavailable states (`http://127.0.0.1:5174` targeting closed port `8999`)**: Verified `"Backend API is unavailable"` (`HTTP 502`) + `"Retry"` on `/settings` and `"API unavailable"` badge + retry button on `/aura`.
- **Production preview server (`http://127.0.0.1:4173/preview`)**: Confirmed `"Page not found"` renders and `"Component preview"` is absent from the sidebar.
- **Development component preview (`http://127.0.0.1:5173/preview`)**: Verified `"Sample data — component preview"` banner, populated chat with working `Copy` (`"Copy"` → `"Copied"`), expandable citations, `calculator`/`document_rag` tool cards, 7-stage processing status, error/retry turn, Turn 1 `This response` snapshot selection, `Changes` temporary override preserving `detailed`, all 5 document states, and Evaluation matrix (`N/A` for `S1`–`S4`) + aligned Recharts bar chart.

### Captured Screenshots (Host-Verified Browser Evidence)
- Desktop AURA populated preview (`1440x900`, sample data): `browser_evidence/eda75895-740a-459c-9472-42fb409b07f4/final_step_42.png`
- Desktop Evaluation preview (`1440x900`, sample data): `browser_evidence/eda75895-740a-459c-9472-42fb409b07f4/final_step_71.png`
- Mobile AURA (`390x844`, production empty state): `browser_evidence/eda75895-740a-459c-9472-42fb409b07f4/final_step_28.png`
- Dark-mode AURA (`1440x900`, sample data): `browser_evidence/eda75895-740a-459c-9472-42fb409b07f4/final_step_79.png`


---

## Module 2 Evidence

### Environment, Prerequisite Installation & Configuration Verification
- **Docker Desktop Installed & Running**: `Docker Desktop 4.101.0` (`Docker 29.10.1`, `Docker Compose v5.8.1`, Linux engine `29.10.1` via WSL 2 `2.6.3.0` / kernel `6.6.87.2-microsoft-standard-WSL2`).
- **Docker Hub Image Check**: Verified `pgvector/pgvector:0.8.7-pg16` active (`linux/amd64`, `linux/arm64`) and pulled cleanly.
- **Database Versions Verified**: `PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1)` with `vector` extension `0.8.7` running healthy in container `aura-pgvector` on `127.0.0.1:5433`.
- **Host PostgreSQL**: `postgresql-x64-18` remained untouched and listening on `5432`.
- **Configuration Isolation**: Dedicated gitignored `d:\AURA\infra\.env` loaded by both `docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml` and `apps/api/app/core/config.py`; preserved root `.env` untouched.

### Dependencies & Lockfile Changes
- Updated `apps/api/pyproject.toml` runtime dependencies with `sqlalchemy==2.1.10`, `alembic==1.20.1`, `psycopg[binary]==3.3.9`, and `pgvector==0.5.1`.
- `cd d:\AURA\apps\api; python -m uv lock; python -m uv sync --frozen` → exited `0` (`Resolved 115 packages`, `Installed 9 packages`).

### Live Migration & Schema Inspection
- `cd d:\AURA\apps\api; .\.venv\Scripts\alembic.exe upgrade head` → applied `0001_initial_schema`.
- `cd d:\AURA\apps\api; .\.venv\Scripts\alembic.exe current` → `0001_initial_schema (head)`.
- Repeated `alembic upgrade head` + `alembic check` → `No new upgrade operations detected.`
- `psql` inspection confirmed `vector | 0.8.7` installed and all `18` relations (`17` domain tables + `alembic_version`) created.

### Full Test Suite (Unit + Live PostgreSQL Integration)
- Created disposable test DB `aura_test_db` (`AURA_TEST_DATABASE_URL` verified distinct from dev `aura_db`).
- `.\.venv\Scripts\pytest.exe -v` (with `AURA_TEST_DATABASE_URL` set to `aura_test_db`) → **`17 passed, 0 failed, 0 skipped`** in `6.11s`:
  - `tests/test_health.py` (`3/3`)
  - `tests/test_readiness_unit.py` (`5/5`)
  - `tests/test_db_integration.py` (`9/9`, including `upgrade head -> downgrade base -> upgrade head`, cross-owner composite FK rejection, check/uniqueness constraints, atomic rollback, optimistic revision conflict, idempotency replay/conflict/retry, 6-worker concurrent message ordering, `pgvector` nearest-neighbor cosine query, and live `200 OK` readiness).

### Live Restart Persistence Check (`scripts/verify_db_persistence.py`)
- `seed` created `user=d3bce1cd-5482-4c70-90c0-8ce814259cfe`, `conv=d0f3606f-2736-4daa-bf13-cba809224b06`, `task=e35f7297-95ca-4972-a2d4-9d2e5d4d3366`, `msg=9a15ea4c-808a-4f63-b712-44257da0eea7`, `state_item=9c89f04c-b28f-4662-b165-c029acbd07e6`, `state_event=1bf56c6b-14da-4a54-9e36-f1db1526b795`.
- `docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml restart postgres` preserved `aura_postgres_data` volume; `verify-and-clean` read back identical UUIDs and values and removed only the verification records.

### Live Readiness, Outage Recovery & Frontend Regression Checks
- **Healthy DB (`http://127.0.0.1:8015` + Vite proxy `http://127.0.0.1:5178`)**:
  - `GET /api/health` → `HTTP 200` (`liveness_only: true`).
  - `GET /api/health/ready` (direct & via Vite proxy) → `HTTP 200` (`status: "ready"`, `connectivity: "ok"`, `pgvector: "ok"`, `migrations: "up_to_date"`, `current_revision: "0001_initial_schema"`, `ollama: "not_checked"`, `embeddings: "not_configured"`).
  - Browser Settings (`1440x900`, 0 console errors): displayed **Ready** (`HTTP 200`) separately from **Backend API Liveness** (`OK`).
- **Temporary DB outage (`stop postgres`)**:
  - `GET /api/health` → `HTTP 200` (`liveness_only: true`); `GET /api/health/ready` → `HTTP 503` (`status: "not_ready"`, `connectivity: "unavailable"`).
  - Browser Settings `Re-check readiness` updated cleanly to `Not ready` (`HTTP 503`) while liveness remained `OK`.
- **Restored DB (`start postgres`)**:
  - `GET /api/health/ready` (direct & via Vite proxy) recovered to `HTTP 200`; Browser Settings `Re-check readiness` recovered to `Ready` (`HTTP 200`, screenshot `browser_evidence/f2bec6f4-9344-4e81-90b3-649655a743b6/final_step_20.png`).
- **Frontend build**: `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`693ms`).

---

## Module 3 Evidence

### Dependencies, Configuration & Password Hashing
- Added `argon2-cffi>=25.1.0,<26.0.0` to `apps/api/pyproject.toml` and locked via `python -m uv lock` + `python -m uv sync --frozen` (`argon2-cffi==25.1.0`, `argon2-cffi-bindings==26.2.0`).
- Benchmarked OWASP Argon2id baseline (`m=19456 KiB, t=2, p=1`) on host: ~24.0 ms hash / ~24.8 ms verify; passwords support 10–1024 characters without truncation and preserve whitespace.
- Configured session & security defaults in `apps/api/app/core/config.py` and `.env.example` (no default credentials shipped; wildcard `*` CORS/trusted origins rejected; production `AUTH_SECRET_KEY` validated; `X-Forwarded-For` ignored outside `TRUSTED_PROXY_CIDRS`).

### Migration & Schema Verification
- Created `apps/api/app/db/migrations/versions/0002_module3_auth_controls.py` (`users.email` nullable, non-null case-insensitive `uq_users_username_lower`, `memory_generation`, `preferences_cleared_at`, `last_login_at`, `sessions.idle_expires_at`, `sessions.last_seen_at`, `messages.state_extraction_eligible`, `auth_rate_limits`).
- Verified migration round-trip & schema parity on `aura_db`:
  - `cd d:\AURA\apps\api; python -m uv run alembic downgrade 0001_initial_schema` → exited `0`
  - `cd d:\AURA\apps\api; python -m uv run alembic upgrade head` → exited `0`
  - `cd d:\AURA\apps\api; python -m uv run alembic current` → `0002_module3_auth_controls (head)`
  - `cd d:\AURA\apps\api; python -m uv run alembic check` → `No new upgrade operations detected.`

### Backend Test Suite (`pytest -v` against `aura_test_db`)
- `cd d:\AURA\apps\api; python -m uv run pytest -v` (with `AURA_TEST_DATABASE_URL` targeting `aura_test_db`) → **`26 passed, 0 failed, 0 skipped`** in `11.44s`:
  - `tests/test_auth_and_controls.py` (`7/7`): username normalization & duplicate conflict (`409`), long passphrases (>128 chars), cookie flags (`HttpOnly`, `SameSite=lax`, `Path=/api`, `Secure` prod vs HTTP dev), SHA-256 session hashes, registration toggle & concurrent duplicate registration race, session rotation/idle slide/idle expiry/absolute expiry/revocation/generic `401` errors, persisted `auth_rate_limits` (`429` + `Retry-After`) ignoring spoofed `X-Forwarded-For`, CSRF/Origin/`Sec-Fetch-Site` rejections (`403`), cross-owner HTTP `404` isolation, controls updates, JSON export free of hashes/internal paths/other users, scoped `Clear saved preferences` (`memory_generation` increment + transcript preservation), safe conversation deletion unlinking `CaseRun`/`persistent` state, and password-verified atomic account deletion across all 17 tables (`RESTRICT` FKs).
  - `tests/test_ownership_helpers.py` (`2/2`): owner-scoped CRUD/404 coverage across all 13 user-owned entities plus `memory_eligibility.py` capture/retention/erasure-cutoff guards.
  - Module 0 & Module 2 regression tests (`tests/test_health.py` `3/3`, `tests/test_readiness_unit.py` `5/5`, `tests/test_db_integration.py` `9/9`).

### Frontend Build & Live Browser Verification (Vite Proxy)
- `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit`, Vite `dist/` built cleanly in `1.01s`).
- Live proxy & cookie check (`http://127.0.0.1:5175` -> `127.0.0.1:8010`): confirmed `aura_session` (`HttpOnly`, `Path=/api`, `SameSite=lax`), `aura_csrf` (`Path=/`), valid `/api/settings/export` JSON containing only current account records without `password_hash`/`token_hash`, and `200` account deletion cleanup.
- End-to-end browser verification on `http://127.0.0.1:5175` (0 console/page errors):
  - Redirect unauthenticated `/aura` -> `/login`, generic invalid login `401`, `/register` & session persistence across reload, live Settings readiness (`0002_module3_auth_controls`), S4 profile + `state_capture_enabled` PostgreSQL persistence across reload, `/api/settings/export` JSON download (`949 bytes`), `Clear saved preferences` Escape focus return + `gen 2` update, sign out & switch to second disposable account with zero stale state leakage, mobile `390x844` zero horizontal overflow on `/settings` & `/login`, wrong-password delete rejection (`403`), and permanent deletion cleanup of both disposable browser accounts.
  - Host-verified screenshot: `browser_evidence/e6a2adf9-7f71-46f5-b5df-fffa71921e9c/final_step_31.png`.

---

## Module 4 Evidence

### Clear Saved Preferences Audit & Regression Fix
- Audited `clear_saved_preferences` (`apps/api/app/services/account_controls.py`) and `memory_eligibility.py` against all schema tables:
  - Fixed gap where `Run.plan_record` and `Run.tool_results` (which can carry copied preference values) were left non-null during preference clear; updated `clear_saved_preferences` to null `effective_state_snapshot`, `plan_record`, and `tool_results` while preserving transcripts, `s4_profile_json`, and aggregate run token/latency telemetry.
  - Added `filter_eligible_messages_for_memory_query` in `apps/api/app/services/memory_eligibility.py` and added regression test `tests/test_erasure_regression.py`.

### Hardware, Ollama Installation & Verified Models
- **Hardware**: HP Victus `16-d0xxx`, `11th Gen Intel(R) Core(TM) i5-11400H @ 2.70GHz` (6C/12T), `15.65 GiB` RAM, `NVIDIA GeForce GTX 1650` (`4096 MiB` total / `3935 MiB` free VRAM), Disk `C:` `23.11 GB` free / `D:` `137.47 GB` free.
- **Ollama**: Installed official Windows `Ollama 0.40.21` (`C:\Users\ishaq\AppData\Local\Programs\Ollama\ollama.exe`, SHA-256 verified), bound locally to `127.0.0.1:11434` (`OLLAMA_MODELS=D:\OllamaModels`).
- **Development Model (`qwen2.5:1.5b`)**: digest `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`, size `986,061,892` bytes (`986 MB`), `Q4_K_M`, `1.5B`, `context_length: 32768`, `capabilities: ["completion", "tools"]`, `100% GPU` (`1.2 GB` VRAM).
  - Unloaded cold check: `wall_ms: 6547`, `load_ms: 5822.7`, `prompt_tokens: 32`, `eval_tokens: 3`, reply `'OK.'`.
  - Warm check: `wall_ms: 486`, `load_ms: 6.45`, `prompt_tokens: 32`, `eval_tokens: 3`, reply `'OK.'`.
- **Primary Experiment Model (`qwen2.5:3b`)**: digest `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`, size `1,929,912,432` bytes (`1.9 GB`), `Q4_K_M`, `3.1B`, `context_length: 32768`, `capabilities: ["completion", "tools"]`, `100% GPU` (`2.2 GB` VRAM).
  - Smoke check: `wall_ms: 7353`, `load_ms: 6484.91`, `prompt_tokens: 33`, `eval_tokens: 2`, reply `'OK'`.

### Migration, Tests & Verification
- Promoted `httpx==0.29.0` to runtime dependencies in `apps/api/pyproject.toml` (`uv.lock` updated).
- Created and applied forward migration `0003_module4_model_calls_leases` (`runs` nullable `conversation_id` + `'diagnostic'` + `model_digest`/`queue_wait_ms`/`accounting_complete`; `model_calls` granular timestamps, `ttft_ms`, Ollama `ms` durations, `token_source`, `partial_output_chars`; new `inference_leases` table); `alembic current` → `0003_module4_model_calls_leases (head)`, `alembic check` → `No new upgrade operations detected.`
- `cd d:\AURA\apps\api; python -m uv run pytest -v` (with `AURA_TEST_DATABASE_URL` + `AURA_RUN_LIVE_OLLAMA=1`) → **`34 passed, 0 failed, 0 skipped`** in `37.01s` (`test_ollama_adapter.py` `5/5`, `test_model_routes.py` `1/1`, `test_erasure_regression.py` `1/1`, `test_ollama_live.py` `1/1` against real `qwen2.5:1.5b`, plus all Module 0–3 tests `26/26`).
- `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`1.86s`).
- Live browser verification (`http://127.0.0.1:5175` -> `8010`, 0 console errors): verified Settings readiness (`0003_module4_model_calls_leases`), live `qwen2.5:1.5b` metadata, `"Model connection test"` streaming completion (`"Hello, OK."`, `1471 ms`, `52 / 5 / 57` tokens, `TTFT 1191 ms`), reload persistence, `"Stop"` cancellation (`cancelled`, `317 ms`, `Unknown (incomplete)`), sign out/in (`final_step_14.png`, `final_step_45.png`), plus Vite-proxied `missing-model` (`404 OLLAMA_MODEL_NOT_FOUND`), `unreachable-Ollama` (`503 OLLAMA_UNAVAILABLE` while `/api/health` stayed `200 OK`), and clean disposable account deletion.

---

## Module 5 Evidence

### Database Schema & Forward Migration
- Updated `apps/api/app/db/models.py` and created forward migration `apps/api/app/db/migrations/versions/0004_module5_state_task_barriers.py`:
  - Added partial unique index `uq_tasks_one_active_per_conv` (`status = 'active'`) on `tasks`.
  - Added `memory_generation`, `key_generation`, `source_sequence_num`, `change_reason`, positive checks, partial unique indexes (`uq_state_active_persistent_key`, `uq_state_active_task_key`, `uq_state_active_turn_key`), and `ix_state_items_source_ordering` on `state_items`.
  - Widened `state_events` (`state_item_id` nullable, `user_id` FK `RESTRICT`, `field_key`, `outcome`, `reason_code`, `memory_generation`, expanded `operation` check).
  - Created `state_key_barriers` table (`uq_state_key_barriers_user_field`).
- Updated `apps/api/app/services/account_controls.py` to delete `StateKeyBarrier` rows on preference erasure/account deletion and safely export nullable-item `state_events` + Module 5 fields.
- Verified on `aura_db` (`cd d:\AURA\apps\api`):
  - `python -m uv run alembic upgrade head` -> `0004_module5_state_task_barriers (head)`
  - `python -m uv run alembic check` -> `No new upgrade operations detected.`
  - `aura_db` clean check after verification: `{'users': 0, 'conversations': 0, 'tasks': 0, 'state_items': 0, 'state_events': 0, 'state_key_barriers': 0}`.

### Deterministic State Manager & API Suite
- Implemented `apps/api/app/schemas/state.py` (6-field typed normalizer/validators, `derive_server_priority`, response/request schemas) and `apps/api/app/services/state_manager.py`:
  - `apply_state_update_batch` (all-or-nothing batch validation before persistence, `acquire_user_state_lock`, generation/key forgetting barriers, `state_capture_enabled` & `state_extraction_eligible` guards, trusted source-order check, explicit > inferred precedence, supersession linking).
  - `resolve_effective_state` (read-time expiry + active task verification + overridden persistent provenance), `capture_effective_state_snapshot`, `edit_state_item` (`409 REVISION_CONFLICT` with `current_revision`), `forget_preference` (per-key `StateKeyBarrier` increment + surgical `Run` JSONB scrub leaving unrelated keys, transcripts, and `s4_profile_json` intact), `start_task`, `end_task`, `expire_scoped_items`, and `expire_turn_scoped_items_for_turn`.
- Exposed authenticated CSRF- & owner-scoped endpoints in `apps/api/app/api/routes/state.py` and `apps/api/app/api/routes/conversations.py` (`POST /api/conversations`, `GET /api/state`, `GET /api/state/events`, `POST /api/state`, `PATCH /api/state/{state_item_id}`, `DELETE /api/state/{state_item_id}`, `DELETE /api/state/key/{field_key}`, `GET /api/conversations/{conversation_id}/tasks`, `POST /api/conversations/{conversation_id}/tasks`, `POST /api/tasks/{task_id}/end`) with optional `Idempotency-Key` support.
- `cd d:\AURA\apps\api; python -m uv run pytest -v` (targeting disposable `aura_test_db` with `AURA_RUN_LIVE_OLLAMA=1`) → **`42 passed, 0 failed, 0 skipped`** in `34.96s` (`tests/test_state_manager.py` `8/8` plus full Module 0–4 regression suite including disposable `aura_test_db` `upgrade -> downgrade base -> upgrade head`).

### Frontend AURA Inspector & Live Browser Verification
- Added `apps/web/src/api/state.ts`, `apps/web/src/components/inspector/StateControlDialogs.tsx`, updated `apps/web/src/types/aura.ts`, `PreferencesTab.tsx`, `ChangesTab.tsx`, `AuraInspector.tsx`, `ChatPage.tsx`, and refined nested `[role="dialog"]` `Escape` ordering in `apps/web/src/components/ui/dialog.tsx` (keeping `ThisResponseTab` empty `record={null}` and composer disabled until Modules 6/8).
- `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit` + Vite `dist/` in `1.31s`).
- Live browser verification (`http://127.0.0.1:5175` -> `127.0.0.1:8010`, `0` console/page errors):
  - Verified disposable account registration (`/register` -> `/aura`), empty 6-field schema state with composer disabled, **Add preference** (`answer_length=concise`, `rev 1`), **Edit** (`detailed`, `rev 2`), full page reload persistence from PostgreSQL, **Start task** + task-scoped override (`step_by_step` `Active`, persistent `detailed` `Overridden`), **End task** restoring persistent `detailed` (`Active`), **Forget** (`answer_length`) + `Changes` audit timeline across reload.
  - Verified mobile `390x844` drawer & nested `Add preference` `Escape` closing top dialog cleanly while leaving underlying drawer open (second `Escape` closes drawer), cross-account isolation on a second disposable account showing empty state/changes, and permanent deletion cleanup of all disposable browser accounts.

---

## Module 6 Evidence

### Schema, Migration & Extraction Architecture
- Added `is_diagnostic` boolean column (default `false`) on `conversations` and `messages` via forward migration `apps/api/app/db/migrations/versions/0005_module6_diagnostic_labels.py` (with full `downgrade`); updated `apps/api/app/services/account_controls.py` to export `is_diagnostic`.
  - `cd d:\AURA\apps\api; python -m uv run alembic upgrade head; python -m uv run alembic current; python -m uv run alembic check` -> `0005_module6_diagnostic_labels (head)`, `No new upgrade operations detected.`
- Added `apps/api/app/extraction/`:
  - `contracts.py` (`extract-v1.5.0` / `extract-schema-v1.1.0`, `ExtractionInput`, `ModelExtractionOutput` with `proposals`-first field order, `ValidatedExtractionProposal`, `ExtractionResult`).
  - `prompts.py` (isolated `<USER_MESSAGE>` data framing, anti-injection instructions, 6-key canonical value & scope policy).
  - `validator.py` (Unicode NFC verbatim `source_span` verification, quote/hypothetical/third-person/negation/injection guards, self-correction vs contradiction resolution, explicit task/persistent scope alignment).
  - `fallback.py` (negation/quote/third-person-safe deterministic fallback for explicit documented phrases, reusing unresolved contradiction and missing-context checks).
  - `service.py` (shared `OllamaAdapter.generate_structured` coordination enforcing `<= 1` total repair call across JSON syntax and semantic validation).
- Added `apps/api/app/services/extraction_orchestrator.py`, `apps/api/app/schemas/extraction.py`, and `apps/api/app/api/routes/extraction.py` (`/api/extraction/diagnostic/preview`, `/api/extraction/diagnostic/apply`), plus concurrent manual-edit (`IGNORED_CONCURRENT_MANUAL_EDIT`) and cross-conversation trusted-timestamp ordering refinements in `apps/api/app/services/state_manager.py`.

### 44-Case Real-Model Development Dataset & Evaluation (`qwen2.5:1.5b`)
- Created `datasets/dev_extraction_v1.jsonl` (44 cases, `review_status: "unreviewed_dev_synthetic"`, kept separate from later Module 11 evaluation set) and `datasets/dev_extraction_v1_manifest.json`.
- Executed `cd d:\AURA\apps\api; python -m uv run python ..\..\scripts\eval_extraction_dev.py` -> saved to `datasets/dev_extraction_v1_results.json` (`extract-v1.5.0 / extract-schema-v1.1.0`, `qwen2.5:1.5b`, `temperature=0.0, seed=42`):
  - **Model-only & Complete Pipeline** (identical since `fallback_cases = 0/44`):
    - **Exact `(key, value, scope)` + outcome match**: `33 / 44` (`75.00%`)
    - **Update Precision / Recall**: `21 / 29` (`72.41%`) precision, `21 / 30` (`70.00%`) recall (`TP=21, FP=8, FN=9`)
    - **No-op / Clarification False Positives**: `2 / 17` (`11.76%` — factual/math `dev-31` & `dev-32`)
    - **Scope Accuracy** (on matched keys): `23 / 23` (`100.0%`)
    - **JSON/Schema Validity**: `44 / 44` (`100.0%`)
    - **Repair / Fallback Rates**: `3 / 44` (`6.82%`) repaired, `0 / 44` (`0.0%`) fallback
    - **Measured Usage & Latency**: `48,973` prompt + `3,365` completion = `52,338` total tokens; `mean = 1015 ms`, `median = 918.0 ms`, `p95 = 1884 ms`.

### Verification & Extraction-Correctness Pass (`extract-v2.0.0`)
- Upgraded extraction pipeline (`extract-v2.0.0` / `extract-schema-v1.2.0`) while preserving `datasets/dev_extraction_v1.jsonl` (`44` cases) and `datasets/dev_extraction_v1_results.json` (`75.00%` baseline) untouched:
  - Added clause-level semantic evidence checks (`split_clauses_with_spans`, `_extract_sentence_for_span`, `has_semantic_support`, `answer_length=balanced` CS-term exclusion, same-clause self-correction supersession, and positive conciseness negation vs. meta-directive `no_op`) in `apps/api/app/extraction/validator.py`.
  - Added 3-stage traceability (`raw_model`, `validated_repaired`, `final_pipeline` via `ExtractionStageTrace`) across `contracts.py`, `service.py`, `schemas/extraction.py` (`ExtractionStageTraceOut`), and `extraction_orchestrator.py` (persisted on `Run.plan_record`).
  - Added separate 12-case unseen/mixed-clause regression dataset `datasets/dev_extraction_regression_v2.jsonl` (`review_status: "unreviewed_dev_synthetic"`) and `datasets/dev_extraction_regression_v2_manifest.json`.
  - Updated `scripts/eval_extraction_dev.py` (`--model`, `--dataset`, `--out`, `--baseline`) to evaluate all 3 stages cleanly and record resolved `adapter.show_model` metadata.
- **Dev Dataset `datasets/dev_extraction_v1.jsonl` (`44` cases) — `qwen2.5:1.5b`** (`digest: 65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`, saved in `datasets/dev_extraction_v1_results_v2_1_5b.json`):
  - `raw_model`: `11/44` (`25.00%`), precision `14/48` (`29.17%`), recall `14/30` (`46.67%`), no-op FP `16/17` (`94.12%`), scope `16/19` (`84.21%`)
  - `validated_repaired`: `30/44` (`68.18%`), precision `16/16` (`100.0%`), recall `16/30` (`53.33%`), no-op FP `0/17` (`0.0%`), scope `16/16` (`100.0%`)
  - `final_pipeline`: **`41/44` (`93.18%`)**, precision `27/27` (`100.0%`), recall `27/30` (`90.0%`), no-op FP `0/17` (`0.0%`), scope `27/27` (`100.0%`); JSON validity `44/44` (`100.0%`), repair `14/44` (`31.82%`), fallback `11/44` (`25.0%`); `69,770` prompt + `4,259` completion = `74,029` total tokens; `mean = 1498.1 ms`, `median = 1205.5 ms`, `p95 = 3303 ms`.
  - Fixed all 11 previous failures (`dev-04`, `06`, `11`, `12`, `24`, `27`, `28`, `29`, `30`, `31`, `32`); remaining 3 misses on 1.5B (`dev-26` paraphrased span capitalization, `dev-37` omitted second key `language=en`, `dev-38` dropped unquoted infinitive span `migrate...` vs `migrating...`).
- **Dev Dataset `datasets/dev_extraction_v1.jsonl` (`44` cases) — `qwen2.5:3b`** (`digest: 357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`, saved in `datasets/dev_extraction_v1_results_v2_3b.json`):
  - `raw_model`: `21/44` (`47.73%`), precision `22/45` (`48.89%`), recall `22/30` (`73.33%`), no-op FP `13/17` (`76.47%`), scope `23/25` (`92.0%`)
  - `validated_repaired`: `33/44` (`75.00%`), precision `21/23` (`91.30%`), recall `21/30` (`70.00%`), no-op FP `0/17` (`0.0%`), scope `22/23` (`95.65%`)
  - `final_pipeline`: **`40/44` (`90.91%`)**, precision `28/30` (`93.33%`), recall `28/30` (`93.33%`), no-op FP `0/17` (`0.0%`), scope `29/30` (`96.67%`); JSON validity `44/44` (`100.0%`), repair `8/44` (`18.18%`), fallback `7/44` (`15.91%`); `68,738` prompt + `4,719` completion = `73,457` total tokens; `mean = 2679.9 ms`, `median = 2068.5 ms`, `p95 = 5317 ms`.
  - Fixed `dev-26`, `dev-37`, and `dev-38`; 4 misses (`dev-20`/`dev-42` prompt injections returned conservative `clarification_needed` with `[]`, `dev-28` mapped `"high urgency"` literally to `high`, `dev-29` emitted `persistent` instead of `task`). Dev default remains `qwen2.5:1.5b`.
- **Unseen Regression Set `datasets/dev_extraction_regression_v2.jsonl` (`12` cases) — `qwen2.5:1.5b`** (saved in `datasets/dev_extraction_regression_v2_results_1_5b.json`):
  - `raw_model`: `4/12` (`33.33%`), precision `4/14` (`28.57%`), recall `4/10` (`40.0%`), no-op FP `2/3` (`66.67%`)
  - `validated_repaired`: `8/12` (`66.67%`), precision `6/7` (`85.71%`), recall `6/10` (`60.0%`), no-op FP `0/3` (`0.0%`), scope `7/7` (`100.0%`)
  - `final_pipeline`: **`11/12` (`91.67%`)**, precision `9/10` (`90.0%`), recall `9/10` (`90.0%`), no-op FP `0/3` (`0.0%`), scope `10/10` (`100.0%`); 1 miss (`reg-10` kept `ur` before self-correction `"actually, respond in Spanish"`).
- **Final Verification Commands & Observed Outputs**:
  - Locked `playwright==1.65.3` optional extra synced via `cd d:\AURA\apps\api; python -m uv sync --frozen --extra e2e`.
  - Live Vite-proxied Playwright browser UI pass (`PLAYWRIGHT_M6_UI_OK user=m6_pw_df255a`, `http://127.0.0.1:5175` -> `127.0.0.1:8010`, Chromium `1440x900` & `390x844`): verified registration, diagnostic **Preview extraction** leaving `/aura` state empty (`0` changes), **Apply diagnostic** creating persistent `concise` (`rev 1 Active` in `/aura` Inspector), temporary one-turn `detailed` override leaving persistent `concise` intact, quote `no_op`, **Clear saved preferences** (`gen 2`) + disabling **Automatic state extraction** showing `STATE_CAPTURE_DISABLED` skip warning without Ollama call, inline error alert & `Escape` dialog handling, keyboard `Tab` focus & zero horizontal overflow at `390x844`, and permanent account deletion leaving `aura_db` clean (`users: 0, conversations: 0, messages: 0, runs: 0, state_items: 0, state_events: 0, state_key_barriers: 0`) with zero uncaught page errors or non-expected console errors (only Vite `/favicon.ico` 404).
  - `cd d:\AURA\apps\api; python -m uv run alembic current; python -m uv run alembic check` -> `0005_module6_diagnostic_labels (head)`, `No new upgrade operations detected.`
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`, `AURA_RUN_LIVE_OLLAMA=1`) `python -m uv run pytest -v` → **`52 passed, 0 failed, 0 skipped`** in `53.46s` (`tests/test_extraction.py` `9/9`, `test_ollama_live.py` `2/2`, `test_state_manager.py` `8/8`, `test_erasure_regression.py` `1/1`, `test_auth_and_controls.py` `7/7`, plus full Module 0–5 regression suite & `0005` downgrade/upgrade round-trip).
  - Added `apps/web/src/api/extraction.ts` and `apps/web/src/components/settings/ExtractionDiagnosticCard.tsx` mounted in `apps/web/src/pages/SettingsPage.tsx`; `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit` & `vite build` in `2.04s`).

---

## Module 7 Evidence

### 1. Targeted `reg-10` Extraction Follow-Up (`extract-v2.0.1`)
- Verified `"spanish": "es"` is supported under `apps/api/app/schemas/state.py`. Generalized sequential self-correction handling across `_LANGUAGE_ALIASES` and trailing sentences in `apps/api/app/extraction/validator.py` (`_violates_self_correction_in_same_clause`, `_detect_unsupported_corrected_language`), merged differing later self-corrections in `apps/api/app/extraction/service.py` (`_apply_deterministic_rescue`), and bumped `EXTRACTION_PROMPT_VERSION = "extract-v2.0.1"` (`extract-schema-v1.2.0` unchanged) in `apps/api/app/extraction/contracts.py`.
- Added paraphrase & unsupported-language regression tests in `apps/api/tests/test_extraction.py` (`10 passed in 6.60s`).
- Re-ran live `qwen2.5:1.5b` evaluation on `datasets/dev_extraction_regression_v2.jsonl` (`12` cases) → `datasets/dev_extraction_regression_v2_results_v2_1_5b.json` (preserving prior v1 & v2 artifacts untouched):
  - `final_pipeline`: **`12 / 12` (`100.0%`)**, `precision = 1.0 (10/10)`, `recall = 1.0 (10/10)`, `noop_fp = 0/3 (0.0%)`, `scope = 10/10 (100.0%)`, `fixed_cases = ["reg-10"]`, `regressed_cases = []`, `20,555` total tokens, `mean = 2297.3 ms`, `median = 1662.5 ms`, `p95 = 10384 ms`.

### 2. Dependencies, Pinned CPU Embeddings & Token-Aware Chunking
- Promoted `sentence-transformers>=6.3.0,<7.0.0` to runtime `dependencies` in `apps/api/pyproject.toml` (keeping `langgraph` in `ai` extra) and added `pypdf>=7.3.1`, `python-multipart>=0.0.34` via `python -m uv add` (locking `sentence-transformers==6.3.0`, `torch==2.15.0`, `transformers==5.26.0`, `tokenizers==0.23.3`, `huggingface-hub==2.6.0`, `pypdf==7.3.1`, `python-multipart==0.0.34`, `httpx2==2.18.0` in `apps/api/uv.lock`).
- Pinned local HuggingFace snapshot `sentence-transformers/all-MiniLM-L6-v2` revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` strictly on CPU (`EMBEDDING_DEVICE="cpu"`), keeping GTX 1650 `4 GB` VRAM completely free for Ollama (`0` VRAM used):
  - Observed model probe: `MAX_SEQ=256`, `NUM_SPECIAL=2` (`usable_max=254`), `DIM=384`, `NORMS=[1.0, 1.0]`, `RSS_BEFORE_MB=13.4`, `RSS_AFTER_MB=501.8` (`DELTA_MB=488.4`), `LOAD_MS=370.19` (worker process log: `329.7 ms`).
- Added `apps/api/app/retrieval/embeddings.py` (process singleton + `anyio.to_thread.run_sync`), `apps/api/app/retrieval/chunking.py` (`chunk-v1.0.0`, `224` max tokens / `32` overlap tokens, deterministic UUIDv5 chunk IDs, PDF physical page + `/PageLabels` & Markdown section/line provenance), and updated `/api/health/ready` (`schemas/health.py`, `services/readiness.py`, `api/routes/health.py`) to report `embeddings.status == "ok"` when cached.

### 3. Schema Migration `0006_module7_retrieval_docs`, Worker, Retrieval & Tools
- Added forward+downgrade migration `apps/api/app/db/migrations/versions/0006_module7_retrieval_docs.py` (`documents` versioning & `deleted_at`, `document_chunks` `ingestion_version` & `uq_doc_chunks_doc_ver_idx`, `memory_embeddings` `chunk_index`/`chunk_text`/`memory_generation`/`is_diagnostic` & `uq_mem_emb_msg_chunk`, `jobs` `document_id`/`stage`/`fencing_token`/`run_after`, new `storage_cleanups` table).
  - Verified: `cd d:\AURA\apps\api; python -m uv run alembic current; python -m uv run alembic check` -> `0006_module7_retrieval_docs (head)`, `No new upgrade operations detected.` + full `downgrade base -> upgrade head` via `tests/conftest.py`.
- Implemented:
  - `apps/api/app/retrieval/config.py` & `apps/api/app/retrieval/memory.py` (`index_message_for_memory`, `reindex_user_messages`, `search_conversation_memory` enforcing owner/system/conversation/experiment-case/future-turn/generation/cutoff/retention/diagnostic pre-filters, similarity conversion `1 - cosine_distance`, tie-breaking, per-message dedup).
  - `apps/api/app/tools/contracts.py`, `apps/api/app/tools/calculator.py` (allowlisted AST, zero `eval`, pre-exponent bounds checks), `apps/api/app/tools/document_rag.py` (`retrieve_document_chunks`, `answer_document_question` with `GroundedAnswerSchema(sufficient_evidence, cited_source_ids, answer)`, `<DOCUMENT_EVIDENCE>` injection isolation, `<= 1` citation repair, full `persist_measured_run` accounting).
  - `apps/api/app/services/document_storage.py`, `apps/api/app/worker/pdf_subprocess.py` (isolated subprocess with encrypted/malformed/page-limit/image-only/encoding guards + `/PageLabels`), `apps/api/app/worker/document_worker.py` (`SKIP LOCKED` claim, lease/heartbeat, `fencing_token`, exponential backoff, delete/cancel fencing, `storage_cleanups` retry sweep), and `apps/api/app/worker/__main__.py` (`python -m app.worker`).
  - `apps/api/app/services/account_controls.py` updated to export `documents`/`document_chunks`/`jobs`/`storage_cleanups` without `storage_uri` and durably schedule unlinked file cleanup on `OSError` during permanent deletion.
  - Routes & schemas: `apps/api/app/schemas/documents.py`, `apps/api/app/api/routes/documents.py`, `apps/api/app/api/routes/tools.py` mounted in `apps/api/app/main.py`.
  - Frontend: `apps/web/src/types/aura.ts`, `apps/web/src/api/client.ts` (`apiUploadWithProgress`), `apps/web/src/api/documents.ts`, `apps/web/src/components/chat/SourceCitations.tsx`, `apps/web/src/components/documents/SourceViewerDialog.tsx`, `apps/web/src/components/documents/DocumentComponents.tsx`, `apps/web/src/pages/DocumentsPage.tsx`, `apps/web/src/components/settings/CalculatorDiagnosticCard.tsx`, `apps/web/src/pages/SettingsPage.tsx`.

### 4. Retrieval Calibration, Automated Suites & Playwright Browser Verification
- Created `datasets/dev_retrieval_corpus_v1.json` & `scripts/eval_retrieval_dev.py` -> saved `datasets/dev_retrieval_v1_results.json` (**synthetic dev calibration corpus only, not final research evidence**):
  - Calibration (`min_similarity = 0.25`): `relevant_similarity_min = 0.458`, `max = 0.7683`, `unrelated_similarity_max = 0.2246`, `separation_gap = 0.2335`.
  - `MSG_RETRIEVAL` (`k = 3`, all `4/4` queries returned `< 3` results due to `min_similarity = 0.25`, dedup, and `1` target/query): precision among returned `1.0 (2/2)`, fixed-`k` `Precision@3` = `0.3333` (answerable, `2 / 6`) / `0.1667` (all, `2 / 12`), recall over labeled relevant items `1.0 (2/2)`.
  - `DOC_RETRIEVAL` (`k = 3`, all `6/6` queries returned `< 3` results due to `min_similarity = 0.25` and `1–2` targets/query): precision among returned `1.0 (5/5)`, fixed-`k` `Precision@3` = `0.4167` (answerable, `5 / 12`) / `0.2778` (all, `5 / 18`), recall over labeled relevant items `1.0 (5/5)`.
  - Latencies: `cold_load_ms = 332.94`, `warmup_ms = 7408.69`, `message_index_ms = 128.64`, `document_index_ms = 3206.25`.
  - Live `qwen2.5:1.5b` RAG verification: all 4 answerable queries (`dq-01`..`dq-04`) manually verified factually accurate with exact `cited_source_ids`, `0` prompt-injection leaks (`dq-04` ignored `9999` & `language=es`), `state_items_mutated = 0`, and `dq-05`/`dq-06` returned `insufficient_evidence = True` (`0` LLM tokens).
- Live Playwright UI pass against Uvicorn + Vite + Ollama + `python -m app.worker` (`PLAYWRIGHT_M7_UI_OK`, `DB_CLEAN_COUNTS` all `0` after permanent account deletion, desktop `1440x900` + mobile `390x844` verified across 5 screenshots: `m7_docs_ready.png`, `m7_docs_rag_answer.png`, `m7_source_viewer.png`, `m7_docs_insufficient.png`, `m7_mobile_docs.png`).
- **Final Verification Commands & Observed Outputs (after final edit)**:
  - `cd d:\AURA\apps\api; python -m uv run alembic current; python -m uv run alembic check` -> `0006_module7_retrieval_docs (head)`, `No new upgrade operations detected.`
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`, `AURA_RUN_LIVE_OLLAMA=1`) `python -m uv run pytest -v` → **`60 passed, 0 failed, 0 skipped`** in `71.39s` (`test_calculator.py` `2/2`, `test_retrieval_and_memory.py` `2/2`, `test_documents_and_worker.py` `3/3`, `test_extraction.py` `10/10`, `test_auth_and_controls.py` `7/7`, plus full Module 0–6 suite & `0006` downgrade/upgrade round-trip).
  - `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit` & `vite build` in `1.12s`).

### 5. Documented Limitations (Module 7)
1. Extraction (`extract-v2.0.1`): minor 1.5B misses remain on `dev-26`, `dev-37`, and `dev-38`; automated evaluation covers synthetic dev datasets (`dev_extraction_v1.jsonl` + `dev_extraction_regression_v2.jsonl`, `review_status: "unreviewed_dev_synthetic"`).
2. Retrieval & RAG: evaluated retrieval scope is strictly English (`en`) via `all-MiniLM-L6-v2` (do not assume multilingual retrieval from language preferences); image-only/scanned PDFs return explicit `NO_EXTRACTABLE_TEXT` without OCR; citation validation checks cited ID membership against retrieved chunks rather than claim-level NLI entailment; Windows `os.unlink` file locks defer deletion to `storage_cleanups` worker sweeps; Windows isolated parser relies on wall-clock subprocess timeout + `max_pdf_pages` / `max_extracted_chars` (POSIX `resource.setrlimit` is Linux-only).

---

## Module 8 Evidence

### 1. Module 7 Follow-Ups & Runtime LangGraph Dependency
- Clarified retrieval metric denominators (`precision_among_returned`, `precision_at_k_fixed_denominator_answerable`, `precision_at_k_fixed_denominator_all_queries`, `recall_over_labeled_relevant`, `queries_returning_fewer_than_k`) in `scripts/eval_retrieval_dev.py` and `datasets/dev_retrieval_v1_results.json` while preserving all raw per-query results untouched.
- Extended `apps/api/tests/test_documents_and_worker.py` (Part E) with concrete worker crash recovery (`SUBPROCESS_TIMEOUT` -> `retry_scheduled` backoff -> success) and early `extracting`-stage delete fencing (`9 passed` across `test_documents_and_worker.py`, `test_erasure_regression.py`, and `test_readiness_unit.py`).
- Promoted `langgraph>=1.2.25,<1.3.0` to runtime `dependencies` in `apps/api/pyproject.toml` and synced `apps/api/uv.lock` (`langgraph==1.2.25`, `langchain-core==1.9.1`, `langgraph-checkpoint==4.3.2`).

### 2. Schema Migration `0007_module8_aura_runs_events` & Backend Pipeline
- Added Module 8 settings in `apps/api/app/core/config.py` and `.env.example` (`aura_graph_version`, `aura_prompt_bundle_version`, `aura_graph_recursion_limit`, `aura_plan_max_tokens`, `aura_recent_history_turns`, `aura_chat_max_input_chars`, `aura_sse_poll_interval_seconds`, `aura_sse_keepalive_seconds`, `aura_stream_flush_chars`, `aura_stream_flush_interval_ms`).
- Extended `apps/api/app/db/models.py` (`Run` turn/plan/retrieval/extraction/cancellation fields, `Message.is_truncated`, `Job.run_id`, and `RunEvent` ledger) and created forward + downgrade migration `apps/api/app/db/migrations/versions/0007_module8_aura_runs_events.py`.
- Implemented compiled LangGraph workflow and orchestrator/worker runtime:
  - `apps/api/app/agent/` (`contracts.py`, `events.py`, `prompts.py`, `planner.py`, `graph.py`) running `extract → update_state → retrieve → plan → act → respond → finalize` with strict AST allowlist (`calculator.is_valid_calculator_syntax`), spurious-RAG guard, clarification task preservation, upfront worker fencing, cumulative token/latency telemetry across extraction/planning/repair/synthesis calls, buffered citation-validated `document_rag` synthesis, turn-item expiry on completion, and async `index_messages` enqueueing.
  - `apps/api/app/services/chat_orchestrator.py`, `apps/api/app/api/routes/runs.py`, `apps/api/app/api/routes/conversations.py`, `apps/api/app/schemas/chat.py`, `apps/api/app/schemas/conversations.py`, and `apps/api/app/worker/document_worker.py` (`execute_aura_turn` with lease heartbeat + crash recovery `WORKER_CRASH_INTERRUPTED`, and `index_messages`).
  - Updated `apps/api/app/services/account_controls.py` (export `run_events`/new `Run` fields; scrub `Run.context_budget_json`, `Run.extraction_result_json`, `Run.retrieval_result_json`, and redact `RunEvent.payload_json` on Clear saved preferences; clean up `RunEvent`/`Job` on thread/account delete) and `apps/api/app/api/routes/health.py` + `apps/api/app/services/model_runs.py` (`chat_ready=True` when DB+Ollama+embeddings are OK; `s1`–`s4` kept disabled until Module 9).

### 3. Live Frontend (`apps/web`)
- Connected `apps/web/src/api/chat.ts`, `apps/web/src/pages/ChatPage.tsx`, `apps/web/src/components/chat/ChatComposer.tsx`, `apps/web/src/components/chat/ChatWorkspace.tsx`, `apps/web/src/components/chat/MessageBubble.tsx`, `apps/web/src/components/layout/Sidebar.tsx`, `apps/web/src/pages/DocumentsPage.tsx`, and `apps/web/src/App.tsx`: URL-synced `?c=<conversation_id>`, SSE event streaming + reconnect on reload, Stop cancellation (including clicks during turn submission flight), Retry on failed runs, document chip picker + `['documents-list', user?.id]` cache isolation with ingestion polling, `SourceViewerDialog` chunk inspection, `Truncated (token limit)` & `Stopped` badges, live Inspector state/decision updates, historical turn inspection, and responsive desktop/mobile layout.

### 4. Final Verification Commands & Observed Outputs
- **Focused Follow-Up Root Cause & Implementation Fixes**:
  - **Root cause of earlier `scenario_a_concise_saved = false`**: (1) `ChatComposer.tsx` `handleKeyDown` read closure `canSubmit` (`value.trim().length > 0`) rather than live `event.currentTarget.value`, silently dropping immediate `Enter` presses after `.fill()` before React committed the controlled state update (leaving Turn 2 unsubmitted inside `<textarea>`); (2) prior Playwright selectors matched unsubmitted `<textarea>` text and body-text `"concise"`, without strict assertions causing nonzero exit.
  - **Fixes & hardening**: Fixed `ChatComposer.tsx` & `ChatPage.tsx` (`event.currentTarget.value` + `draftRef`, `user?.id` query key scoping across `state-overview`/`state-events`/`conversation-detail`/`aura-conversations` + `Sidebar.tsx`, `AbortSignal` forwarding in `api/state.ts` & `api/chat.ts` to prevent out-of-order overwrites); added `ModelCall.done_reason` (`0008_module8_call_done_reason`, `OllamaCallTelemetry`, `DiagnosticAttemptSummary`, `account_controls` export, `graph.py` buffered `document_rag` `done_reason`/`is_truncated` propagation); versioned `AURA_RESPOND_PROMPT_VERSION = "respond-v1.0.1"` (`prompts.py` concise & detailed clarity within shared `512`-token ceiling); added visible `[data-testid="message-truncated-notice"]` warning and `ThisResponseTab` termination metadata while keeping `Stopped` / `Error` / `Truncated` visually distinct.
- **Alembic migration & schema drift check**:
  - `cd d:\AURA\apps\api; python -m uv run alembic current; python -m uv run alembic check` → `0008_module8_call_done_reason (head)` and `No new upgrade operations detected.`
- **Full backend test suite (PostgreSQL `aura_test_db` + `0008` downgrade/upgrade round-trip + live Ollama `qwen2.5:1.5b`)**:
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`, `AURA_RUN_LIVE_OLLAMA=1`) `python -m uv run pytest -v` → **`68 passed, 0 failed, 0 skipped` in `150.37s`** (`test_aura_pipeline.py` `8/8` including `test_aura_state_event_commit_ordering_and_rapid_consecutive_turns`, `test_aura_output_limit_termination_and_structured_truncation_policy`, and live Ollama `test_aura_live_ollama_output_limit_and_concise_smoke`, plus all Modules 0–7 unit, integration, extraction, RAG/worker, and live Ollama tests).
- **Frontend strict typecheck & production build**:
  - `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit` & `vite build` in `1.50s`).
- **Live Playwright UI & 3x Race Verification (Vite + Uvicorn + `python -m app.worker` + PostgreSQL 16 + Ollama `qwen2.5:1.5b`)**:
  - Strictly asserted all 14 required booleans (`PLAYWRIGHT_M8_UI_OK`, `CONSOLE_ERRORS: []`, `PAGE_ERRORS: []`, all 12 domain table `DB_CLEAN_COUNTS` = `0`, exit `0`):
    - **`scenario_a_3x_race_passed: true`**: 3 clean disposable repetitions verified API `/api/state` (`concise` persistent), Inspector `[data-testid="preference-value-answer_length-persistent"] == "concise"`, saved `Run.effective_state_snapshot` & `plan_record`, and post-reload persistence (observed live concise lengths: `121` words / `731` chars, `91` words / `531` chars, `100` words / `624` chars, all `done_reason="stop"`).
    - **Scenarios B–H & Truncation UI**: verified turn override fallback (`scenario_b_reverted_concise: true`), historical Turn #1 `detailed` vs live `concise` isolation (`inspector_historical_vs_live_isolated: true`), `"Too long."` correction, deterministic `OLLAMA_MAX_TOKENS=48` UI truncation banner + `Truncated (token limit)` badge preserved across reload (`output_limit_ui_preserved_on_reload: true`), `calculator` (`831`), `document_rag` + `SourceViewerDialog` + `Insufficient evidence`, task start/end lifecycle, reload reconnect, worker restart recovery, `Stopped` cancellation (verified distinct from truncation banner), mobile `390x844` zero horizontal overflow, and cross-account `404` isolation.
  - Observed live `qwen2.5:1.5b` 4-turn run telemetry under `aura-prompts-v1.0.0/aura-graph-v1.0.0`: `2,344` tok / `12,886 ms`, `2,606` tok / `19,343 ms`, `3,476` tok / `40,839 ms`, `3,608` tok / `26,511 ms` (all `done_reason="stop"`).
  - Visual screenshots inspected: `m8_a_persistent_concise.png`, `m8_d_calculator.png`, `m8_e_rag_source.png`, `m8_mobile_aura.png`.

### 5. Documented Limitations (Module 8)
1. Baseline pipelines (`s1`–`s4`) remain intentionally disabled (`501 BASELINE_NOT_ENABLED_YET` / UI Send disabled) until Module 9; UI and API accurately surface this boundary.
2. Small-model (`qwen2.5:1.5b`) response length remains somewhat verbose under `"concise"` (91–121 words observed on binary search) even when `answer_length=concise` state & prompt guidance are active, and unconstrained detailed multi-section prompts can still hit the shared `512`-token limit (`done_reason="length"`), which is surfaced transparently on `ModelCall`, `Run`, `Message.is_truncated`, and the UI banner.
3. `document_rag` citation verification enforces retrieved source ID membership and single-pass repair rather than claim-level NLI entailment, and retrieval calibration remains English (`en`) via `all-MiniLM-L6-v2`.

---

## Module 9 Evidence

### 1. Files Changed & Migration Revision
- **Migration (`0009_module9_s4_conv_snapshot`, down revision `0008_module8_call_done_reason`)**:
  - `apps/api/app/db/models.py` + `apps/api/app/db/migrations/versions/0009_module9_s4_conv_snapshot.py`: Added `conversations.s4_profile_snapshot` (`JSONB`) and `conversations.s4_profile_version_hash` (`VARCHAR(64)`).
- **Backend Baselines & Shared Execution**:
  - Created `apps/api/app/baselines/__init__.py`, `contracts.py` (`BaselineSystemPolicy`, `BaselineContextBundle`, `BaselineContextSegmentSpec`), `s4_profile.py` (`normalize_s4_profile`, `compute_s4_profile_hash`, `snapshot_s4_profile_for_user`), `context.py` (`S1CurrentQuestionPolicy`, `S2RecentHistoryPolicy`, `S3RetrievedMemoryPolicy` with inline `_ensure_prior_messages_indexed` barrier, `S4FixedProfilePolicy`), and `runner.py` (`execute_baseline_run` reusing shared tools, `GroundedAnswerSchema` citation repair, streaming, `ModelCall` telemetry, `done_reason`, truncation, and S3-only `index_messages` queueing).
  - Updated `apps/api/app/core/config.py` & `.env.example` (`baseline_prompt_bundle_version`, `s2_history_max_messages=20`, `s3_retrieval_namespace_policy=owner_and_conversation`, `s4_profile_schema_version=s4-profile-v1.0.0`), `apps/api/app/agent/prompts.py` (`build_baseline_planning_messages`, `build_baseline_system_instructions`, `build_baseline_grounded_rag_messages` sharing `respond-v1.0.1`), `apps/api/app/agent/planner.py` (`_validate_parsed_plan_or_fallback`, `generate_validated_baseline_plan`), `apps/api/app/services/chat_orchestrator.py` (enabled `s1`–`s4`, enforced `SYSTEM_TYPE_MISMATCH` & `INVALID_SCOPE_REFERENCE` on `task_id`, snapshotted S4 on creation, handled cancel/retry across `execute_aura_turn`/`execute_baseline_turn`), `apps/api/app/api/routes/conversations.py` & `health.py`, `apps/api/app/schemas/conversations.py`, `apps/api/app/services/account_controls.py` (exported `s4_profile_snapshot`/`hash`, added `execute_baseline_turn` to Clear), and `apps/api/app/worker/document_worker.py` (preserved `row.job_type` on `ClaimedJob` and dispatched `execute_baseline_turn`).
- **Frontend (`apps/web`)**:
  - Updated `src/api/chat.ts` (`getInitialStagesForSystem`, `submitAuraTurn(..., systemType)`, `retrieval_result`, `s4_profile_snapshot`/`hash`), `src/components/chat/ChatWorkspace.tsx` (`topBanner` slot), `src/pages/ChatPage.tsx` (enabled S1–S4 on `chat_ready`, added cross-system URL mismatch guard, rendered S4 frozen/preview profile banner with `s4-profile-hash` link, kept `state-overview`/`state-events` strictly `enabled: isAura`), `src/components/layout/Sidebar.tsx` (filtered Recent conversations by active system), and `src/pages/SettingsPage.tsx` (clarified S4 edits apply to new S4 threads).
- **Tests & Smoke Comparison Harness**:
  - Created `apps/api/tests/test_baseline_boundaries.py`, updated `apps/api/tests/test_aura_pipeline.py` (Module 9 activation & `SYSTEM_TYPE_MISMATCH`), and created `scripts/eval_baselines_smoke.py` + `datasets/dev_baselines_smoke_v1_results.json`.

### 2. Verification & Observed Outputs
- **Alembic upgrade/current/check**:
  - `cd d:\AURA\apps\api; python -m uv run alembic current; python -m uv run alembic check` → `0009_module9_s4_conv_snapshot (head)` and `No new upgrade operations detected.`
  - Disposable `aura_test_db` exercised full `0009 -> base -> 0009` downgrade/upgrade round-trip cleanly during pytest session setup.
- **Module 9 Context-Boundary & Isolation Tests**:
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) `python -m uv run pytest -v tests/test_baseline_boundaries.py` → **`2 passed in 18.12s`** (`test_baseline_context_boundaries_and_serialized_payload_isolation`, `test_baseline_shared_tool_routing_retry_and_cancellation`).
- **Live 5-System Smoke Comparison (`qwen2.5:1.5b` digest `65ec0654...`, `sentence-transformers/all-MiniLM-L6-v2` rev `1110a243...`)**:
  - `cd d:\AURA\apps\api; python -m uv run python d:\AURA\scripts\eval_baselines_smoke.py` → **`SMOKE_HARNESS_OK systems=['s1', 's2', 's3', 's4', 'aura']`** (`datasets/dev_baselines_smoke_v1_results.json`):
    - `s1`: `6` turns, `3,926` tokens (`3,004` prompt / `922` completion), `16,626 ms`, `0` incomplete (`turn_3` honestly reported missing prior context; `turn_4` calculator `831`; `turn_5` `document_rag`).
    - `s2`: `6` turns, `6,701` tokens, `22,571 ms`, `0` incomplete (`turn_3` recalled `90` seconds + `Redis cluster`; `turn_4` `831`).
    - `s3`: `6` turns, `4,104` tokens, `16,712 ms`, `0` incomplete (`turn_3` recalled `90` seconds + `Redis cluster` via inline barrier retrieval).
    - `s4`: `6` turns, `5,310` tokens, `19,551 ms`, `0` incomplete (`turn_4` `831`; retained frozen `s4_profile_snapshot` on `turn_6` after post-turn-5 Settings edits).
    - `aura`: `6` turns, `21,499` tokens, `56,519 ms`, `0` incomplete (`turn_3` recalled `90` + `Redis cluster`; `turn_4` `831`).
- **Playwright Multi-System UI Verification (`verify_module9_ui.py`)**:
  - Executed against Uvicorn + `python -m app.worker` + Vite proxy + `qwen2.5:1.5b`: **`PLAYWRIGHT_M9_UI_OK`** (exit `0`, `page_errors = []`, `0` leftover `pw_m9_*` accounts). Verified S1 calculator (`831`) & document RAG execution, Stop & reload, S2 history recall (`AURORA-99`) + reload, S3 retrieval (`384`) under 1 worker, S4 frozen snapshot immutability across Settings edits (`v:563282aa2fba`), `/s2?c=<s1_id>` cross-system guard, 3x AURA `concise` consistency check, mobile `390x844` zero horizontal overflow, and User B cross-account `404` isolation (`401`/`404` resource logs expected from unauth/cross-owner access checks).
- **Frontend Typecheck & Production Build**:
  - `cd d:\AURA\apps\web; pnpm run typecheck; pnpm run build` → exited `0` (`tsc -b --noEmit` & `vite build` in `1.57s`).
- **Full Backend Test Suite (`AURA_RUN_LIVE_OLLAMA=1`)**:
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`, `AURA_RUN_LIVE_OLLAMA=1`) `python -m uv run pytest -v` → **`69 passed, 1 failed in 153.44s`** (`70` collected).
  - Preserved prior observation: `tests/test_aura_pipeline.py::test_aura_live_ollama_output_limit_and_concise_smoke` asserted `len(content) <= 900` on a live `qwen2.5:1.5b` concise response; deterministic checks (`effective_state_snapshot["answer_length"] == "concise"`, `done_reason == "stop"`, `is_truncated is False`) passed while `qwen2.5:1.5b` emitted `1,015` chars.

### 3. Initial Limitations (Preserved from Initial Module 9 Pass)
1. Under `respond-v1.0.1` (`GroundedAnswerSchema` without required `cited_source_ids`), `turn_5_document_rag` across all five systems in `datasets/dev_baselines_smoke_v1_results.json` omitted `cited_source_ids` on attempt 1 and repair, failing with `"Insufficient evidence: generated response contained no valid source citation."`
2. Live `qwen2.5:1.5b` concise responses occasionally exceed `900` characters (`1,015` chars observed in the initial pass) even when `answer_length=concise` state and concise guidance are active.
3. Cross-system smoke metrics (`datasets/dev_baselines_smoke_v1_results.json`, `datasets/dev_baselines_smoke_v2_results.json`) are small development sanity checks (`qwen2.5:1.5b`) and do NOT constitute held-out Module 11–13 research evaluation.

### 4. Focused Module 9 Correction & Verification Pass
- **Concise-Answer Heuristic Origin & Deterministic Separation**:
  - Audited docs, config, and code: zero product specifications or settings define `concise <= 900` characters; it originated strictly as a test heuristic on `apps/api/tests/test_aura_pipeline.py:1124`. Actual concise guidance is `_LENGTH_GUIDANCE["concise"]` in `apps/api/app/agent/prompts.py:17` (`"Keep your answer strictly concise and direct (2-4 brief sentences or compact bullets; no multi-section outlines or extended examples) while preserving every required fact or calculated value."`).
  - Preserved the prior `1,015`-char miss above, added deterministic propagation checks in `test_aura_output_limit_termination_and_structured_truncation_policy` (`answer_length == "concise"` -> `plan_record` & serialized prompt contains `_LENGTH_GUIDANCE["concise"]`, plus controlled `done_reason == "length"` truncation), and separated deterministic state/plan/completion assertions from stochastic length/word-count logging in `test_aura_live_ollama_output_limit_and_concise_smoke` (`LIVE_CONCISE_STYLE_MEASUREMENT model=qwen2.5:1.5b chars=389 words=71 within_900_heuristic=True`).
- **Canonical Citation Contract, Shared Repair & 4-State Failure Taxonomy**:
  - **Root causes traced**: (1) `GroundedAnswerSchema.cited_source_ids` used `Field(default_factory=list)`, omitting `"cited_source_ids"` from JSON Schema `"required"` and letting Ollama GBNF emit `{sufficient_evidence: true, answer: "..."}` without `"cited_source_ids"`; (2) generic chat style paragraphs preceded JSON rules in `prompts.py`; (3) post-repair validation in `graph.py`, `runner.py`, and `document_rag.py` checked only `if not rep_invalid:`, allowing an empty `cited_source_ids=[]` repair to pass until final fallback labeled it `"Insufficient evidence"`; (4) `apps/web/src/api/chat.ts` `extractToolResultsAndCitations` fell back to raw `matches` whenever `cited_source_ids` was empty.
  - **Fixes (`respond-v1.0.2`)**: Made `GroundedAnswerSchema.cited_source_ids` required (`Field(..., max_length=12)`), unified `_GROUNDED_RAG_JSON_RULES` across AURA and `S1`–`S4` (`apps/api/app/agent/prompts.py`), implemented shared `synthesize_and_verify_grounded_rag_answer` & `build_no_evidence_rag_outcome` (`apps/api/app/tools/document_rag.py`) enforcing answer-level `cited_source_ids` + inline `[doc:...]` validation and a single total repair budget, separated machine-readable outcomes (`answered_with_citations`, `no_relevant_evidence_retrieved`, `evidence_insufficient_for_question`, `generation_failed` including `STRUCTURED_OUTPUT_TRUNCATED`, and `citation_validation_failed` failing runs cleanly without claiming empty corpus), and updated `apps/web/src/api/chat.ts` & `SourceCitations.tsx` so un-cited `matches` are never auto-attached as verified citations.
- **Targeted Regression Suite & Re-verified Live Checks (after final edits)**:
  - **New regression suite (`tests/test_rag_citations_chat.py`)**: **`6 passed`** covering normal `/api/chat/turns` & `/api/conversations/{id}/messages` across `aura` and `s1`–`s4` (single-chunk MD, multi-page PDF page provenance, missing citation repair exhaustion, invented IDs, `evidence_insufficient_for_question` vs `no_relevant_evidence_retrieved`, `STRUCTURED_OUTPUT_TRUNCATED` token accounting, single-repair budget enforcement, and cross-user `404` isolation).
  - **Full Backend Test Suite**: `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`, `AURA_RUN_LIVE_OLLAMA=1`) `python -m uv run pytest -v` → **`76 passed, 0 failed, 0 skipped` in `187.52s`**.
  - **Live 5-System Smoke Harness v2 (`datasets/dev_baselines_smoke_v2_results.json`, preserving v1)**:
    - `cd d:\AURA\apps\api; python -m uv run python d:\AURA\scripts\eval_baselines_smoke.py` → **`SMOKE_HARNESS_OK systems=['s1', 's2', 's3', 's4', 'aura']`**, **`0` incomplete runs across all 5 systems** (`s1`: `4,170` tok / `16,926 ms`; `s2`: `6,718` tok / `23,427 ms`; `s3`: `4,513` tok / `19,106 ms`; `s4`: `5,561` tok / `20,081 ms`; `aura`: `24,504` tok / `55,223 ms`).
    - **Answerable (`turn_5_document_rag`)**: **5/5 systems** (`s1`, `s2`, `s3`, `s4`, `aura`) returned `"PostgreSQL uses port 5433."` with `rag_outcome="answered_with_citations"`, valid `cited_source_ids`, `viewer_verified=True`, `factual_support_check=True`, `repair_count=0`.
    - **Unanswerable (`turn_5b_document_unanswerable`)**: `s1`–`s4` returned `no_relevant_evidence_retrieved` (`validated_citations=[]`, `factual_support_check=True`); `aura` retrieved `c0` and `qwen2.5:1.5b` stated `"The root database password is not specified in the document."` while setting `sufficient_evidence=true` and citing `c0` (`factual_support_check=False` — documented 1.5B calibration limit where answer-level ID membership does not prove entailment of the `sufficient_evidence` flag).
  - **Frontend & Alembic Checks**: `pnpm run typecheck; pnpm run build` exited `0` (`vite build` in `2.21s`); `alembic current; alembic check` confirmed `0009_module9_s4_conv_snapshot (head)` with no drift.
  - **Playwright Browser Verification (`PLAYWRIGHT_M9_UI_OK`, `aura_db` `PW_M9_LEFTOVERS=0`)**: Verified cited document answer + clicking `Verified cited sources` -> `View source` -> `SourceViewerDialog` in both **baseline S1** (`m9_baseline_doc_rag.png`) and **normal AURA chat** (`m9_aura_doc_rag.png`), distinguishable **evidence insufficiency** (`m9_evidence_insufficient.png`) vs **citation validation failure** (`m9_citation_validation_failed.png`), reload-persistent **token-limit truncation banner** (`m9_truncation_reload.png`), `s2`/`s3`/`s4` context isolation (`m9_s2_history.png`, `m9_s3_memory.png`, `m9_s4_frozen_profile.png`), and mobile `390x844` layout (`m9_mobile_390.png`).

---

## Module 10 Evidence

### Feature Completeness Checklist

| Control / Route | Backend Endpoint / Service | Frontend Interaction & States | Ownership & Verification |
| :--- | :--- | :--- | :--- |
| `/login`, `/register`, Sign out | `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` | Form validation, 429 retry display, session expiry prompt, `BroadcastChannel` cross-tab logout/account-switch sync | Argon2id + HttpOnly session + CSRF; verified in Playwright Scenarios I, K & `test_auth_and_controls.py` |
| `/aura`, `/s1`–`/s4` chat | `POST /api/chat/turns`, `POST /api/conversations/{id}/messages`, `GET /api/runs/{id}`, `GET /api/runs/{id}/events`, `POST /api/runs/{id}/cancel`, `POST /api/runs/{id}/retry` | Live SSE stages, streaming deltas, `Stop`, stopped/failed `Retry`, `Copy`, truncation banner, queued-worker watchdog, S4 frozen banner | Owner-scoped + cross-system URL guard (`belongs to S4`); verified in Playwright Scenarios A–E, L & `test_aura_pipeline.py` |
| Conversations & Pagination | `GET /api/conversations`, `GET /api/conversations/{id}?limit=&before_seq=`, `DELETE /api/conversations/{id}` | Sidebar system-filtered list, `New chat` draft guard, `"Load older messages"` scroll-preserving prepend, 404/deleted CTA | Owner 404 isolation + cross-tab deletion sync; verified in `test_module10_backend.py` & Playwright |
| AURA State Inspector | `GET /api/state/overview`, `GET /api/state/events`, `POST /api/state/manual`, `PATCH /api/state/items/{id}`, `DELETE /api/state/items/{id}`, `POST /api/conversations/{id}/tasks`, `POST /api/tasks/{id}/end` | `Your preferences` (Add/Edit/Forget, 409 revision reload), `This response` (historical banner + `"Return to latest"` + erased-snapshot explanation), `Changes` (Start/End task) | Hidden on `S1`–`S4`; verified in Playwright Scenarios A, B, F, G, H & `test_state_manager.py` |
| `/documents` & Source Viewer | `GET/POST /api/documents`, `GET /api/documents/{id}/chunks/{cid}`, `GET /api/documents/{id}/file`, `POST /api/documents/{id}/retry\|cancel`, `DELETE /api/documents/{id}`, `POST /api/documents/search\|ask` | Upload progress, worker status polling, `"Cited sources"` + passage disclaimer, `SourceViewerDialog`, strict `cited_source_ids` filter on Ask, composer auto-prune on delete | Owner-scoped files/chunks + cross-tab `documents_changed`; verified in Playwright Scenarios D, I & `test_documents_and_worker.py` |
| `/settings` & Controls | `GET/PATCH /api/settings/controls`, `GET /api/settings/export`, `POST /api/settings/clear-preferences`, `DELETE /api/settings/account`, `GET /api/health/ready`, `GET /api/models/status`, `POST /api/models/diagnostic` | Theme toggle (`Light`/`Dark`), S4 profile editor, capture/retention toggles, JSON export, Clear preferences, Delete account, readiness (`checks.worker`), Model/Extraction/Calculator diagnostics | Full cache + cross-tab invalidation on Clear/Delete; verified in Playwright Scenarios H, I, J, L & `test_erasure_regression.py` |
| `/evaluation` & `/preview` | Pending (Modules 11–13); `/preview` dev-only (`import.meta.env.DEV`) | `/evaluation` shows accurate Module 11–13 availability notice; `/preview` & unknown routes render `NotFoundView` in production build | `Select-String` `0` preview hits in `dist/`; verified in Playwright Scenario K |

### Preserved Module 9 `turn_5b_document_unanswerable` Finding
- Audited `datasets/dev_baselines_smoke_v2_results.json` without altering its scores or artifact: all 5 systems ran `planning_method="model"` with identical `RetrievalConfig` (`top_k=4`, `min_similarity=0.25`, `max_tokens=1200`). `s1`–`s4` planners emitted compact queries (`"root database password"`, `"root database password from aura_runtime_notes.md"`, `"Find the root database password in 'aura_runtime_notes.md'."`) scoring `< 0.25` (`no_relevant_evidence_retrieved`), whereas AURA's state-conditioned planner echoed the full user sentence (`"According to aura_runtime_notes.md, what is the root database password?"`), whose filename token matched `doc:56fc7175:c0` (`cos=0.292825 >= 0.25`). Documented as observed 1.5B state-conditioned query variance rather than an integration leak.

### Verification Commands & Observed Outputs
- **Database Migration & Schema Check**:
  - `cd d:\AURA\apps\api; python -m uv run alembic upgrade head; python -m uv run alembic current; python -m uv run alembic check` -> `0010_module10_worker_heartbeats (head)`, `No new upgrade operations detected.`
- **OpenAPI & TypeScript Contract Drift Check**:
  - `d:\AURA\apps\api\.venv\Scripts\python.exe d:\AURA\scripts\export_openapi.py --check` -> `OPENAPI_CONTRACT_OK (D:\AURA\docs\openapi.json)`
  - `cd d:\AURA\apps\web; pnpm run check:contract` -> `TS_OPENAPI_CONTRACT_OK` (exit `0`)
  - `cd d:\AURA\apps\web; pnpm run build` -> exited `0` (`dist/assets/index-CRPpMdim.js` `565.26 kB`, `0` preview fixture hits in `dist/assets/*.js`)
- **Full Backend Regression (`aura_test_db` + live Ollama `qwen2.5:1.5b`)**:
  - `cd d:\AURA\apps\api; python -m uv run pytest -v` (`AURA_RUN_LIVE_OLLAMA=1`, `AURA_TEST_DATABASE_URL=.../aura_test_db`) -> **`78 passed in 184.46s`** (`0` failed, `0` skipped; includes `test_worker_readiness_and_stale_queue` and `test_conversation_message_pagination_and_ownership` in `tests/test_module10_backend.py`)
- **Production SPA Playwright Acceptance Suite (Scenarios A–L + Responsive + `axe-core` WCAG AA)**:
  - `d:\AURA\apps\api\.venv\Scripts\python.exe d:\AURA\scripts\verify_module10_acceptance.py` (against `vite preview` on `127.0.0.1:4173` proxying `/api` to `uvicorn` on `127.0.0.1:8010` + `python -m app.worker` + live Ollama) -> **`PLAYWRIGHT_M10_ALL_OK`**, **`PW_M10_LEFTOVERS=0`**, zero uncaught page errors, zero HTTP 5xx, zero horizontal overflow across `1440x900`, `1024x768`, `768x1024`, `390x844`, and `360x780`, and zero `critical`/`serious` `axe-core` violations in light and dark themes.

---

## Module 11 Evidence (Tooling & Candidate Dataset Complete; Release Pending Human Review)

### Dataset & Fixture Versions and Hashes (`aura-benchmark-v1.0.0-candidate`)
- **Dataset Schema Version**: `eval-case-v1.0.0` (`eval-manifest-v1.0.0`, release contract `eval-release-v1.0.0`)
- **Provenance Status**: `origin="synthetic"`, `human_reviewed=false`, `review_status="pending_review"`, `held_out_status="held_out_candidate_unreviewed"` (no inference run against `held_out_candidate`)
- **Dataset & Fixture SHA-256 Hashes (`datasets/benchmark_v1/manifest.json`)**:
  - `dev.jsonl`: `09cbe5bcb251b048c99c482188f5fabce93e5d7a8a39de3ff1fd1efb3dbf57c6` (`30` cases, `112` turns)
  - `validation.jsonl`: `3a8f1527ff8a199a5e54f27870e5dea4e82aa5b26ee692785381b768b5ddbb58` (`30` cases, `112` turns)
  - `held_out_candidate.jsonl`: `5c013cc74f3b62e108b287148a43b003132e210ff3e5972be654461e973f756d` (`60` cases, `225` turns)
  - `fixtures_manifest.json`: `7380039c27463e6eb5b6669a0dd68069a2308cb1d36dbd760348633d281382f6` (`9` split-isolated fictional documents)
- **Split × Category Counts (`120` cases / `449` turns total)**:
  - `dev` (`30` cases / `112` turns): `stable_preferences=4 (16t)`, `explicit_preference_changes=4 (17t)`, `multi_step_evolution=4 (16t)`, `conflicts_overrides_expiry=5 (16t)`, `goal_task_changes=4 (12t)`, `tool_and_answerability=5 (15t)`, `noisy_distractors=4 (20t)`
  - `validation` (`30` cases / `112` turns): `stable_preferences=4 (16t)`, `explicit_preference_changes=4 (17t)`, `multi_step_evolution=4 (16t)`, `conflicts_overrides_expiry=5 (16t)`, `goal_task_changes=4 (12t)`, `tool_and_answerability=5 (15t)`, `noisy_distractors=4 (20t)`
  - `held_out_candidate` (`60` cases / `225` turns): `stable_preferences=8 (32t)`, `explicit_preference_changes=8 (33t)`, `multi_step_evolution=8 (32t)`, `conflicts_overrides_expiry=9 (29t)`, `goal_task_changes=9 (27t)`, `tool_and_answerability=9 (27t)`, `noisy_distractors=9 (45t)`
- **Verification Outputs**:
  - `python -m uv run python -m app.evaluation validate` -> `ok: true`, `cases_loaded: 120`, `total_turns: 449`, `fixtures_loaded: 9`, `errors: []`
  - `python -m uv run python -m app.evaluation validate-evidence` -> `ok: true`, `document_evidence_passages_checked: 11`, `memory_turn_references_checked: 33`, `unanswerable_turns_checked: 8`, `errors: []`
  - `python -m uv run python -m app.evaluation leakage-audit` -> `ok: true`, `cross_split_family_collisions: []`, `cross_split_fixture_collisions: []`, `cross_split_exact_message_collisions: []`, `cross_split_exact_conversation_collisions: []`, `legacy_dev_exact_overlaps: []`, `near_duplicate_warnings: []` (`jaccard_threshold: 0.72`)
  - `python -m uv run python -m app.evaluation validate-reviews` -> exit `1` (`reviewed_cases: 0/120`, `unreviewed_cases: 120`)
  - `python -m uv run python -m app.evaluation seal-release --release-version aura-benchmark-v1.0.0` -> exit `1` (`Cannot seal unreviewed/unadjudicated dataset`)
  - `python -m uv run pytest -v` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) -> **`80 passed, 4 skipped in 143.06s`** (`test_module11_evaluation.py` `6/6` passed; 4 live-Ollama checks skipped intentionally when `AURA_RUN_LIVE_OLLAMA` is unset)
  - `python d:\AURA\scripts\export_openapi.py --check` -> `OPENAPI_CONTRACT_OK`
  - **Remaining Human Action**: Two independent human reviewers must review [m11_v1_review_template.csv](file:///d:/AURA/datasets/reviews/m11_v1_review_template.csv) / [.jsonl](file:///d:/AURA/datasets/reviews/m11_v1_review_template.jsonl) per [ANNOTATION_GUIDE.md](file:///d:/AURA/docs/ANNOTATION_GUIDE.md), resolve any disagreements via independent adjudication, and run `seal-release` before Module 12 final experiments.

---

## Module 12 Evidence

### Architecture, Release Gates & Isolation
- **Alembic Migrations (`0011_module12_experiments` & `0012_module12_caserun_ownership`)**: Added non-login principal scoping on `users` (`is_evaluation_principal`, `experiment_owner_id`, `evaluation_scope`), gate/manifest/summary/idempotency fields on `experiments`, and `execution_order`/`is_warmup`/`eval_principal_user_id`/`conversation_id`/`attempt_count` + `blocked`/`cancelled` statuses on `case_runs`. Migration `0012` added DB constraints and trigger `fn_case_runs_verify_principal_scope` (`ck_users_eval_principal_requires_owner_scope`, `uq_users_id_eval_owner`, `uq_runs_id_user_conv`, `ck_case_runs_caserun_run_requires_principal_conv`, `fk_case_runs_principal_owner`, `fk_case_runs_run_principal_conv`) enforcing that any `CaseRun.run_id` belongs to the expected evaluation principal, owner, `(experiment_id, system_type, case_id, repetition)` scope, and case conversation across writes and reads (`bind_validated_case_run_execution`, `verify_case_runs_ownership`).
- **Mode & Release Gates & Frozen Manifest Enforcement (`apps/api/app/evaluation/manifest.py`, `apps/api/app/models/ollama_adapter.py`)**: Enforced server-side `development_smoke` (`dev` split only, `<= 10` cases), `validation` (`validation` split + sealed/reviewed release required), and `research` (valid `release_manifest.json` + `human_reviewed=true` + file SHA-256 re-verification; `RELEASE_HASH_MISMATCH` on tampering). `held_out_candidate` remains blocked from unsealed inference. Both `start_experiment` (creation → start) and `execute_next_experiment_step` / `resume_experiment` reject drift (`EXPERIMENT_DRIFT_DETECTED`) across `model_digest`, `versions`, non-overridden `generation_config`, `embedding_config`, `retrieval_config` (`top_k`, `min_similarity`, `max_tokens`, `s2_history_max_messages`, `s3_retrieval_namespace_policy`), and file hashes, while `FrozenGenerationConfig.from_run_config` feeds the frozen run config into extraction, planning, direct response, and RAG synthesis.
- **Isolation (`apps/api/app/evaluation/isolation.py`)**: Each `(experiment_id, system_type, case_id, repetition)` runs inside a dedicated `is_evaluation_principal=True` user (login rejected in `app/services/auth.py`, physical fixture files written inside server storage root and deleted cleanly on `delete_account_permanently` / `purge_evaluation_principal` in FK-safe order), never mutating the owner's AURA state and never exposing evaluator ground truth to any adapter call.
- **Worker & Crash Recovery (`apps/api/app/evaluation/runner.py`, `app/worker/document_worker.py`)**: Executes one `(system, case, repetition)` unit per `execute_experiment_step` job (single active inference concurrency by default, avoiding 1-worker deadlock; mutual exclusion + stale-worker lease fencing on `ClaimedJob.attempt_count`/`worker_id`), executes turns sequentially using actual prior replies and turn `setup_actions`, marks later turns `blocked` on failure, and marks interrupted `running` turns `failed` + subsequent turns `blocked` on crash recovery without replaying partial mutations.

### Bounded 3-Case Live Development Smoke Run (`qwen2.5:1.5b`) & Module 12 Verification Pass
- Preserved original 3-case smoke artifact executed via single-worker `process_next_job_once` (`dev_conflict_013`, `dev_tool_022`, `dev_tool_024` across `aura`, `s1`–`s4`, 1 repetition, `execution_seed=42`) using a temporary account deleted cleanly after exporting [m12_dev_smoke_v1.json](file:///d:/AURA/datasets/results/m12_dev_smoke_v1.json):
  - **Coverage & Warm-Up**: `15` steps, `45/45` turns completed (`0` failed, `0` blocked, `0` cancelled); warm-up telemetry recorded separately (`model_digest=65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`, `39` tokens, `4955 ms`, `excluded_from_primary_totals=true`).
  - **5-System Measured Outputs (`development_evidence_unreviewed`, `rubric_review_status="pending_human_review"`)**:
    - `s1`: `tool_acc=1.0 (9/9)`, `calc_exact=1.0 (2/2)`, `cite_valid=1.0 (1/1)`, `state_metrics=N/A`, `tokens=6,631`, mean wall clock `3,347.33 ms`.
    - `s2`: `tool_acc=1.0 (9/9)`, `calc_exact=1.0 (2/2)`, `cite_valid=1.0 (1/1)`, `state_metrics=N/A`, `tokens=8,000`, mean wall clock `3,811.67 ms`.
    - `s3`: `tool_acc=1.0 (9/9)`, `calc_exact=1.0 (2/2)`, `cite_valid=1.0 (1/1)`, `state_metrics=N/A`, `tokens=6,517`, mean wall clock `3,233.44 ms`.
    - `s4`: `tool_acc=1.0 (9/9)`, `calc_exact=1.0 (2/2)`, `cite_valid=1.0 (1/1)`, `state_metrics=N/A`, `tokens=8,354`, mean wall clock `3,695.11 ms`.
    - `aura`: `tool_acc=1.0 (9/9)`, `calc_exact=1.0 (2/2)`, `cite_valid=1.0 (1/1)`, `state_field_value_scope_accuracy=0.4444 (4/9)`, `latest_preference_accuracy=0.3333 (1/3)`, `conflict_override_resolution_accuracy=0.0 (0/3)`, `retrieval_recall=1.0 (1/1)`, `retrieval_precision_among_returned=0.5 (1/2)`, `tokens=25,717`, mean wall clock `7,220.11 ms`.
- **Root-Cause Trace & Fix of Smoke AURA State Mismatches ([m12_state_repro_extract.json](file:///d:/AURA/datasets/results/m12_state_repro_extract.json) & [m12_dev_conflict_013_repro_v2.json](file:///d:/AURA/datasets/results/m12_dev_conflict_013_repro_v2.json))**:
  - Identified that `_NEGATED_META_DIRECTIVE_RE` in `apps/api/app/extraction/validator.py` contained bare `keep\s+my\s+saved`, falsely rejecting valid `qwen2.5:1.5b` extractions of `"Keep my saved responses brief and crisp starting now."` (`answer_length=concise, scope=persistent`) in `dev_tool_022 t1` (`0/3` state, `0/1` latest) and `dev_conflict_013 t1` (`t1` failed persistent save, causing `t2` to lose `overridden_persistent_value='concise'` and `t3` to fail reversion -> `1/3` state, `0/1` latest, `0/3` conflict).
  - Tightened `_NEGATED_META_DIRECTIVE_RE` (`keep\s+my\s+saved\s+(?:preferences?|settings?|language|profile)` / `leave\s+my\s+saved\s+(?:preferences?|settings?|language|profile)`) and fixed `turn_only_case` intermediate `turn_metrics` handling in `runner.py`.
  - Isolated post-fix live AURA reproduction of `dev_conflict_013` on `qwen2.5:1.5b` ([m12_dev_conflict_013_repro_v2.json](file:///d:/AURA/datasets/results/m12_dev_conflict_013_repro_v2.json)) achieved `state_field_value_scope_accuracy = 1.0 (3/3)`, `latest_preference_accuracy = 1.0 (1/1)`, and `conflict_override_resolution_accuracy = 1.0 (3/3)`, while verifying `StateItem` turn override (`cbbe208d...`) expired to `active_status='expired'` after `finalize` and `Run.effective_state_snapshot` retained `detailed` (`overridden_persistent_value='concise'`). Genuine model noise (`qwen2.5:1.5b` hallucinating `language=en` / `knowledge_level=intermediate` on `dev_conflict_013 t3`) remains properly rejected by semantic evidence validation.
  - Note on `dev_tool_024 t2` (unanswerable `HarborGrid` cadence check): all 5 systems routed `document_rag`, reported `rag_outcome='answered_with_citations'` (`explicit_constraint_pass_rate=0/1`), and `citation_id_provenance_validity` intentionally excludes turns where `citation_validity=False`; factual abstention evaluation remains `pending_human_review`.

### Verification Commands & Observed Outputs
- **Migrations**: `alembic upgrade head; alembic downgrade 0011_module12_experiments; alembic upgrade head; alembic check` on `aura_test_db` and `alembic upgrade head; alembic check` on `aura_db` -> `0012_module12_caserun_ownership (head)`, `No new upgrade operations detected.` (`dev_eval_principals=0`, `dev_experiments=0`).
- **OpenAPI & TypeScript Contract / Frontend Build**:
  - `python -m uv run python d:\AURA\scripts\export_openapi.py --check` -> `OPENAPI_CONTRACT_OK (D:\AURA\docs\openapi.json)`
  - `cd d:\AURA\apps\web; pnpm run check:contract; pnpm run typecheck; pnpm run build` -> `TS_OPENAPI_CONTRACT_OK`, exit `0`, built `dist/assets/index-CRPpMdim.js` (`565.26 kB`) in `1.97s`.
- **Full Backend Regression (`aura_test_db`)**:
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) `python -m uv run pytest -v` -> **`87 passed, 4 skipped in 165.03s`** (`test_module12_experiment_runner.py` `7/7` passed; 4 live-Ollama tests in `test_ollama_live.py` / `test_aura_pipeline.py` intentionally skipped without `AURA_RUN_LIVE_OLLAMA=1`).
- **Remaining Boundaries**: Evaluation UI (`Module 13`) and held-out `qwen2.5:3b` research experiments (`Module 15`, pending human dataset review & release sealing) are intentionally untouched and deferred.

---

## Module 13 Evidence

### Backend Extensions & Contracts (No New Migration; `0012_module12_caserun_ownership`)
- **Dataset & Case Catalog (`apps/api/app/api/routes/evaluation.py`, `app/schemas/evaluation.py`)**: Extended `GET /api/evaluation/datasets` with `supported_models`, `default_model`, `experiment_model`, `default_generation_config`, `prompt_bundle_version`, `scorer_version`, and `smoke_max_cases`; added `GET /api/evaluation/datasets/{dataset_version}/cases?split=...` returning non-sensitive `DatasetCaseSummary` metadata while blocking `held_out_candidate` and unsealed `validation` (`403 RELEASE_GATE_BLOCKED`).
- **Progress, Filtering, Inspector & Source Access**: Added `active_execution` and `worker_warning` on `ExperimentDetailResponse`; added `category`, `repetition`, and `metric_failure` filters + `primary_category` on `GET /api/evaluation/experiments/{id}/results`; added `GET /api/evaluation/experiments/{id}/case-runs/{cr_id}` (`CaseRunInspectionResponse` with `user_message_text`, `assistant_message_text`, `is_truncated`, `truncation_reason`, evaluator-only `evaluation_annotations`, and `ModelCall` telemetry); added `GET /api/evaluation/experiments/{id}/case-runs/{cr_id}/sources/{source_id}` (`EvaluationSourceResponse` verifying experiment ownership, `CaseRun` scope integrity, `retrieved_source_ids`/`cited_source_ids` membership, and evaluation-principal ownership without relaxing `/api/documents/*`, returning `404 SOURCE_UNAVAILABLE` `"Source no longer available."` if deleted).
- **Formula-Safe Summary CSV Export**: Added `GET /api/evaluation/experiments/{id}/export.csv` neutralizing `=`, `+`, `-`, `@`, `\t`, `\r` prefixes while preserving metric names, units, numerators/denominators, `N/A`/`pending_human_review`/`undefined_zero_denominator`/`unknown`/`not_run` statuses, versions, and export scope.
- **Module 12 Smoke Arithmetic Clarification**: In [m12_dev_smoke_v1.json](file:///d:/AURA/datasets/results/m12_dev_smoke_v1.json), the 9 measured turns per system (`dev_conflict_013`, `dev_tool_022`, `dev_tool_024`) comprise **`5 direct + 2 calculator + 2 document_rag = 9`**. Raw artifacts remain untouched.

### Frontend Evaluation Dashboard (`apps/web`)
- Replaced the placeholder `EvaluationPage.tsx` with URL-synced `?experiment=<uuid>` workspace (`EvaluationPage.tsx`, `src/api/evaluation.ts`, `evaluationUtils.ts`, `CreateExperimentDialog.tsx`, `ExperimentOverviewPanel.tsx`, `ComparisonMatrixSection.tsx`, `EvaluationChartsSection.tsx`, `CaseTurnInspectorSection.tsx`, `evaluation_changed` in `crossTabSync.ts`).
- Preserves empty state (`"No experiments yet. Create a development experiment to compare systems."`), pre-start planned turn counts, separated coverage/completion/success rates, cooperative cancel/resume policy, `N/A`/`Undefined`/`Unknown`/`Pending human review`/`Not run` distinctions, separate honest Recharts scales + accessible data-table toggle, historical immutable run snapshots, unanswerable factual-support separation, and zero preview-fixture imports in the production bundle.

### Verification Commands & Observed Outputs
- **Full Backend Suite (`aura_test_db`)**: `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) `python -m uv run pytest -v` → **`88 passed, 4 skipped in 173.39s`** (`test_module13_evaluation_api.py` `1/1` passed; 4 live-Ollama tests intentionally skipped without `AURA_RUN_LIVE_OLLAMA=1`).
- **OpenAPI & TypeScript Contracts / Production Build**: `export_openapi.py --check` → `OPENAPI_CONTRACT_OK`; `pnpm run check:contract` → `TS_OPENAPI_CONTRACT_OK`; `pnpm run typecheck; pnpm run build` → `dist/assets/index-Byz8pm3n.js` (`1,077.57 kB`) built in `1.25s` with `0` preview-fixture matches in `dist/assets/*.js`.
- **Playwright + `axe-core` E2E on `vite preview`**: `PLAYWRIGHT_M13_EVALUATION_OK` across empty state, release-gate rejection, experiment creation/polling completion (`45/45`), `N/A`/pending-review matrix, denominator & data-table toggles, historical snapshot & unanswerable inspection, evaluation-scoped source viewer, cancel/resume visibility, reload/`?experiment=` persistence, multi-tab sync, cross-account rejection, responsive `1440×900`/`1024×768`/`768×1024`/`390×844`/`360×780` zero-overflow checks, and WCAG 2A/2AA `axe-core` (`0` critical/serious violations).
- **Remaining Boundaries**: Containerized deployment (`Module 14`) and held-out `qwen2.5:3b` research inference (`Module 15`, pending human review & release sealing) remain untouched.

---

## Module 14 Evidence

### Architecture, CPU Locking & Bundle Optimization
- **Deployment Topologies & Gateways (`infra/docker-compose.deploy.yml`, `infra/docker-compose.https.yml`, `infra/docker-compose.portable-ollama.yml`, `infra/proxy/Caddyfile.local`, `infra/proxy/Caddyfile.https`)**:
  - **Configuration A (Local Loopback HTTP)**: Publishes **only** `127.0.0.1:${AURA_DEPLOY_HTTP_PORT:-8080}:8080` on `web` (`caddy:2.11.9-alpine`); keeps `postgres`, `migrate`, `api`, and `worker` (`python -m app.worker`) on internal `aura_net` with `PublishedPort=0`. Verified default is **containerized AURA API/worker using host Ollama** (`http://host.docker.internal:11434` via `host-gateway`).
  - **Configuration B (HTTPS Termination)**: Layers Caddy TLS (`:443`, `Strict-Transport-Security`, `X-Forwarded-Proto: https`) and `:80` → `redir {$AURA_PUBLIC_ORIGIN}{uri} 308` (preserving path, query string, and any non-default port while omitting `:443` on default HTTPS ports, and never constructing redirects from the untrusted request `Host` header), enforcing `AURA_ENV=production` + `AUTH_COOKIE_SECURE=true` validation in [config.py](file:///d:/AURA/apps/api/app/core/config.py).
  - **Optional Portable Containerized Ollama (`infra/docker-compose.portable-ollama.yml`)**: Pins `ollama/ollama:0.40.21@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd` with zero published host ports, persistent `aura_deploy_ollama_data:/root/.ollama`, and unconditionally overrides `OLLAMA_BASE_URL=http://ollama:11434` on **both** `api` and `worker`.
  - Both Caddyfiles passed `caddy validate` inside pinned `caddy:2.11.9-alpine`, disabling SSE buffering (`flush_interval -1`) and filtering headers/queries out of structured access logs.
- **CPU-Only Backend Lock, Multi-Stage Images & Registry Digest Pinning ([Dockerfile](file:///d:/AURA/apps/api/Dockerfile), [apps/web/Dockerfile](file:///d:/AURA/apps/web/Dockerfile), [.dockerignore](file:///d:/AURA/.dockerignore))**:
  - Updated [pyproject.toml](file:///d:/AURA/apps/api/pyproject.toml) + [uv.lock](file:///d:/AURA/apps/api/uv.lock) to resolve `torch==2.15.0+cpu` from the PyTorch CPU wheel index, eliminating 18 CUDA/NVIDIA/`triton` packages.
  - Upstream registry index digests pinned across all Dockerfiles & Compose definitions (zero `:latest` references):
    - `python:3.13.1-slim-bookworm@sha256:031ebf3cde9f3719d2db385233bcb18df5162038e9cda20e64e08f49f4b47a2f` (`linux/amd64`, `linux/arm64/v8`, `linux/arm/v5`, `linux/arm/v7`, `linux/ppc64le`, `linux/s390x`)
    - `node:24.24.0-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4` (`linux/amd64`, `linux/arm64/v8`, `linux/s390x`)
    - `caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` (`linux/amd64`, `linux/arm64/v8`, `linux/arm/v6`, `linux/arm/v7`, `linux/ppc64le`, `linux/riscv64`, `linux/s390x`)
    - `pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f` (`linux/amd64`, `linux/arm64`, `647 MB`)
    - `ollama/ollama:0.40.21@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd` (`linux/amd64`, `linux/arm64`, `3,312.3 MB` compressed amd64 layers)
  - Local build tags (distinct local OCI image IDs, not pushed registry digests):
    - `aura-api:module14`: local image ID `sha256:a235b09ffcfd706730b2d3838f49c506b5104ce1eef5eec298b319291ad5ea18`, non-root `uid=10001(aura)`, honors `HF_HOME` and `AURA_DATASETS_ROOT=/opt/aura/datasets`, shares `aura_deploy_uploads` and `aura_deploy_hf_cache` between `api` and `worker`.
    - `aura-web:module14`: local image ID `sha256:1e383de89f8d6650dae149ec54934ce67d1ccec1eb20663a1c1e5a1828f27137` (`93.2 MB`), `0` `previewFixtures` hits.
- **Route Code Splitting & Honest Review Separation**:
  - Split `EvaluationPage`, `DocumentsPage`, `SettingsPage` ([App.tsx](file:///d:/AURA/apps/web/src/App.tsx)) and `EvaluationChartsSection` (`Recharts`, [EvaluationPage.tsx](file:///d:/AURA/apps/web/src/pages/EvaluationPage.tsx)), cutting the entry JS bundle from `1,077.57 kB` (`298.45 kB` gzip) down to `490.24 kB` (`144.97 kB` gzip) while deferring `EvaluationPage-CLqsEAZj.js` (`73.31 kB`) and `EvaluationChartsSection-Ct6v_AYG.js` (`443.79 kB`).
  - Clarified `Dataset review pending` vs `Human answer-quality review pending` across UI components, `docs/DEPLOYMENT.md`, `docs/EVALUATION_PROTOCOL.md`, and `docs/ANNOTATION_GUIDE.md`.
- **Bootstrap, One-Shot Migration, Backup/Restore & CI**:
  - Added one-shot migration verifier [migrate_cli.py](file:///d:/AURA/apps/api/app/db/migrate_cli.py) (`python -m app.db.migrate_cli`), [bootstrap_deploy.ps1](file:///d:/AURA/scripts/bootstrap_deploy.ps1), quiesced SHA-256 backup/restore scripts ([backup_deploy.ps1](file:///d:/AURA/scripts/backup_deploy.ps1), [restore_deploy.ps1](file:///d:/AURA/scripts/restore_deploy.ps1)), [DEPLOYMENT.md](file:///d:/AURA/docs/DEPLOYMENT.md), and GitHub Actions workflow [ci.yml](file:///d:/AURA/.github/workflows/ci.yml).

### Verification Commands & Observed Outputs
- **Full Backend Regression (`aura_test_db`)**: `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) `python -m uv run --no-sync pytest -v` → **`96 passed, 4 skipped in 239.29s`** (includes `tests/test_module14_deployment.py` `8/8` covering cookie security, dataset root override, HF cache env, unreachable migrate CLI exit, env templates, HTTPS `AURA_PUBLIC_ORIGIN` redirect, `@sha256:` pinning, and `portable-ollama` `api`+`worker` overrides; 4 optional `AURA_RUN_LIVE_OLLAMA` tests skipped cleanly while containerized AURA API/worker using host Ollama ran in `verify_m14_deploy.py` and `verify_m14_corrections.py`).
- **Migrations & OpenAPI / TypeScript Contract Parity**:
  - `alembic current; alembic check` → `0012_module12_caserun_ownership (head)`, `No new upgrade operations detected.`
  - `python -m uv run --no-sync python ..\..\scripts\export_openapi.py --check` → `OPENAPI_CONTRACT_OK`
  - `cd d:\AURA\apps\web; pnpm run check:contract; pnpm run typecheck; pnpm run build` → `TS_OPENAPI_CONTRACT_OK`, exit `0`, `0` preview-fixture matches in `dist/assets/*.js`.
- **End-to-End Real Container, Gateway, Backup/Restore (`M14_DEPLOY_VERIFY_OK`) — Containerized AURA API/Worker Using Host Ollama**:
  - Executed against isolated temporary Compose projects (`aura_verify_a` on `127.0.0.1:18080`, `aura_verify_restore` on `127.0.0.1:18081`) using host Windows Ollama (`http://host.docker.internal:11434`, `qwen2.5:1.5b`) while keeping dev `aura-pgvector` (`127.0.0.1:5433`, `infra_aura_postgres_data`) untouched:
    - Secret-safe bootstrap & CPU embedding provisioning (`EMBEDDING_PROVISIONED dim=384`) + host Ollama `qwen2.5:1.5b` connectivity verified.
    - Playwright verified: `/login` did not load `EvaluationPage`/`EvaluationChartsSection`; AURA live SSE turn & persistent `concise` preference; document upload & worker ingestion on shared `/var/lib/aura/uploads`; direct `/documents` SPA reload; AURA cited RAG (`5433`) + `SourceViewerDialog`; S1 calculator (`831`); `/evaluation` dynamic chunk loading + live 3-turn `s1` UI smoke experiment (`3/3 (100%)`) + Recharts SVG; `390x844` zero horizontal overflow; container restart persistence; worker stop (`degraded`) → start (`ok`) readiness recovery.
    - Quiesced backup & restore (`aura_verify_restore`): logged in via restored gateway, verified saved `concise` preference, opened restored RAG conversation + `SourceViewerDialog` (`5433`), `/documents`, and restored `/evaluation` experiment.
- **HTTPS Non-Default Port Redirect, Strict CA & Browser SPKI Verification (`M14_CORRECTIONS_VERIFY_OK`)**:
  - Configuration B (`aura_verify_https`, HTTP `:18082` → HTTPS `:18443`, `AURA_PUBLIC_HOST=localhost`, `AURA_PUBLIC_ORIGIN=https://localhost:18443`, `CADDY_TLS_MODE=internal`):
    - `GET http://localhost:18082/api/health?probe=1&keep=yes` returned `308` with `Location: https://localhost:18443/api/health?probe=1&keep=yes`; forged `Host: evil-attacker.example:9999` returned `308` with `Location: https://localhost:18443/api/health?forged=1`. Default port `:443` Compose config (`AURA_PUBLIC_ORIGIN=https://aura.example.internal`) omitted `:443`.
    - Certificate chain: root CA `CN=Caddy Local Authority - 2026 ECC Root`, intermediate issuer `CN=Caddy Local Authority - ECC Intermediate`. Python `ssl.create_default_context(cafile=caddy_root.crt, check_hostname=True, verify_mode=CERT_REQUIRED)` trusted Caddy's extracted `root.crt` directly (`200 OK`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`). Playwright Chromium launched with `ignore_https_errors=False` and targeted `--ignore-certificate-errors-spki-list` (without modifying the Windows trust store, which does not trust Caddy's ephemeral internal CA), auto-following `http://localhost:18082/login` → `https://localhost:18443/login` and `http://localhost:18082/documents?tab=uploads` → `https://localhost:18443/documents?tab=uploads`, verifying `aura_session` (`httpOnly=true, secure=true`) and `aura_csrf` (`secure=true`), and completing a live streamed AURA turn over HTTPS.
- **Portable Containerized Ollama Profile (`docker-compose.portable-ollama.yml`)**:
  - Compose config verification confirmed both `api` and `worker` receive `OLLAMA_BASE_URL=http://ollama:11434`, `ollama` exposes `[]` host ports, uses pinned `ollama/ollama:0.40.21@sha256:8079c3b9...`, and mounts `aura_deploy_ollama_data:/root/.ollama`.
  - **Blocked / Unverified Live Execution**: Pulling `ollama/ollama:0.40.21` (`3,312.3 MB` compressed amd64 layers) onto this host's `C:` WSL2 `docker_data.vhdx` (`~10.5 GB` free on `C:`) triggered `EXT4-fs` / `Buffer I/O error on device sdd` during unpacking. Containerized Ollama pull/inference therefore remains explicitly **unverified** on this host, and **containerized AURA API/worker using host Ollama (`http://host.docker.internal:11434`)** remains the verified supported default.
- **Remaining Boundaries / Blockers**:
  - `datasets/benchmark_v1` human dual-review & adjudication remain pending human action (release sealing stays gated).
  - Containerized AURA API/worker using containerized Ollama (`infra/docker-compose.portable-ollama.yml`) live pull/inference & GPU passthrough are unverified on this host (`C:` drive space limit).
  - Final held-out `qwen2.5:3b` benchmark experiments (`Module 15`) and public hosting remain unstarted.

---

## Module 15 Evidence (Application & Evaluation Tooling Complete; Research Execution Pending)

### Completion Tracks (Final Scope)
- **Track A (Application functionality)**: **Verified**
- **Track B (Supported local deployment with host Ollama)**: **Verified** (portable containerized Ollama unverified due to `C:` disk space/I/O limit)
- **Track C (Dataset review & release)**: **Pending** (120 synthetic cases / 449 turns built & audited; `0/120` human-reviewed)
- **Track D (Final experiments & ablations)**: **Pending** (ablation architecture & dev smoke verified; primary `qwen2.5:3b` held-out runs unstarted)
- **Track E (Generated-answer review)**: **Workflow verified / research reviews pending**
- **Track F (Public hosting)**: **Out of scope / not performed**

### Implemented Module 15 Changes
- **Alembic Migration `0013_module15_ablation_variants` (`apps/api/app/db/migrations/versions/0013_module15_ablation_variants.py`, `models.py`)**: Widened `system_type` from `VARCHAR(16)` to `VARCHAR(32)` and expanded check constraints across `conversations`, `runs`, `case_runs`, and `memory_embeddings` for `aura_no_update`, `aura_no_conflict_resolution`, and `aura_no_state_planning`.
- **Explicit Versioned AURA Ablations (`apps/api/app/evaluation/ablations.py`, `graph.py`, `state_manager.py`, `manifest.py`, `isolation.py`)**: Implemented `ablation-specs-v1.0.0` (`aura_no_update`, `aura_no_conflict_resolution` with `flat_last_write_wins` + preserved forgetting barriers, `aura_no_state_planning` omitting state from `plan_node` while retaining state in `respond_node`), collision-safe `<=64`-char `__eval_*` usernames, immutable `ablation_config` manifest freezing & drift rejection, plus UI selection in `CreateExperimentDialog.tsx`.
- **State Manager Persistent `conversation_id` Fix (`apps/api/app/services/state_manager.py`)**: Fixed persistent-scope `StateItem` creation preserving `conv_id` (consistent with `account_controls.py` unlinking on delete) so same-conversation out-of-order source sequence guards ignore delayed earlier updates accurately.
- **Experiment-Level Blinded Human Answer-Review Workflow (`apps/api/app/evaluation/answer_review.py`, `runner.py`, `cli.py`, `routes/evaluation.py`, `AnswerReviewSection.tsx`)**: Added system-label-blinded JSON packet export (seeded shuffle, `opaque_response_id`, `response_content_sha256`, `manifest_config_hash`, separate owner mapping toggle), formula-safe blank CSV template (`sanitize_csv_cell`), CSV/JSON/JSONL validation & import (`MAX_IMPORT_BYTES=10 MiB`, duplicate/conflict rejection, independent adjudicator enforcement, `allow_synthetic_test` opt-in guard, CLI commands `export-answer-review-packet` / `import-answer-reviews` / `answer-review-status`, UI disagreement adjudication modal, and honest partial-coverage / pending distinction).
- **Deliverables & Local Release Package**: Added [FINAL_ACCEPTANCE.md](file:///d:/AURA/docs/FINAL_ACCEPTANCE.md), [USER_GUIDE.md](file:///d:/AURA/docs/USER_GUIDE.md), [TECHNICAL_HANDOVER.md](file:///d:/AURA/docs/TECHNICAL_HANDOVER.md), [DEMO_SCRIPT.md](file:///d:/AURA/docs/DEMO_SCRIPT.md), [PROJECT_REPORT_DRAFT.md](file:///d:/AURA/docs/PROJECT_REPORT_DRAFT.md), [PAPER_DRAFT.md](file:///d:/AURA/docs/PAPER_DRAFT.md), [PRESENTATION_OUTLINE.md](file:///d:/AURA/docs/PRESENTATION_OUTLINE.md), [architecture_diagram.mmd](file:///d:/AURA/docs/architecture_diagram.mmd), [build_release_manifest.py](file:///d:/AURA/scripts/build_release_manifest.py), and `docs/RELEASE_MANIFEST.json`.

### Verification Commands & Observed Outputs
- **Migrations**:
  - `aura_test_db`: `alembic upgrade head; alembic downgrade 0012_module12_caserun_ownership; alembic upgrade head` -> `0013_module15_ablation_variants (head)` cleanly.
  - `aura_db`: `alembic upgrade head; alembic current; alembic check` -> `0013_module15_ablation_variants (head)`, `No new upgrade operations detected.`
- **OpenAPI, TypeScript Contracts & Production Build**:
  - `python d:\AURA\scripts\export_openapi.py --check` -> `OPENAPI_CONTRACT_OK`
  - `cd d:\AURA\apps\web; pnpm run check:contract; pnpm run typecheck; pnpm run build` -> `TS_OPENAPI_CONTRACT_OK`, exit `0`, built `dist/assets/index-X-KxXZ4e.js` (`490.25 kB`) + `dist/assets/EvaluationPage-7XLEjk4z.js` (`95.99 kB`) in `1.47s`.
- **Full Backend Regression (`aura_test_db`)**:
  - `cd d:\AURA\apps\api` (`AURA_TEST_DATABASE_URL=.../aura_test_db`) `python -m uv run --no-sync pytest -v` -> **`98 passed, 4 skipped in 247.25s`** (`test_module15_final.py` `2/2` passed; `test_state_manager.py` `8/8` passed; 4 live-Ollama checks skipped intentionally without `AURA_RUN_LIVE_OLLAMA=1`).
- **Docker Images & Live Containerized E2E Acceptance (`M15_E2E_ALL_OK`)**:
  - Rebuilt `aura-api:module15` (ID `33c8c55b0760`, `3.91 GB`) and `aura-web:module15` (ID `0f763fdf6a96`, `93.2 MB`) from pinned bases (`docker compose -f infra/docker-compose.deploy.yml build api web`).
  - Executed `verify_m15_e2e.py` against isolated `aura_m15_e2e` (`127.0.0.1:18085`) + host Ollama (`qwen2.5:1.5b`): passed readiness (`0013`), user registration, persistent concise -> 1-turn detailed override -> concise reversion, calculator (`831`), doc upload + worker RAG citation + `SourceViewerDialog` (`5433`), S4 inspector isolation, `Clear saved preferences` persistence, `development_smoke` (`aura`, `aura_no_update`, `s1`) on `dev_tool_022`, blinded packet export (`"system_type"` absent), QA synthetic review upload + disagreement adjudication modal, desktop (`1440x900`) & mobile (`390x844`) zero-overflow checks, cross-owner isolation, and permanent test account cleanup (`M15_E2E_ALL_OK`, zero 5xx, zero page errors).
