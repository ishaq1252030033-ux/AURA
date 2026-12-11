# AURA Final Presentation Outline (8 Slides)

> **Presentation Accuracy Rule**: Screenshots listed below come from verified real local runs in the artifact directory. All empirical research comparisons remain explicitly marked **Pending Human Review & Final `qwen2.5:3b` Execution**; Module 13/14 UI captures show verified instrumentation & smoke checks, not final held-out scores.

---

### Slide 1 — Problem & Research Question
- **Core Problem**: Small local LLMs lose track of persistent user preferences, break them on temporary overrides, leak erased state, or skip tools inconsistently.
- **Research Question**: Does structured evolving state + precedence resolution + state-driven planning outperform stateless/unstructured baselines (**S1–S4**) at acceptable token/latency cost?
- **Visual**: [architecture_diagram.mmd](file:///d:/AURA/docs/architecture_diagram.mmd) (renderable system overview).

### Slide 2 — AURA vs. Baselines & Ablations (Fair Parity Design)
- **Identical Budget Parity**: Shared Ollama model (`qwen2.5:1.5b` dev / `qwen2.5:3b` experiment), temperature, `num_ctx`, max tokens, tool schemas (`calculator`, `document_rag`), and `PostgresInferenceCoordinator`.
- **5 Core Systems**: `AURA` vs `S1` (Current Q), `S2` (Recent 20), `S3` (Vector Mem), `S4` (Frozen Profile).
- **3 Explicit Module 15 Ablations**: `aura_no_update`, `aura_no_conflict_resolution`, `aura_no_state_planning`.

### Slide 3 — Structured State, Precedence & Information Controls
- **7-Node Pipeline**: `extract -> update_state -> retrieve -> plan -> act -> respond -> finalize`.
- **Precedence Stack**: `turn explicit > task explicit > persistent explicit > inferred` with optimistic revision conflicts and `memory_generation` forgetting barriers preventing old transcripts from resurrecting cleared preferences.
- **Visual**: Verified Settings & Privacy Controls screenshot (`m10_evidence/m10_settings_1440.png`, desktop view).

### Slide 4 — Grounded RAG, Citations & Inspector Transparency
- **Document Ingestion**: Async worker with CPU `all-MiniLM-L6-v2` (384d pgvector cosine search) and token-bounded `chunk-v1.0.0`.
- **Honest Source Provenance**: Distinguishes valid passage citation IDs (`Cited sources` -> `SourceViewerDialog` with physical vs. printed PDF pages) from semantic factual support.
- **Visual**: Verified containerized AURA RAG + Source Viewer (`m14_evidence/m14_gateway_aura_rag.png`).

### Slide 5 — Experiment Runner, Isolation & Release Gates
- **Strict Isolation**: Non-login `__eval_*` evaluation principals scoped to `(experiment, system, case, repetition)` with PostgreSQL FK/trigger constraints.
- **Immutable Manifests & Gates**: `development_smoke` (`dev <= 10` cases), `validation`, and `research` modes reject unreviewed/unsealed datasets and fail cleanly on prompt/digest/ablation drift.

### Slide 6 — Evaluation Dashboard & Comparison Views
- **Self-Explaining Dashboard**: URL-synced `?experiment=` views separating execution coverage vs. completion, honest `N/A` for baseline state metrics, Recharts comparison + accessible tables, case-run telemetry, and formula-safe CSV export.
- **Visual**: Verified containerized Evaluation Dashboard (`m14_evidence/m14_gateway_eval.png` & mobile view `m14_evidence/m14_gateway_mobile_390.png`). *(Caption: Instrument smoke check — not final research results.)*

### Slide 7 — Blinded Human Answer Review & Deployment Readiness
- **Experiment-Level Review**: System-label-blinded JSON packets + formula-safe blank CSVs, stale-hash/manifest validation, disagreement detection, independent third-party adjudication UI, and `[SYNTHETIC TEST]` separation.
- **Local Deployment & Recovery**: Dockerized SPA + Caddy gateway (HTTP loopback + non-default port HTTPS verified via strict CA trust) + one-shot `migrate` + SHA-256 backup/restore (`m14_evidence/m14_https_ca_verified.png`, `m14_evidence/m14_restored_eval.png`).

### Slide 8 — Current Status & Next Research Steps
- **Completed**: Full application (`Modules 0–15`), 3 ablations, blinded review workflow, 120-case candidate dataset (`449` turns, `0` cross-split leaks), local containerized deployment & backup/restore.
- **Pending Human Execution**: Dual human dataset review & release sealing -> primary `qwen2.5:3b` + ablation runs -> blinded dual human answer review & adjudication -> final statistical tables.
- **Out of Scope / Unverified**: Public cloud hosting (not performed); portable containerized Ollama image pull/inference (blocked by host `C:` disk space/I/O limit).
