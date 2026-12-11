# AURA Final Acceptance & Requirement-to-Evidence Matrix

**Assessment Date**: 2026-12-12  
**Current Alembic Migration Head**: `0013_module15_ablation_variants`  
**VCS State**: Distributed outside Git (`git_available: false`); file integrity anchored via SHA-256 manifest (`docs/RELEASE_MANIFEST.json`).

---

## 1. Completion Track Summary (Honest Separation)

| Track | Description | Status | Honest Summary |
| :---: | :--- | :--- | :--- |
| **A** | **Application Functionality** | **Verified** | Full auth/CSRF/erasure, 6-field precedence state manager, clause-validated extraction, 384d CPU RAG & AST calculator, LangGraph AURA + S1–S4 + 3 ablations, experiment runner & dashboard, and blinded human answer-review workflow all pass backend tests, OpenAPI/TS checks, production SPA build, and live containerized E2E. |
| **B** | **Supported Local Deployment** | **Verified** *(Host Ollama)* | Containerized PostgreSQL + pgvector, one-shot `migrate`, API, worker, and Caddy HTTP/HTTPS gateways verified end-to-end against host Ollama (`127.0.0.1:11434`, `qwen2.5:1.5b` + `qwen2.5:3b`) and backup/restore (`M14_DEPLOY_VERIFY_OK`, `M14_CORRECTIONS_VERIFY_OK`, `M15_E2E_ALL_OK`). Optional portable containerized Ollama profile (`docker-compose.portable-ollama.yml`) remains **Unverified** on live pull/inference due to `C:` drive disk I/O limit. |
| **C** | **Dataset Review and Release** | **Pending** | 120 synthetic candidate cases / 449 turns + 9 split fixtures pass validation & leakage audits (`aura-benchmark-v1.0.0-candidate`). Dual independent human dataset review, adjudication, and `seal-release` remain **pending human action** (`0/120` reviewed; held-out gates enforced). |
| **D** | **Final Experiments & Ablations** | **Pending** *(Mechanisms Verified)* | Ablation code (`aura_no_update`, `aura_no_conflict_resolution`, `aura_no_state_planning`), parity manifests, and dev-smoke instrumentation (`m12_dev_smoke_v1.json`, `m15_e2e`) are verified. Final primary `qwen2.5:3b` runs on sealed `validation` / `held_out` splits have **not been executed**. |
| **E** | **Generated-Answer Review** | **Workflow Verified / Reviews Pending** | Export of blinded packets (`opaque_response_id`, shuffled order, no `system_type`), blank CSV templates, import validation (hashes/revisions/independence/formula neutralization/synthetic gating), disagreement UI, and adjudication CLI verified via backend suite + E2E with disposable synthetic test records (deleted afterward). Real human scoring awaits Track D runs. |
| **F** | **Public Hosting** | **Out of Scope / Not Performed** | No public hosting, domain registration, DNS setup, or public CA TLS deployment performed. Local Caddy HTTPS verified strictly with Caddy's internal test CA (`caddy_root.crt` in Python / targeted SPKI allowlist in Playwright without altering OS trust stores). |

---

## 2. Final Requirement-to-Evidence Matrix

| Requirement Area | Implementation Locations | Verification Evidence | Status | Remaining Action |
| :--- | :--- | :--- | :--- | :--- |
| **Auth, Sessions, CSRF & Erasure** | `apps/api/app/services/auth.py`, `account_controls.py`, `ownership.py` | `test_auth_and_controls.py`, `test_erasure_regression.py`, `test_ownership_helpers.py`, `verify_m15_e2e.py` | **Verified** | None |
| **Ollama Adapter, Accounting & Coordination** | `apps/api/app/models/ollama_adapter.py`, `coordinator.py`, `context_budget.py` | `test_ollama_adapter.py`, live host Ollama runs in `verify_m15_e2e.py` | **Verified** | None |
| **State Manager & Precedence Stack** | `apps/api/app/services/state_manager.py`, `apps/api/app/schemas/state.py` | `test_state_manager.py` (including persistent `conv_id` & TTL/order fix verified) | **Verified** | None |
| **Preference Extraction & Rescue** | `apps/api/app/extraction/` (`service.py`, `validator.py`, `contracts.py`) | `test_extraction.py`, `m12_dev_conflict_013_repro_v2.json` | **Verified** | None |
| **CPU Embeddings, RAG & Calculator** | `apps/api/app/retrieval/`, `apps/api/app/tools/` | `test_retrieval_and_memory.py`, `test_documents_and_worker.py`, `test_rag_citations_chat.py`, `verify_m15_e2e.py` | **Verified** | None |
| **AURA 7-Node Graph & S1–S4 Baselines** | `apps/api/app/agent/graph.py`, `apps/api/app/baselines/` | `test_aura_pipeline.py`, `test_baseline_boundaries.py`, `verify_m15_e2e.py` | **Verified** | None |
| **Explicit AURA Ablations (Module 15)** | `apps/api/app/evaluation/ablations.py`, `graph.py`, `state_manager.py`, `manifest.py`, migration `0013` | `test_module15_ablation_variants_real_runner_and_isolation`, `verify_m15_e2e.py` (`aura_no_update`) | **Verified** *(dev)* | Execute alongside `AURA` / `S1–S4` on `qwen2.5:3b` in Track D |
| **Candidate Benchmark & Leakage Audit** | `datasets/benchmark_v1/`, `apps/api/app/evaluation/dataset_contract.py`, `validation.py`, `review.py` | `test_module11_evaluation.py`, `validate` / `validate-evidence` / `leakage-audit` (`0` leaks) | **Implemented-Unverified** *(awaiting human annotation)* | Dual human review & `seal-release` (Track C) |
| **Experiment Runner & Ownership** | `apps/api/app/evaluation/runner.py`, `isolation.py`, migrations `0011`–`0013` | `test_module12_experiment_runner.py`, `test_module13_evaluation_api.py`, `verify_m15_e2e.py` | **Verified** | Run sealed research experiments (Track D) |
| **Blinded Human Answer-Review Workflow** | `apps/api/app/evaluation/answer_review.py`, `cli.py`, `routes/evaluation.py`, `AnswerReviewSection.tsx` | `test_module15_answer_review_blinding_validation_adjudication_and_cleanup`, `verify_m15_e2e.py` | **Verified** *(workflow)* | Score & adjudicate real research outputs (Track E) |
| **API Contracts & Production SPA Build** | `scripts/export_openapi.py`, `docs/openapi.json`, `apps/web/` | `OPENAPI_CONTRACT_OK`, `TS_OPENAPI_CONTRACT_OK`, `tsc -b --noEmit`, `vite build` (`0` preview hits) | **Verified** | None |
| **Local Container Deployment & Backup/Restore** | `apps/api/Dockerfile`, `apps/web/Dockerfile`, `infra/docker-compose.*.yml`, `scripts/*_deploy.ps1` | `aura-api:module15` (`33c8c55b0760`), `aura-web:module15` (`0f763fdf6a96`), `test_module14_deployment.py`, `M14_DEPLOY_VERIFY_OK`, `M14_CORRECTIONS_VERIFY_OK`, `M15_E2E_ALL_OK` | **Verified** *(host Ollama)* | Portable Ollama profile live test requires larger Docker virtual disk headroom |
| **HTTPS Public Domain / Public CA** | `infra/docker-compose.https.yml`, `infra/proxy/Caddyfile.https` | Tested locally with internal test CA (`Caddyfile.https` redirect + HSTS + Secure cookies) | **Out of Scope** | Configure real domain + ACME when/if public hosting is authorized |
| **Research Reports & Release Package** | `docs/USER_GUIDE.md`, `TECHNICAL_HANDOVER.md`, `DEMO_SCRIPT.md`, `PROJECT_REPORT_DRAFT.md`, `PAPER_DRAFT.md`, `PRESENTATION_OUTLINE.md`, `architecture_diagram.mmd`, `RELEASE_MANIFEST.json` | Verified paths, schemas, SHA-256 manifest, zero secret inclusion | **Verified** *(draft)* | Populate final tables after Tracks C–E |
