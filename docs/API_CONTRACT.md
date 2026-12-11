# AURA API Contract

Base path: `/api`  
Interactive OpenAPI documentation: `/docs` (Swagger UI) and `/redoc` (ReDoc)  
OpenAPI schema JSON: `/openapi.json`

---

## Standard Error Shape

All `4xx` and `5xx` API errors use a consistent structured JSON envelope:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed.",
    "details": [
      {
        "field": "system_type",
        "issue": "Must be one of: aura, s1, s2, s3, s4"
      }
    ],
    "request_id": "req_01J...",
    "timestamp": "2026-12-06T18:30:00Z"
  }
}
```

Common error codes: `bad_request`, `unauthorized`, `forbidden`, `not_found`, `conflict`, `validation_error`, `service_unavailable`, `internal_error`.

---

## Module 0 — Implemented Endpoints

### `GET /api/health`

Establishes **API liveness only**. Does **not** require PostgreSQL, `pgvector`, or Ollama to be running.

#### Response `200 OK`

```json
{
  "status": "ok",
  "liveness_only": true,
  "service": "aura-api",
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-06T18:30:00.123456+00:00",
  "checks": {
    "api": "running",
    "database": "not_checked",
    "ollama": "not_checked"
  },
  "config": {
    "default_model": "qwen2.5:1.5b",
    "experiment_model": "qwen2.5:3b",
    "ollama_base_url": "http://localhost:11434"
  }
}
```

---

## Module 2 — Implemented Readiness Endpoint

### `GET /api/health/ready`

Verifies PostgreSQL connectivity, `pgvector` extension availability, and Alembic migration revision against head (required), and probes local Ollama reachability + configured active model presence without generating or pulling models. Reports `chat_ready` and `chat_availability_detail` separately from component readiness; `embeddings` remains `not_configured` until Module 7.

#### Response `200 OK` (Ready)

```json
{
  "status": "ready",
  "service": "aura-api",
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-07T03:00:00+00:00",
  "chat_ready": false,
  "chat_availability_detail": "Database and Ollama 'qwen2.5:1.5b' are ready; end-to-end chat execution activates in Modules 8-10.",
  "checks": {
    "api": { "status": "ok", "required": true },
    "database": {
      "status": "ok",
      "required": true,
      "connectivity": "ok",
      "pgvector": "ok",
      "migrations": "up_to_date",
      "current_revision": "0003_module4_model_calls_leases",
      "head_revision": "0003_module4_model_calls_leases",
      "detail": "PostgreSQL connection, pgvector extension, and migrations are ready."
    },
    "ollama": {
      "status": "ok",
      "required": false,
      "reachable": true,
      "active_model": "qwen2.5:1.5b",
      "model_installed": true,
      "detail": "Ollama is reachable and 'qwen2.5:1.5b' is installed."
    },
    "embeddings": {
      "status": "not_configured",
      "required": false,
      "model_name": "sentence-transformers/all-MiniLM-L6-v2",
      "dimension": 384,
      "detail": "Embedding runtime arrives in Module 7."
    }
  }
}
```

#### Response `503 Service Unavailable` (Database Prerequisite Missing/Unavailable)

```json
{
  "status": "not_ready",
  "service": "aura-api",
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-06T19:40:29.513977+00:00",
  "checks": {
    "api": { "status": "ok", "required": true },
    "database": {
      "status": "unavailable",
      "required": true,
      "connectivity": "unavailable",
      "pgvector": "not_checked",
      "migrations": "not_checked",
      "current_revision": null,
      "head_revision": "0001_initial_schema",
      "detail": "Database connection could not be established within readiness timeout."
    },
    "ollama": { "status": "not_checked", "required": false },
    "embeddings": {
      "status": "not_configured",
      "required": false,
      "model_name": "sentence-transformers/all-MiniLM-L6-v2",
      "dimension": 384
    }
  }
}
```

---

### Authentication, Sessions & Information Controls (Implemented in Module 3)

Authentication uses server-side PostgreSQL sessions (`sessions`, hashed via SHA-256) delivered in an `HttpOnly` cookie (`aura_session`, `SameSite=Lax`, `Path=/api`, `Secure=true` in production / HTTPS and `false` in local HTTP dev) paired with HMAC-bound double-submit CSRF tokens (`aura_csrf` cookie + `X-CSRF-Token` header) and trusted-origin checks (`Origin`, `Referer`, `Sec-Fetch-Site`). Future authenticated endpoints (chat streaming, uploads, downloads, experiments) must depend on `get_current_user` / `require_authenticated_csrf` and `app/services/ownership.py`.

| Method | Path | Module | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/auth/csrf` | Module 3 | Mint or return session-bound / `'anon'` CSRF token |
| `POST` | `/api/auth/register` | Module 3 | Register local username/password account (`Argon2id`) & start session |
| `POST` | `/api/auth/login` | Module 3 | Authenticate credentials, rotate session, enforce persisted rate limits |
| `POST` | `/api/auth/logout` | Module 3 | Revoke current PostgreSQL session row and clear auth cookies |
| `GET` | `/api/auth/me` | Module 3 | Verify active session (idle + absolute expiry) and return current user + CSRF |
| `GET` | `/api/settings/controls` | Module 3, 10 | Get `state_capture_enabled`, `memory_retention_enabled`, `memory_generation`, and S4 fixed profile |
| `PATCH` | `/api/settings/controls` | Module 3, 10 | Update information controls or S4 fixed profile (`require_authenticated_csrf`) |
| `GET` | `/api/settings/export` | Module 3, 10 | Download owner-scoped JSON export (excludes password/session hashes and internal paths) |
| `DELETE` | `/api/settings/state` | Module 3, 10 | Clear learned preferences (`state_items`, `state_events`, `memory_embeddings`, `runs.effective_state_snapshot`), bump `memory_generation`, and mark old messages ineligible for re-extraction |
| `DELETE` | `/api/settings/account` | Module 3 | Password-verified atomic deletion of user account and all child records across 17 tables |
| `GET` | `/api/conversations` | Module 3, 8 | List owner-scoped conversations (`user_id` filtered) |
| `GET` | `/api/conversations/{conversation_id}` | Module 3, 8 | Read owner-scoped conversation and ordered messages (`404` on missing/cross-owner ID) |
| `DELETE` | `/api/conversations/{conversation_id}` | Module 3, 8 | Delete one conversation + scoped `task`/`turn` state while preserving `persistent` state items |

---

### Model Runtime & Bounded Diagnostics (Implemented in Module 4)

All model endpoints require authentication (`get_current_user`), keep `OLLAMA_BASE_URL` strictly server-configured (never client-supplied), enforce PostgreSQL-backed bounded concurrency (`inference_leases`, default `1` active generation), and persist measured usage onto `runs` (`system_type='diagnostic'`) and `model_calls`.

| Method | Path | Module | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/models/status` | Module 4 | Inspect configured `qwen2.5:1.5b` / `qwen2.5:3b`, Ollama reachability, active digest/capabilities/context metadata, last probe time, and owner's latest diagnostic run |
| `POST` | `/api/models/test` | Module 4 | CSRF- & rate-limit-protected bounded complete **"Model connection test"** (`OLLAMA_DIAGNOSTIC_MAX_TOKENS`) persisted in `runs` + `model_calls` |
| `POST` | `/api/models/test/stream` | Module 4 | CSRF- & rate-limit-protected SSE stream (`started`, `delta`, `completed` / `failed` / `cancelled`) supporting client abort (`Stop`) cancellation and unknown-usage marking (`accounting_complete=false`) |
| `POST` | `/api/conversations` | Module 5 | CSRF-protected creation of an owner-scoped conversation (`aura`, `s1`–`s4`) |
| `GET` | `/api/state` | Module 5 | Resolve effective 6-field state (tier precedence + read-time expiry + overridden persistent provenance), active/overridden items, active task, and capture/retention flags |
| `GET` | `/api/state/events` | Module 5 | Paginated immutable `state_events` audit timeline (`limit`, `offset`, optional `field_key`) strictly owner-scoped |
| `POST` | `/api/state` | Module 5 | CSRF-protected manual preference create/supersede with server-derived priority and optional `Idempotency-Key` replay protection |
| `PATCH` | `/api/state/{state_item_id}` | Module 5 | CSRF-protected optimistic-revision (`expected_revision`) edit returning `409 REVISION_CONFLICT` with `current_revision` on stale writes; optional `Idempotency-Key` |
| `DELETE` | `/api/state/{state_item_id}` | Module 5 | CSRF-protected per-item/key forget with optional `expected_revision`, `StateKeyBarrier` increment, surgical `Run` snapshot scrubbing, and preserved transcripts/`s4_profile_json` |
| `DELETE` | `/api/state/key/{field_key}` | Module 5 | CSRF-protected per-key forget across scopes with `StateKeyBarrier` increment |
| `GET` | `/api/conversations/{conversation_id}/tasks` | Module 5 | List owned tasks inside a conversation newest-first |
| `POST` | `/api/conversations/{conversation_id}/tasks` | Module 5 | CSRF-protected single-active-task start (`409 ACTIVE_TASK_EXISTS` if active task already running) with optional `Idempotency-Key` |
| `POST` | `/api/tasks/{task_id}/end` | Module 5 | CSRF-protected task completion expiring all active task-scoped items and restoring underlying persistent state; optional `Idempotency-Key` |
| `POST` | `/api/extraction/diagnostic/preview` | Module 6 | Authenticated, CSRF- & rate-limit-protected extraction preview (`extract-v2.0.1`) returning 3-stage `stage_trace` (`raw_model`, `validated_repaired`, `final_pipeline`) and recording diagnostic `Run`/`ModelCall` telemetry without mutating `StateItem`, `StateEvent`, `Conversation`, `Message`, or `MemoryEmbedding` |
| `POST` | `/api/extraction/diagnostic/apply` | Module 6 | Authenticated, CSRF-, rate-limit-, & `Idempotency-Key`-protected diagnostic apply persisting `is_diagnostic=true` conversation/message + `system_type='diagnostic'` run and applying via `apply_state_update_batch` |
| `GET` | `/api/documents` | Module 7 | List owner-scoped active uploaded documents, ingestion stages, chunk counts, error metadata, and active/queued job states |
| `POST` | `/api/documents` | Module 7 | CSRF-protected multipart upload (`.txt`, `.md`, `.pdf`, <= 10 MiB) persisting disk object + `Document` + queued `Job` for durable background ingestion |
| `GET` | `/api/documents/{document_id}` | Module 7 | Inspect owner-scoped document status, provenance metadata, and latest job state |
| `GET` | `/api/documents/{document_id}/chunks/{chunk_id}` | Module 7 | Fetch highlighted chunk context, page/line/section provenance, and neighbors for the grounded Source Viewer |
| `GET` | `/api/documents/{document_id}/file` | Module 7 | Stream owner-scoped original uploaded file with safe `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff` headers |
| `POST` | `/api/documents/{document_id}/retry` | Module 7 | CSRF-protected re-queue for `failed` / `cancelled` documents with job fencing bump |
| `POST` | `/api/documents/{document_id}/cancel` | Module 7 | CSRF-protected cooperative cancellation (`cancelled` status + worker job fencing) |
| `DELETE` | `/api/documents/{document_id}` | Module 7 | CSRF-protected document & chunk deletion with durable `storage_cleanups` retry scheduling if file unlink is locked |
| `POST` | `/api/documents/search` | Module 7 | Top-k user-scoped semantic chunk retrieval preview with page/section citations (`memory_eligibility` enforced) |
| `POST` | `/api/documents/ask` | Module 7 | CSRF-protected grounded `document_rag` Q&A (canonical answer-level `cited_source_ids`, single-repair validation, `<DOCUMENT_EVIDENCE>` injection isolation, `rag_outcome`/`failure_reason_code` taxonomy, full `Run`/`ModelCall` telemetry, no state mutation) |
| `POST` | `/api/tools/calculator` | Module 7 | CSRF-protected deterministic allowlisted-AST `calculator` diagnostic evaluation (`0` LLM tokens) |
| `POST` | `/api/chat/turns` | Module 8–9 | CSRF- & rate-limit-protected turn submission (`system_type` in `aura`, `s1`–`s4`; `Idempotency-Key` optional; creates `Conversation` & snapshots `s4_profile_snapshot` when `system_type='s4'`); returns `202 Accepted` or `422 SYSTEM_TYPE_MISMATCH` |
| `POST` | `/api/conversations/{conversation_id}/messages` | Module 8–9 | CSRF- & rate-limit-protected turn submission dispatching `execute_aura_turn` (`aura`) or `execute_baseline_turn` (`s1`–`s4`) (`202 Accepted`; rejects `task_id` with `422 INVALID_SCOPE_REFERENCE` on baselines) |
| `GET` | `/api/conversations/{conversation_id}` | Module 8–10 | Fetch owned conversation (`s4_profile_snapshot`, `s4_profile_version_hash`), paginated chronological `messages` (`limit` 1–200, `before_seq` backward cursor, `total_messages`, `has_older_messages`, `oldest_loaded_seq`, `newest_loaded_seq`), and matching `runs` (`effective_state_snapshot`, `plan_record`, `tool_results`, `context_budget`, `retrieval_result`, cumulative tokens/latency, `done_reason`, `last_event_seq`) |
| `GET` | `/api/runs/{run_id}` | Module 8–9 | Owner-scoped non-destructive snapshot of an AURA or baseline `Run`, `retrieval_result`, `tool_results` (including canonical `cited_source_ids`, `citation_granularity: "answer_level"`, and distinct `rag_outcome` / `failure_reason_code` values `no_relevant_evidence_retrieved`, `evidence_insufficient_for_question`, `generation_failed`, `citation_validation_failed`), `assistant_message`, cumulative telemetry, and `last_event_seq` |
| `GET` | `/api/runs/{run_id}/events` | Module 8–9 | Owner-scoped Server-Sent Events (`text/event-stream`) with `after_seq` cursor replaying executed stages only (`s1`/`s2`/`s4`: `plan → act → respond → finalize`; `s3`: `retrieve → plan → act → respond → finalize`; `aura`: all 7 stages) |
| `POST` | `/api/runs/{run_id}/cancel` | Module 8–9 | CSRF-protected cooperative cancellation preserving partial output, telemetry, and baseline isolation |
| `POST` | `/api/runs/{run_id}/retry` | Module 8–9 | CSRF-protected retry on a failed/cancelled AURA or baseline `Run` (`202` / updated snapshot semantics) incrementing `attempt_count` and preserving original frozen `s4_profile_snapshot` + prior attempt accounting |
| `GET` | `/api/evaluation/datasets` | Module 12–13 | List server-registered candidate and sealed release datasets plus supported models and generation defaults without exposing held-out case text |
| `GET` | `/api/evaluation/datasets/{dataset_version}/cases` | Module 13 | List non-sensitive `DatasetCaseSummary` metadata for `dev` or sealed `validation` splits (`403 RELEASE_GATE_BLOCKED` on `held_out_candidate` or unsealed `validation`) |
| `GET` | `/api/evaluation/experiments` | Module 12 | List paginated owner-scoped experiments |
| `POST` | `/api/evaluation/experiments` | Module 12 | CSRF-, rate-limit-, & `Idempotency-Key`-protected experiment creation enforcing mode/release gates (`development_smoke`, `validation`, `research`), freezing manifest & optional immediate start (`201 Created`) |
| `GET` | `/api/evaluation/experiments/{experiment_id}` | Module 12–13 | Owner-scoped experiment detail, frozen manifest, dual-denominator / `N/A` summary, `active_execution`, and `worker_warning` |
| `POST` | `/api/evaluation/experiments/{experiment_id}/start` | Module 12 | CSRF- & rate-limit-protected transition to `running` queueing `execute_experiment_step` worker execution (`202 Accepted`) |
| `POST` | `/api/evaluation/experiments/{experiment_id}/cancel` | Module 12 | CSRF-protected cooperative cancellation preserving all completed turns and telemetry |
| `POST` | `/api/evaluation/experiments/{experiment_id}/resume` | Module 12 | CSRF- & rate-limit-protected resume enforcing manifest/model/dataset drift checks (`409 EXPERIMENT_DRIFT_DETECTED` on drift) and safe crash recovery |
| `GET` | `/api/evaluation/experiments/{experiment_id}/results` | Module 12–13 | Paginated owner-scoped `CaseRun` turn outcomes filtered optionally by `system_type`, `category`, `case_id`, `repetition`, `status`, or `metric_failure` |
| `GET` | `/api/evaluation/experiments/{experiment_id}/case-runs/{case_run_id}` | Module 13 | Rich owner-scoped turn inspection payload (`user_message_text`, `assistant_message_text`, `is_truncated`, `truncation_reason`, evaluator-only `evaluation_annotations`, `model_calls`) |
| `GET` | `/api/evaluation/experiments/{experiment_id}/case-runs/{case_run_id}/sources/{source_id}` | Module 13 | Evaluation-scoped source passage endpoint verifying experiment ownership, `CaseRun` scope integrity, source membership, and isolated-principal ownership (`404 SOURCE_UNAVAILABLE` if removed) |
| `GET` | `/api/evaluation/experiments/{experiment_id}/export` | Module 12 | Owner-scoped reproducible JSON report download (`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`) |
| `GET` | `/api/evaluation/experiments/{experiment_id}/export.csv` | Module 13 | Formula-safe owner-scoped summary CSV export preserving units, denominators, missing-value states (`N/A`/`pending_human_review`/`undefined_zero_denominator`/`unknown`/`not_run`), versions, and export scope |

---

## Planned Endpoints (Later Modules)

> [!NOTE]
> OpenAPI schema parity is maintained via `python scripts/export_openapi.py --check` (`docs/openapi.json`) and `cd apps/web && pnpm run check:contract` (`apps/web/src/api/schema.generated.ts`). `GET /api/health/ready` also exposes `checks.worker` (`active_workers`, `queued_jobs`, `stale_queued_jobs`, `oldest_queued_seconds`) via `worker_heartbeats` (`0010_module10_worker_heartbeats`).
> The endpoints below are specified as the contract for Modules 11–14 and are **not yet implemented in Modules 0–10**.

### Baseline Chat Systems (Module 9 — Live)

*(All baseline execution paths `s1`–`s4` on `POST /api/chat/turns`, `POST /api/conversations/{conversation_id}/messages`, `GET /api/runs/{run_id}*`, and `ConversationSummary.s4_profile_snapshot`/`s4_profile_version_hash` are now live above.)*

#### Example Live Module 8 Request & Response: `POST /api/conversations/{conversation_id}/messages`

```json
{
  "content": "Keep it brief and use Python code examples. How does cosine similarity work?",
  "task_id": null,
  "selected_document_ids": []
}
```

#### Response: `202 Accepted` (followed by `GET /api/runs/{run.id}/events?after_seq=0` & `GET /api/runs/{run.id}`)

```json
{
  "conversation_id": "91df971a-6104-4658-8e78-acec3e305221",
  "user_message": {
    "id": "msg_101",
    "role": "user",
    "content": "Keep it brief and use Python code examples. How does cosine similarity work?"
  },
  "run": {
    "id": "run_55",
    "system_type": "aura",
    "status": "queued",
    "attempt_count": 1,
    "model_name": "qwen2.5:1.5b",
    "prompt_bundle_version": "aura-prompts-v2.0.0",
    "last_event_seq": 0
  },
  "job_id": "job_55",
  "replayed": false
}
```

### User State Management & Extraction (Module 5–8)

*(Module 5 deterministic state routes `/api/state*`, Module 6 diagnostic extraction routes `/api/extraction/diagnostic/*`, Module 7 document/RAG/calculator routes `/api/documents*` & `/api/tools/calculator`, and Module 8 full 7-stage LangGraph AURA routes `/api/chat/turns`, `/api/conversations/{id}/messages`, and `/api/runs/*` are live above.)*

### Evaluation UI (Module 13 — Live)

*(All Module 12–13 `/api/evaluation/*` endpoints, `/evaluation` interactive dashboard, comparison matrix, Recharts distributions, case/turn inspector, evaluation-scoped source viewer, and JSON/CSV exports are now live above.)*
