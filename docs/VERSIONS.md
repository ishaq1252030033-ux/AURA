# AURA Runtime Requirements & Version Matrix

This document records verified runtime prerequisites, compatibility decisions, exact resolved Module 0 lockfile versions, and recorded dependencies for subsequent modules.

---

## 1. Host Environment & Tooling

| Tool / Runtime | Required | Observed in Workspace | Status |
| :--- | :--- | :--- | :--- |
| **Git** | `>=2.40` | `2.49.0.windows.1` | Available |
| **Node.js** | `>=22.22.0` (required by `react-router@8`, `vite@8`) | `v24.12.0` | Available |
| **pnpm** | `>=10` | `12.26.0` | Installed & active |
| **Python** | `3.13.x` | `3.13.1` | Available |
| **uv** | `>=0.10` | `0.13.13` (`python -m uv`) | Installed & active |
| **Docker & Docker Compose** | `Docker Engine` + `Compose v2` (`pgvector/pgvector:0.8.7-pg16`) | Docker Desktop `4.101.0` (`Docker 29.10.1`, `Compose v5.8.1`) | Installed & running |
| **PostgreSQL + pgvector** | PostgreSQL 16+ with `vector` extension | Container `aura-pgvector`: PostgreSQL `16.16` + `pgvector 0.8.7` on `127.0.0.1:5433` (host PostgreSQL 18 on `:5432` intact without `pgvector`) | Running & verified |
| **Ollama** | Local/containerized Ollama runtime | `0.40.21` (`%LOCALAPPDATA%\Programs\Ollama\ollama.exe`) bound to `127.0.0.1:11434` (`OLLAMA_MODELS=D:\OllamaModels`); `qwen2.5:1.5b` (`65ec06548149...`, `Q4_K_M`, 986 MB) & `qwen2.5:3b` (`357c53fb659c...`, `Q4_K_M`, 1.9 GB) pulled & verified on GTX 1650 (4 GB VRAM) | Installed & verified |

---

## 2. Compatibility Decisions

1. **Python 3.13.1 + FastAPI / Pydantic / SQLAlchemy / LangGraph**:
   - Pinned `requires-python = ">=3.13,<3.14"` in `apps/api/pyproject.toml`.
   - `SQLAlchemy 2.1.10` and `Alembic 1.20.1` support Python 3.13 natively.
   - Module 2 installs `sqlalchemy`, `alembic`, `psycopg[binary]`, and `pgvector` directly in `apps/api` runtime dependencies.
   - `Sentence Transformers 6.3.0` (and its PyTorch/Transformers CPU dependency tree), `pypdf 7.3.1`, and `python-multipart 0.0.34` are installed directly in `apps/api` runtime dependencies as of Module 7 (`langgraph` remains under `ai`, `playwright` under `e2e`). Module 7 pins `sentence-transformers/all-MiniLM-L6-v2` revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` (`384` dimensions, CPU-only, exact `pgvector` cosine distance search).
   - Host port `5432` is already occupied by `postgresql-x64-18`, so `infra/docker-compose.yml` pins `pgvector/pgvector:0.8.7-pg16` on loopback `127.0.0.1:5433` by default.
2. **React 19.3 + Vite 8 + Tailwind CSS v4 + TypeScript 7**:
   - `vite@8.4.1` and `@vitejs/plugin-react@6.3.1` require Node `^20.19.0 || >=22.12.0` (satisfied by Node `v24.12.0`).
   - `@tailwindcss/vite@4.3.5` explicitly supports `vite@^8` and uses CSS-first `@theme inline` tokens in `src/index.css` with shadcn/ui conventions (`components.json`, `clsx`, `tailwind-merge`, `class-variance-authority`).
   - `react-router@8.5.3` requires `react>=19.2.7` and `node>=22.22.0` (satisfied by `react@19.3.1` and Node `v24.12.0`).
   - `recharts@3.11.3` supports `react@^19.0.0` (recorded below for Module 13).
3. **Model Configuration**:
   - Development default: `qwen2.5:1.5b` (`OLLAMA_DEV_MODEL`)
   - Primary experiment model: `qwen2.5:3b` (`OLLAMA_EXPERIMENT_MODEL`)
   - Ollama endpoint (`OLLAMA_BASE_URL`, default `http://localhost:11434`) and active model (`OLLAMA_ACTIVE_MODEL`) are validated via `app/core/config.py` (`pydantic-settings`).

---

## 3. Frontend Dependency Matrix (`apps/web`)

### Installed in Module 0–1 (Locked in `apps/web/pnpm-lock.yaml`)

| Package | Specifier | Resolved Version | Role |
| :--- | :--- | :--- | :--- |
| `react` | `^19.3.1` | `19.3.1` | UI library |
| `react-dom` | `^19.3.1` | `19.3.1` | DOM renderer |
| `react-router` | `^8.5.3` | `8.5.3` | Client-side routing |
| `@tanstack/react-query` | `^5.108.6` | `5.108.6` | Server state & health polling |
| `lucide-react` | `^1.88.0` | `1.88.0` | Icons |
| `recharts` | `^3.11.3` | `3.11.3` | Evaluation metric comparison charts (added in Module 1) |
| `clsx` | `^2.1.1` | `2.1.1` | Class merging (shadcn/ui utility) |
| `tailwind-merge` | `^3.7.3` | `3.7.3` | Tailwind class deduplication |
| `class-variance-authority` | `^0.7.1` | `0.7.1` | Component variant styling |
| `typescript` | `^7.0.2` | `7.0.2` | Strict TypeScript compiler |
| `vite` | `^8.4.1` | `8.4.1` | Dev server, `/api` proxy & bundler |
| `@vitejs/plugin-react` | `^6.3.1` | `6.3.1` | React Vite plugin |
| `tailwindcss` | `^4.3.5` | `4.3.5` | Tailwind CSS v4 engine |
| `@tailwindcss/vite` | `^4.3.5` | `4.3.5` | Tailwind v4 Vite integration |
| `@types/react` | `^19.3.3` | `19.3.3` | React TypeScript definitions |
| `@types/react-dom` | `^19.3.0` | `19.3.0` | React DOM TypeScript definitions |
| `@types/node` | `^24.0.0` | `24.19.4` | Node types for `vite.config.ts` |

### Recorded for Later Modules (Frontend)

| Package | Target Module | Latest Verified Version | Role |
| :--- | :--- | :--- | :--- |
| `@playwright/test` | Module 13 / 15 | `1.65.2` | End-to-end browser verification |

---

## 4. Backend Dependency Matrix (`apps/api`)

### Installed in Module 0–2 (Locked in `apps/api/uv.lock`)

| Package | Specifier | Resolved Version | Group | Role |
| :--- | :--- | :--- | :--- | :--- |
| `fastapi` | `>=0.165.2,<0.166.0` | `0.165.2` | runtime | Web framework & OpenAPI |
| `pydantic` | `>=2.14.4,<2.15.0` | `2.14.4` | runtime | Typed data validation |
| `pydantic-settings` | `>=2.16.4,<2.17.0` | `2.16.4` | runtime | Environment-validated config |
| `uvicorn[standard]` | `>=0.55.0,<0.56.0` | `0.55.0` | runtime | ASGI server |
| `sqlalchemy` | `>=2.1.10,<2.2.0` | `2.1.10` | runtime | ORM, engine & session management (Module 2) |
| `alembic` | `>=1.20.1,<1.21.0` | `1.20.1` | runtime | Schema migrations (Module 2) |
| `psycopg[binary]` | `>=3.3.9,<3.4.0` | `3.3.9` | runtime | PostgreSQL 3 driver (Module 2) |
| `pgvector` | `>=0.5.1,<0.6.0` | `0.5.1` | runtime | Vector column & cosine distance (Module 2) |
| `argon2-cffi` | `>=25.1.0,<26.0.0` | `25.1.0` | runtime | OWASP Argon2id password hashing (`argon2-cffi-bindings==26.2.0`) (Module 3) |
| `httpx` | `>=0.29.0,<0.30.0` | `0.29.0` | runtime / dev / ai | Shared Ollama async HTTP adapter & FastAPI `TestClient` (Module 4+) |
| `sentence-transformers` | `>=6.3.0,<7.0.0` | `6.3.0` | runtime | Local dense CPU embeddings (`sentence-transformers/all-MiniLM-L6-v2`, rev `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, 384d; pulls `torch==2.15.0`, `transformers==5.26.0`, `tokenizers==0.23.3`, `huggingface-hub==2.6.0`, `httpx2==2.18.0`) (Module 7) |
| `pypdf` | `>=7.3.1` | `7.3.1` | runtime | Isolated subprocess PDF text & page-label extraction (Module 7) |
| `python-multipart` | `>=0.0.34` | `0.0.34` | runtime | FastAPI multipart file upload parsing (Module 7) |
| `langgraph` | `>=1.2.25,<1.3.0` | `1.2.25` | runtime | 7-stage AURA `StateGraph` orchestration (`langchain-core==1.9.1`, `langgraph-checkpoint==4.3.2`) (Module 8) |
| `pytest` | `>=9.2.0,<10.0.0` | `9.2.0` | dev | Test runner |

### Database Container Image (`infra/docker-compose.yml`)

| Service | Pinned Image | Port Binding | Volume |
| :--- | :--- | :--- | :--- |
| `postgres` | `pgvector/pgvector:0.8.7-pg16` | `127.0.0.1:5433:5432` | `aura_postgres_data` |

### Recorded & Locked for Later Modules (`apps/api/pyproject.toml` Extras)

| Package | Extra Group | Target Module | Locked Version | Role |
| :--- | :--- | :--- | :--- | :--- |
| `playwright` | `e2e` | Module 6, 7, 8, 9, 10, 13 | `1.65.3` | Python browser UI verification (`python -m uv sync --frozen --extra e2e`) |

---

## 5. Protocol, Migration & Baseline Contract Versions (Module 9–10)

| Component | Identifier / Revision | Role |
| :--- | :--- | :--- |
| Database Schema Head | `0010_module10_worker_heartbeats` | Adds `worker_heartbeats` liveness table for queue/worker readiness (`0009` added `conversations.s4_profile_snapshot` & `s4_profile_version_hash`) |
| OpenAPI & TS Contract | `docs/openapi.json` -> `apps/web/src/api/schema.generated.ts` | Deterministic OpenAPI 3.1 export & AST-free TS type generator (`pnpm run check:contract`) |
| Frontend Accessibility Audit | `axe-core` `4.14.1` (`devDependency`) | Automated WCAG 2.0 A/AA contrast & ARIA checks in Playwright E2E |
| Benchmark Case & Release Schemas (Module 11) | `eval-case-v1.0.0`, `eval-manifest-v1.0.0`, `eval-release-v1.0.0` | Versioned multi-turn benchmark (`aura-benchmark-v1.0.0-candidate`: `120` cases, `449` turns, `9` split-isolated fictional fixtures; `origin=synthetic`, pending human review) |
| Shared Response Template | `respond-v1.0.2` | Shared across AURA & `S1`–`S4` (`num_ctx=6144`, `num_predict=2048`, `temperature=0.2`, `seed=42`; required canonical `cited_source_ids` & RAG failure taxonomy) |
| Shared Planner Schema | `plan-v1.0.0` / `plan-schema-v1.0.0` | Shared tool routing (`calculator`, `document_rag`, `direct`, `clarification`) |
| Baseline Prompt Bundle | `base-v1.0.0` | Recorded on baseline `Run.prompt_bundle_version` as `base-v1.0.0/{system}/respond-v1.0.2` |
| Baseline Context Policies | `s1-ctx-v1.0.0`, `s2-ctx-v1.0.0`, `s3-ctx-v1.0.0`, `s4-ctx-v1.0.0` | Method-only context specs for `S1`–`S4` |
| S4 Profile Snapshot Schema | `s4-profile-v1.0.0` | Canonical fields & SHA-256 hash frozen at S4 conversation creation |
