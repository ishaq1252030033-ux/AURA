# AURA Project Report (Draft — Pre-Research-Evaluation Release)

> **Release Status Notice**: Application engineering, evaluation runner, blinded human answer-review workflow, ablation mechanisms, and local containerized deployment (**Modules 0–15**) are complete and locally verified. **Final research findings remain `[PENDING RESEARCH EXECUTION]`** because the 120-case candidate dataset (`aura-benchmark-v1.0.0-candidate`) is awaiting independent human review/sealing, final held-out `qwen2.5:3b` experiments have not yet been run, and generated-answer human rubric evaluations have not been executed. Public domain hosting is out of scope for the local research deliverable.

---

## Abstract
AURA (*Adaptive User-state Research Assistant*) is a reproducible research workbench designed to evaluate whether maintaining an evolving, schema-constrained structured user state with server-side precedence resolution and state-aware planning improves multi-turn preference adherence, context consistency, and tool selection over stateless or unstructured baselines (**S1–S4**) under equal small-model (`qwen2.5:1.5b` / `qwen2.5:3b`) and context/output budgets. All five chat systems and three architectural ablations share one FastAPI/LangGraph/Worker stack backed by PostgreSQL + pgvector, SentenceTransformers embeddings, and local Ollama inference.

---

## 1. System Architecture & Engineering Scope
- **Frontend**: React 19 + TypeScript (strict mode) + Vite + Tailwind CSS + TanStack Query + Recharts, validated against FastAPI OpenAPI (`docs/openapi.json`) via automated type generation (`pnpm run check:contract`).
- **Backend & Durable Execution**: FastAPI API + Postgres-backed background worker (`python -m app.worker.document_worker`), enforcing CSRF-protected HttpOnly session auth, ownership checks, hard erasure (`clear_saved_preferences` with `memory_generation` incrementing), bounded inference coordination (`PostgresInferenceCoordinator`), and lease/heartbeat fencing.
- **AURA Pipeline**: Seven typed LangGraph nodes: `extract -> update_state -> retrieve -> plan -> act -> respond -> finalize`.
- **Canonical State & Precedence**: Six validated preference/context fields (`answer_length`, `language`, `example_style`, `knowledge_level`, `current_goal`, `urgency`) resolved deterministically by:
  1. Current-turn explicit override
  2. Current-task explicit override
  3. Latest explicit persistent preference
  4. Eligible inferred preference (cannot override explicit values)
- **Tools & Grounded RAG**: Safe deterministic `calculator` (`ast` evaluator) and `document_rag` using CPU `sentence-transformers/all-MiniLM-L6-v2` (384d cosine search, `chunk-v1.0.0`) with strict cited-ID validation (`SourceViewerDialog` provenance).
- **Local Container Deployment**: Multi-stage Docker images (`aura-api`, `aura-web`), internal database/worker isolation (`infra/docker-compose.deploy.yml`), Caddy loopback HTTP and HTTPS configurations, pinned upstream registry digests, and quiesced SHA-256 backup/restore verification.

---

## 2. Experimental Design, Baselines & Ablations
- **Baselines (Non-Stateful, State Metrics Reported as `N/A`)**:
  - **S1**: Current user question (+ selected docs only)
  - **S2**: Sliding window of up to 20 chronological eligible prior messages
  - **S3**: Top-k vector-retrieved prior conversation messages (exact pgvector cosine search)
  - **S4**: Creation-time frozen static user profile snapshot (`S4ProfileSnapshot`)
- **Explicit AURA Ablations (`ablation-specs-v1.0.0`, Module 15)**:
  - `aura_no_update`: Retains initial structured state, retrieval, and state-driven planning while skipping extraction and state writes.
  - `aura_no_conflict_resolution`: Retains extraction and forgetting barriers while replacing precedence tiers with flat last-write-wins overwrites.
  - `aura_no_state_planning`: Retains extraction and precedence updates for final response generation while withholding structured state from the planner (`plan_node`).
- **Research Dataset (`aura-benchmark-v1.0.0-candidate`)**:
  - `120` synthetic candidate cases / `449` user turns: `dev` (`30` cases / `112` turns), `validation` (`30` cases / `112` turns), `held_out_candidate` (`60` cases / `225` turns) spanning 7 behavioral categories, with zero cross-split leakage verified by `leakage-audit`.

---

## 3. Preliminary Development Smoke Observations (Not Final Research Evidence)
All measurements recorded prior to human dataset sealing are strictly **development smoke observations** (`qwen2.5:1.5b`, unreviewed dev subset) used only to verify pipeline parity and instrumentation:
- **Baseline 5-System Integrated RAG Check (`dev_baselines_smoke_v2_results.json`, `qwen2.5:1.5b`)**:
  - Answerable question (`turn_5_document_rag`): `5/5` systems (`s1`, `s2`, `s3`, `s4`, `aura`) produced valid cited answers referencing `"5433"` with `repair_count=0` and verified viewer provenance.
  - Unanswerable check (`turn_5b_document_unanswerable`): `s1`–`s4` abstained cleanly (`no_relevant_evidence_retrieved`); `aura` retrieved a weakly matching chunk (`cos=0.292825 >= 0.25`), stated `"The root database password is not specified in the document."`, yet flagged `sufficient_evidence=true` (`factual_support_check=False`) — illustrating that citation-ID validity checks provenance, not semantic entailment.
- **Module 12 3-Case Runner Smoke (`m12_dev_smoke_v1.json`, `45/45` turns, `qwen2.5:1.5b`)**:
  - `s1`: `6,631` tokens (`3,347.33 ms` mean), `s2`: `8,000` tokens (`3,811.67 ms`), `s3`: `6,517` tokens (`3,233.44 ms`), `s4`: `8,354` tokens (`3,695.11 ms`), `aura`: `25,717` tokens (`7,220.11 ms`); all `5` systems achieved `9/9` tool selection and `2/2` calculator exactness on those 3 dev cases (`5 direct + 2 calculator + 2 document_rag`).
  - A regex false-rejection bug uncovered on `dev_conflict_013` / `dev_tool_022` during `m12_dev_smoke_v1` (`4/9` state accuracy) was isolated, tightened (`_NEGATED_META_DIRECTIVE_RE`), and verified on isolated re-run [m12_dev_conflict_013_repro_v2.json](file:///d:/AURA/datasets/results/m12_dev_conflict_013_repro_v2.json) (`3/3` state accuracy, `3/3` conflict resolution), while preserving the original `m12_dev_smoke_v1.json` artifact unchanged.

---

## 4. Final Empirical Results & Conclusion Status
- **Dataset Sealing**: `[PENDING HUMAN DUAL REVIEW]` — `0/120` cases human-reviewed; `held_out_candidate` remains sealed against inference.
- **Primary `qwen2.5:3b` Comparison (`AURA` vs `S1–S4` vs Ablations)**: `[PENDING RESEARCH EXECUTION]`
- **Generated-Answer Human Rubric & Inter-Rater Adjudication (`answer-rubric-v1.0.0`)**: `[PENDING HUMAN ANSWER REVIEW]`

Upon executing the 8-step research handoff checklist in [TECHNICAL_HANDOVER.md](file:///d:/AURA/docs/TECHNICAL_HANDOVER.md), replace the pending markers above with exact exported experiment manifests, confidence intervals/denominators, and adjudicated human rubric tables.
