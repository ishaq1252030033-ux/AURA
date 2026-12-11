# AURA Demo Script & Video Storyboard

This script documents a complete end-to-end walkthrough of the locally deployed AURA system (`infra/docker-compose.deploy.yml`, containerized API/worker/web/PostgreSQL + host Ollama on `127.0.0.1:11434`).

> **Note on Video Capture**: Automated video recording was not performed because standalone screen-recording tooling was not verified on this host; execute the storyboard below using OBS Studio or Windows Game Bar (`Win+G`) if an MP4 artifact is needed.

## Target Duration: ~4–5 Minutes

### Scene 1 — Authentication & Overview (0:00 – 0:40)
- **Visual**: Open the supported local deployment URL (`http://127.0.0.1:8080` or local Caddy HTTPS endpoint) and register/sign in with a demonstration account.
- **Narration**: Introduce the research question: whether evolving structured user state improves preference handling, context consistency, and tool selection over memory-less or unstructured baselines (`S1–S4`) using the same small local model (`qwen2.5:1.5b` / `qwen2.5:3b`).

### Scene 2 — Dynamic State Extraction, Temporary Override & Task Lifecycle (0:40 – 1:45)
- **Visual**: On `/chat` under **AURA**:
  1. Send: `"Keep answers short from now on."` -> Inspector **Your preferences** updates `answer_length = concise (persistent)`.
  2. Send: `"For this answer only, explain RAG in detail."` -> Turn uses temporary `detailed (turn)` override while persistent `concise` remains intact beneath.
  3. Send: `"What is binary search?"` -> Next turn automatically reverts to `concise`.
  4. Send: `"Until this task finishes, give Python examples."` -> Show active task + `task` scope, then click **End task** and confirm task preference expires.

### Scene 3 — Deterministic Calculator & Cited Document RAG (1:45 – 2:40)
- **Visual**:
  1. Navigate to `/documents`, upload a Markdown or PDF guide, wait for background worker ingestion (`completed`).
  2. Back in **AURA** chat with document attached, ask a calculation + document question -> Show **Cited sources**, open **SourceViewerDialog** showing exact passage text and physical/printed page notes. Explain why ID matching checks provenance rather than automated factual support.

### Scene 4 — Baseline Comparison & Privacy Controls (2:40 – 3:25)
- **Visual**: Switch to **S4** (Fixed Profile) and **S1** (Current Question); point out that AURA State Inspector is hidden on baseline routes and S4 conversations preserve creation-time profile snapshots.
- **Visual**: Open `/settings` -> Run **Clear saved preferences** -> Reload `/chat` and confirm learned preferences, snapshots, and `StateEvent` history are cleared and old transcripts cannot resurrect erased preferences.

### Scene 5 — Experiment Dashboard, Ablations & Blinded Answer Review (3:25 – 4:30)
- **Visual**: Open `/evaluation` -> Show **New experiment** modal with **S1–S4** plus optional **Module 15 AURA ablation variants** (`aura_no_update`, `aura_no_conflict_resolution`, `aura_no_state_planning`), mode/release gates (`development_smoke` vs sealed releases), comparison matrix, charts, and **Generated-Answer Human Review** card (blinded packet export, blank CSV template, disagreement queue, and independent adjudication).
