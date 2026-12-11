# AURA User Guide

AURA is a research chatbot workbench for studying evolving structured user state against four isolated baselines (**S1–S4**) and three **AURA ablation variants** under identical small-model and budget constraints.

---

## 1. Accounts & Sessions
- **Register & Sign In**: Create an account on `/register` or sign in on `/login`. Sessions use HttpOnly cookies with CSRF protection.
- **Account Isolation**: Conversations, saved preferences, uploaded documents, experiments, and answer-review records are strictly private to the signed-in account.

## 2. Chat Workspace (`/chat`)
- **System Switcher**: Switch between **AURA** and baselines (**S1** current question, **S2** recent 20 eligible messages, **S3** vector-retrieved memory, **S4** fixed profile snapshot).
- **Turn Controls**: Send prompts (`Enter`, newline with `Shift+Enter`), cancel in-flight generation (**Stop**), inspect streamed status (`Queued`, `Processing`, `Streaming`, `Completed`, `Output limit reached`, `Failed`, `Cancelled`), copy responses, or **Retry** failed turns.
- **Output-Limit Indicator**: Responses ending with `done_reason=length` remain clearly labeled as truncated (`Output limit reached`), even after page reload.
- **Citations & Sources**: In Document RAG answers, click any **Cited source** badge to open the **Source Viewer** displaying exact passages, chunk index, and PDF physical vs. printed page numbers. Matching source IDs confirm retrieved passage provenance; verify factual support directly in the passage.

## 3. AURA State Inspector
- **Only Shown for AURA**: Baseline routes (`S1–S4`) intentionally hide the AURA inspector.
- **Your Preferences**: Inspect active structured fields (`answer_length`, `language`, `example_style`, `knowledge_level`, `current_goal`, `urgency`), origin (`explicit` / `inferred` / `manual`), scope (`persistent` / `task` / `turn`), and temporary overrides stacked over persistent preferences.
- **Manual Controls**: Add, edit (with optimistic revision conflict checking), or **Forget** individual preferences; start or click **End task** to expire task-scoped overrides.
- **This Response & Changes**: Inspect the frozen state snapshot and planner decision summary captured for any assistant turn, and review the full persisted change log (`StateEvent`). Erased snapshots display a truthful erasure notice rather than reconstructing cleared values.

## 4. Documents (`/documents`)
- Upload private `PDF`, `TXT`, or `Markdown` files.
- Monitor background indexing status (`pending`, `processing`, `completed`, `failed`), view chunks, or delete documents (which removes chunks, embeddings, and stored files).

## 5. Settings & Information Controls (`/settings`)
- Configure the **S4 Fixed Profile** template applied to new S4 conversations (existing S4 conversations retain their creation-time snapshot).
- **Clear Saved Preferences**: Permanently deletes learned AURA state items, state events, barriers, memory embeddings, and run preference snapshots, and increments `memory_generation` so old transcripts cannot recreate erased preferences.
- **Export Information**: Download your full account JSON bundle.
- **Delete Account Permanently**: Removes all user data, documents, evaluation principals, experiments, and review labels in foreign-key-safe order.

## 6. Evaluation Dashboard (`/evaluation`)
- **Create Experiment**: Select mode (`development_smoke` for up to 10 dev cases; `validation` / `research` require human-reviewed sealed dataset releases), dataset, split, systems (including optional Module 15 **AURA ablation variants**), model, repetitions, and seed.
- **Monitor & Control**: Track coverage, completion rate, failures, and blocked turns; start, cancel (preserving completed results), or resume pending work; export reproducible JSON and formula-safe CSV reports.
- **Generated-Answer Human Review & Adjudication**:
  - Export a **system-label-blinded packet (JSON)** (which omits `system_type` and shuffles responses, while noting that response text itself may hint at system style) and a **blank reviewer template (CSV)**.
  - Import completed `.csv`, `.json`, or `.jsonl` judgments from independent reviewers. Stale response hashes, mismatched manifest hashes, duplicate conflicting revisions, and non-independent adjudicators are rejected automatically.
  - Resolve reviewer disagreements via the **Adjudicate** modal. Unreviewed responses remain labeled **Pending** rather than `0`. Any QA synthetic judgments carry explicit `SYNTHETIC TEST JUDGMENTS` tags and are blocked by default unless explicitly permitted.
