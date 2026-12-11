# AURA Engineering & Research Instructions

This file defines persistent development standards for the AURA research chatbot monorepo.

---

## 1. Project Architecture

AURA is structured as a monorepo with strict separation between frontend, backend, datasets, infrastructure, scripts, and documentation (preserving earlier root-level `backend/`, `frontend/`, and `data/` artifacts untouched):

```
apps/
  web/                  # React + TypeScript (strict) + Vite + Tailwind CSS + shadcn/ui + TanStack Query + Recharts
  api/                  # FastAPI + Pydantic + SQLAlchemy + Alembic + LangGraph + Sentence Transformers + Ollama adapter
    app/
      api/routes/       # Versioned HTTP endpoints (/api/*)
      core/             # Environment-validated Pydantic Settings
      schemas/          # Typed API request/response contracts
      db/               # SQLAlchemy models and Alembic migrations (Module 2+)
      services/         # Domain logic, user state manager & model_runs accounting (Module 3+)
      models/           # Shared Ollama adapter, PostgresInferenceCoordinator & context_budget (Module 4+)
      agent/            # LangGraph AURA workflow & baseline pipelines (Module 8–9)
      tools/            # Calculator & document RAG tools (Module 7+)
      evaluation/       # Dataset loader, metrics & experiment runner (Module 11–12)
      worker/           # Background experiment execution worker (Module 12+)
    tests/              # pytest test suite
datasets/               # Versioned evaluation cases and benchmark manifests
infra/                  # Docker Compose (pgvector PostgreSQL, Ollama, services) & deployment configs
scripts/                # PowerShell/Python utility scripts
docs/                   # PROJECT_SPEC.md, API_CONTRACT.md, VERSIONS.md, BUILD_STATUS.md, ACCEPTANCE.md
```

### AURA Turn Pipeline
`extract → update state → retrieve → plan → act → respond → finalize`

### Systems Compared
- **AURA**: Evolving structured user state (6 fields + 9 metadata fields) + precedence resolution + planned retrieval/tools.
- **S1**: Current question only.
- **S2**: Recent conversation history (sliding window).
- **S3**: Retrieved conversation memory (semantic retrieval, no structured state).
- **S4**: Fixed static user profile (no dynamic extraction or updates).

---

## 2. Coding Conventions

### General
- Never commit secrets, `.env` files, API keys, or credentials. Keep `.env.example` strictly to documented placeholders.
- Preserve existing user files unless explicitly refactoring a module's target files.
- Prefer explicit, typed interfaces and deterministic logic over implicit magic.

### Frontend (`apps/web`)
- **TypeScript strict mode** (`"strict": true`, `"noUnusedLocals": true`, `"noUnusedParameters": true`) is mandatory; code must pass `tsc` cleanly.
- Use `pnpm` for all dependency operations (`pnpm-lock.yaml` must stay committed and in sync).
- Keep API calls typed in `src/api/` and routed via `/api` (proxied in Vite dev mode; configurable via `VITE_API_PROXY_TARGET`).
- Use Tailwind CSS v4 CSS-first `@theme` tokens and shadcn/ui component primitives under `src/components/ui/`.
- Do not mock or fabricate evaluation results or backend health status in UI components—display actual API states and explicit error states.

### Backend (`apps/api`)
- Python 3.13+ managed with `uv` (`pyproject.toml` + `uv.lock` committed).
- All configuration comes from `app/core/config.py` (`pydantic-settings`), never hardcoded URLs, ports, or model names.
- Every endpoint requires explicit Pydantic request/response schemas and follows the standard error envelope in `docs/API_CONTRACT.md`.
- Keep `/api/health` strictly as an API liveness check with zero database or Ollama dependency. Readiness checks belong in `/api/health/ready` (Module 2+).
- Enforce `user_id` ownership on all user-scoped queries and mutations once auth is enabled (Module 3+): every route (including future chat streaming, document uploads, downloads, and experiments) MUST use `app/services/ownership.py` helpers and `app/services/memory_eligibility.py` guards rather than bare primary-key lookups.
- Never trust client-supplied `X-Forwarded-For` headers unless peer IP falls within `TRUSTED_PROXY_CIDRS`, never accept wildcard `*` CORS/trusted origins with cookie auth, and never log passwords, session tokens, or CSRF tokens.

---

## 3. Research Invariants (Non-Negotiable)

1. **Equal Model & Budget Parity**: `AURA`, `S1`, `S2`, `S3`, and `S4` MUST use the same configured model (`qwen2.5:1.5b` dev, `qwen2.5:3b` primary experiment), generation parameters, common task instructions, tool definitions (`calculator`, `document_rag`), and context/output ceilings.
2. **Method-Only Memory Difference**: The five systems may differ only in how context/memory is constructed and whether structured state + planning is used.
3. **Versioned AURA Prompts**: Extraction and planning prompts MUST carry explicit semantic versions recorded on every `run`.
4. **Baseline State Isolation**: `S1`–`S4` MUST NEVER read from or write to `state_item` or `state_event`.
5. **Full Token & Latency Accounting**: Every LLM call in a turn (extraction, planning, retries, tool loops, final response) MUST contribute to the `run`'s measured token usage and latency.
6. **Recorded Runs Only**: Evaluation UI and reports MUST read only from actual recorded database runs—never hardcoded or synthetic numbers.
7. **Honest `N/A` Metrics**: Systems without structured state (`S1`–`S4`) MUST report `N/A` (not `0` or imputed values) for internal state metrics.
8. **Reproducibility Metadata**: Every `experiment` and `run` MUST record `dataset_version`, `prompt_bundle_version`, `model_name`, and `generation_config`.

---

## 4. Build and Verification Commands (Windows PowerShell)

> Note: If `uv` is not on your shell `PATH`, invoke it as `python -m uv`.

### Frontend (`apps/web`)
```powershell
cd d:\AURA\apps\web
pnpm install --frozen-lockfile
pnpm run typecheck
pnpm run build
pnpm run dev
```

### Backend (`apps/api`)
```powershell
cd d:\AURA\apps\api
python -m uv sync --frozen
python -m uv run pytest
python -m uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

---

## 5. Recording Completed and Blocked Work

Update `docs/BUILD_STATUS.md` after every module or verification pass:
- Mark a module **Complete** only after every check in `docs/ACCEPTANCE.md` for that module has been executed and observed passing.
- Record **exact commands executed**, **observed outputs/counts**, and **lockfile/version changes** under the module's evidence section.
- If a prerequisite or external service (e.g., Docker, PostgreSQL/pgvector, Ollama, Playwright browser) is unavailable, mark dependent checks as **Blocked** with the exact missing prerequisite or error output—never report an unexecuted check as passed.
