# AURA — Adaptive User-aware Reasoning Assistant

AURA is a research chatbot that maintains an evolving, structured user state and uses it to guide response style, memory retrieval, and tool selection, evaluated against four baseline architectures (`S1`–`S4`).

> **Note:** Earlier prototype files (`backend/`, `frontend/`, root `docker-compose.yml`, scratch patch scripts, and extension hook artifacts) were archived outside the active repository. Active monorepo development lives under `apps/`, `datasets/`, `infra/`, `scripts/`, and `docs/`, while `data/uploads/` serves default local upload storage and any legacy root `.env` stays ignored and separate from `infra/.env`.

---

## Repository Structure

```
AURA/
├── apps/
│   ├── web/            # React + TypeScript + Vite + Tailwind CSS + shadcn/ui + TanStack Query
│   └── api/            # FastAPI + Pydantic + SQLAlchemy/Alembic + LangGraph + Ollama adapter
├── datasets/           # Versioned benchmark datasets (Module 11+)
├── infra/              # Docker Compose for PostgreSQL+pgvector & Ollama (Module 2+)
├── scripts/            # Utility scripts
├── docs/               # Specifications, API contract, version matrix, build status, acceptance
├── AGENTS.md           # Engineering conventions & research invariants
└── .env.example        # Documented environment variable template
```

---

## Documentation

- [Project Specification](docs/PROJECT_SPEC.md) — Screens, 7-stage AURA pipeline, state schema, precedence rules, domain model, research invariants
- [API Contract](docs/API_CONTRACT.md) — Implemented Module 0 `/api/health` endpoint, error envelope, and planned endpoints
- [Versions & Compatibility](docs/VERSIONS.md) — Verified runtime and dependency versions
- [Build Status](docs/BUILD_STATUS.md) — Module 0–15 tracker and verification evidence
- [Acceptance Criteria](docs/ACCEPTANCE.md) — Observable checks per module
- [Evaluation Protocol](docs/EVALUATION_PROTOCOL.md) — Metric formulas, denominators, `N/A` baseline rule, efficiency contracts, and rubric guide (Module 11)
- [Annotation Guide](docs/ANNOTATION_GUIDE.md) — Dual-reviewer verification, adjudication, and dataset release workflow (Module 11)
- [Deployment Runbook](docs/DEPLOYMENT.md) — Local/HTTPS container topologies, provisioning, migrations, and quiesced backup/restore (Module 14)
- [User Guide](docs/USER_GUIDE.md) & [Technical Handover](docs/TECHNICAL_HANDOVER.md) — End-user manual, maintenance, and 8-step research handoff checklist (Module 15)
- [Final Acceptance Matrix](docs/FINAL_ACCEPTANCE.md) — 6-track requirement-to-evidence sign-off and boundaries (Module 15)
- [Engineering Instructions](AGENTS.md) — Coding standards and verification commands

---

## Module 0 Setup & Run Commands (Windows PowerShell)

### Prerequisites
- **Node.js** `24.12.0` + **pnpm** `12.26.0`
- **Python** `3.13.1` + **uv** `0.13.13` (`python -m uv` if `uv` is not on `PATH`)
- **Database (Module 2+)**: Docker Desktop + Docker Compose (`pgvector/pgvector:0.8.7-pg16` on `127.0.0.1:5433`), or an external PostgreSQL instance with `pgvector` configured via `DATABASE_URL`
- **Model Runtime (Module 4+)**: Ollama with `qwen2.5:1.5b` & `qwen2.5:3b`

### 1. Environment File
Copy `.env.example` to `infra/.env` (gitignored) so Compose and the backend share matching settings without touching the preserved root `.env`:

```powershell
Copy-Item .env.example infra\.env
```

### 2. Start PostgreSQL + pgvector & Run Migrations (Module 2+)

Always pass `--env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml` explicitly so Compose reads the dedicated `infra/` configuration cleanly without using any legacy root `.env`:

```powershell
# Start database (bound to 127.0.0.1:5433)
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml up -d postgres
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml ps

# Apply Alembic migrations
cd d:\AURA\apps\api
python -m uv run alembic upgrade head
python -m uv run alembic current

# Stop database without deleting stored data (use `down -v` only to wipe volume)
docker compose --env-file d:\AURA\infra\.env -f d:\AURA\infra\docker-compose.yml stop postgres
```

### 2b. Start Local Ollama Service (Module 4+)

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
$env:OLLAMA_MODELS = "D:\OllamaModels"
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve
```

Verify installed models (`qwen2.5:1.5b` and `qwen2.5:3b`):

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" list
```

### 3. Start Backend (`apps/api`)

```powershell
cd d:\AURA\apps\api
python -m uv sync --frozen
python -m uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- API Liveness: `http://127.0.0.1:8000/api/health`
- Swagger Docs: `http://127.0.0.1:8000/docs`

### 4. Start Frontend (`apps/web`)

In a second PowerShell terminal:

```powershell
cd d:\AURA\apps\web
pnpm install --frozen-lockfile
pnpm run dev
```

- Frontend UI: `http://127.0.0.1:5173` (proxies `/api/*` to `http://127.0.0.1:8000`)

### 4b. Accounts & Security (Module 3+)
- No default public credentials are shipped; register a local username/password account at `/register` (`AUTH_REGISTRATION_ENABLED=true` by default, passwords 10–1024 chars with Argon2id hashing).
- Sessions use `HttpOnly` server-side cookies (`aura_session`, SHA-256 hashed in PostgreSQL) with double-submit session-bound CSRF (`X-CSRF-Token`) and trusted-origin checks (`AUTH_TRUSTED_ORIGINS`).
- Set a strong random `AUTH_SECRET_KEY` (>=32 chars) and `AUTH_COOKIE_SECURE=true` (automatic when `AURA_ENV=production`) before any HTTPS deployment.

### 4c. Extraction Diagnostic & Dev Evaluation (Module 6+)
- **Settings UI Diagnostic**: Signed-in users can open `/settings` → **Extraction diagnostic** to run **Preview extraction** (no state, message, or memory mutation) or **Apply diagnostic** (creates a labeled `is_diagnostic=true` conversation/message and `system_type="diagnostic"` run through the normal state-manager orchestrator and refreshes `/aura` Inspector).
- **Dev Extraction Benchmark (`44` cases in `datasets/dev_extraction_v1.jsonl` + `12` unseen regression cases in `datasets/dev_extraction_regression_v2.jsonl`, distinct from Module 11 held-out evaluation)**:
  ```powershell
  cd d:\AURA\apps\api
  python -m uv run python ..\..\scripts\eval_extraction_dev.py --model qwen2.5:1.5b --dataset ..\..\datasets\dev_extraction_v1.jsonl --out ..\..\datasets\dev_extraction_v1_results_v2_1_5b.json --baseline ..\..\datasets\dev_extraction_v1_results.json
  ```
  Supports `--model`, `--dataset`, `--out`, and `--baseline none|<path>`, reporting 3 traceable stages (`raw_model`, `validated_repaired`, `final_pipeline`). Requires local Ollama (`127.0.0.1:11434`, `qwen2.5:1.5b` / `qwen2.5:3b`) and `aura_test_db`.

### 4d. Document Ingestion Worker & Dev Retrieval Evaluation (Module 7+)
- Start the durable background worker in an additional PowerShell terminal to process uploaded `.txt`, `.md`, and `.pdf` documents and `storage_cleanups` sweeps:
  ```powershell
  cd d:\AURA\apps\api
  python -m uv run python -m app.worker
  ```
- Signed-in users can upload, monitor, cancel/retry, search, inspect cited sources, ask grounded RAG questions, and test the `calculator` diagnostic in `/documents` and `/settings`.
- Run the CPU embedding + retrieval + RAG dev calibration benchmark (`datasets/dev_retrieval_corpus_v1.json` -> `datasets/dev_retrieval_v1_results.json`):
  ```powershell
  cd d:\AURA\apps\api
  python -m uv run python ..\..\scripts\eval_retrieval_dev.py --out ..\..\datasets\dev_retrieval_v1_results.json
  ```

### 4e. Five-System Smoke Comparison (Module 9+)
- All five chat pipelines (`AURA` plus baselines `S1`–`S4`) run against PostgreSQL, Ollama, and `python -m app.worker` using identical model/generation/tool parity:
  ```powershell
  cd d:\AURA\apps\api
  python -m uv run python d:\AURA\scripts\eval_baselines_smoke.py
  ```
  Outputs raw per-turn traces, tool selections, tokens, latency, and `ModelCall` telemetry to `datasets/dev_baselines_smoke_v1_results.json` using disposable test accounts in `aura_test_db` (kept separate from Module 11–13 research evaluation).

### 4f. Durable Experiment Runner & Evaluation Dashboard (Module 12–13)
- Reproducible multi-turn benchmark experiments execute sequentially across isolated non-login evaluation principals via worker job `execute_experiment_step`, the `/evaluation` web dashboard, and owner-scoped `/api/evaluation/*` endpoints or CLI:
  ```powershell
  cd d:\AURA\apps\api
  python -m uv run python -m app.evaluation run-experiment --owner-username <username> --name "Smoke Run" --mode development_smoke --split dev --case-ids dev_conflict_013 dev_tool_022 dev_tool_024 --execute-inline --out-export ..\..\datasets\results\m12_dev_smoke_v1.json
  ```
  Supports `development_smoke` (`dev` split only), `validation` / `research` (requires human-reviewed & sealed dataset release), `experiment-status`, `cancel-experiment`, `resume-experiment`, and `export-experiment` (plus interactive matrix, charts, turn inspector, source viewer, and formula-safe CSV export at `/evaluation`).

### 4g. Containerized Deployment & Backup/Restore (Module 14–15)
- Isolated container stacks (`infra/docker-compose.deploy.yml` and `infra/docker-compose.https.yml`) run pinned `pgvector/pgvector:0.8.7-pg16@sha256:...`, one-shot `migrate` (`python -m app.db.migrate_cli`), CPU-only `aura-api:module15`, worker (`python -m app.worker`), and Caddy 2 gateway `aura-web:module15` without touching local development PostgreSQL (`5433`) or legacy root files.
- **Supported Verified Default**: Containerized AURA API/worker using host Ollama (`http://host.docker.internal:11434`). Optional portable containerized Ollama (`infra/docker-compose.portable-ollama.yml`, `ollama/ollama:0.40.21@sha256:...`) configures both `api` and `worker` to `http://ollama:11434`, with live pull/execution currently unverified on this host due to `C:` disk headroom.
- Bootstrap secrets cleanly without printing them, provision the pinned CPU embedding snapshot, and verify host Ollama connectivity once before startup:
  ```powershell
  cd d:\AURA
  powershell -ExecutionPolicy Bypass -File scripts/bootstrap_deploy.ps1 -EnvFile infra/.env.deploy
  docker compose --env-file infra/.env.deploy -f infra/docker-compose.deploy.yml up -d
  ```
  See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for Configuration B HTTPS termination (`Caddyfile.https`, `AURA_PUBLIC_ORIGIN`), `scripts/backup_deploy.ps1`, and `scripts/restore_deploy.ps1`.

### 5. Run Verification Checks

```powershell
# Backend unit tests (integration tests run when AURA_TEST_DATABASE_URL points to a disposable test DB)
cd d:\AURA\apps\api
python -m uv run pytest -v

# Frontend strict typecheck, OpenAPI contract drift check, and production build
cd d:\AURA\apps\web
pnpm run check:contract
pnpm run build

# Consolidated Module 10 Playwright A-L + axe-core production E2E suite
d:\AURA\apps\api\.venv\Scripts\python.exe d:\AURA\scripts\verify_module10_acceptance.py
```
