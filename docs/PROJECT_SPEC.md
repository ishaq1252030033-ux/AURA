# AURA Project Specification

**Project:** AURA — Adaptive User-aware Reasoning Assistant  
**Purpose:** Research chatbot that maintains an evolving, structured user state and uses it to guide response style, memory retrieval, and tool selection, compared fairly against four baseline architectures (S1–S4).

---

## 1. Product Screens

1. **AURA** — Interactive chat workspace paired with a live **User-State & Response-Plan Inspector** panel showing active state items, provenance metadata, state events/diffs, retrieved memory/documents, tool calls, and the response plan for each turn.
2. **S1 (Current Question Only)** — Baseline chat view using only the current user message, common task instructions, and tool definitions (no conversation history, no retrieved memory, no user profile/state).
3. **S2 (Recent Conversation History)** — Baseline chat view using a bounded sliding window of recent turns in the current conversation.
4. **S3 (Retrieved Conversation Memory)** — Baseline chat view using semantic vector retrieval over past conversation messages (without structured user state).
5. **S4 (Fixed User Profile)** — Baseline chat view using a static, manually configured user profile prompt (no dynamic extraction or turn-by-turn state updates).
6. **Evaluation** — Experiment runner and comparative analytics screen across all five systems (`AURA`, `S1`, `S2`, `S3`, `S4`), displaying task quality, preference adherence, internal state metrics (with `N/A` for non-stateful baselines), token usage, and latency charts from actual recorded runs.
7. **Documents** — Document upload, chunking/indexing status, visibility/deletion controls, and retrieval preview for the RAG tool.
8. **Settings** — User account controls, privacy/information controls (memory/state pause, export, selective delete, reset), live Ollama model status/diagnostics (`Model connection test` with streaming/cancellation & token/latency measurement), and static profile editor (for S4).

---

## 2. AURA Processing Pipeline

Every AURA user turn executes an explicit, inspectable seven-stage workflow orchestrated via LangGraph:

```
extract → update state → retrieve → plan → act → respond → finalize
```

1. **extract**: Inspect the current turn (and minimal bounded prior context) using a versioned extraction prompt (`extract-v2.0.1`) and schema (`extract-schema-v1.2.0`) to identify explicit preference instructions, task/goal declarations, urgency cues, and candidate inferred habits with confidence scores, scopes, semantic clause support, same-clause self-correction resolution, and exact verbatim Unicode source spans, falling back conservatively when model output remains invalid after at most one bounded repair attempt.
2. **update state**: Apply deterministic precedence and conflict-resolution rules to merge extracted candidates into the user's structured state store, appending immutable `state_event` audit records and updating revisions/expiries.
3. **retrieve**: Construct retrieval queries informed by the active user state (goal, knowledge level, language, active task) to fetch relevant conversation memories and document chunks (`pgvector` + CPU-pinned `sentence-transformers/all-MiniLM-L6-v2` embeddings).
4. **plan**: Generate a structured, inspectable **Response Plan** using a versioned planning prompt, specifying target tone/length/language/example style, whether to invoke tools (`calculator`, `document_rag`), and context budget allocation.
5. **act**: Execute planned tool calls (`calculator` allowlisted AST evaluator, `document_rag` user-scoped retrieval + citation-verified synthesis) and collect grounded observations; record tool latency and errors.
6. **respond**: Generate the final user-facing response conditioned on the active resolved state, response plan, retrieved context, and tool outputs under shared generation settings and output ceilings.
7. **finalize**: Persist the assistant message, full `run` trace (stage timings, token counts across every LLM call including extraction/planning/retries, retrieved items, active state snapshot), and update conversation/task metadata.

---

## 3. Structured User State Model

### 3.1 State Fields

| Field Key | Description | Example Values / Domain |
| :--- | :--- | :--- |
| `answer_length` | Preferred verbosity and depth of responses | `concise`, `balanced`, `detailed`, `step_by_step` |
| `language` | Preferred response language / script | `en`, `ur`, `es`, `bilingual_en_ur`, etc. |
| `example_style` | Preferred style of illustrations and analogies | `code_first`, `real_world`, `mathematical`, `minimal`, `stepwise` |
| `knowledge_level` | User's domain proficiency for calibration | `beginner`, `intermediate`, `advanced`, `expert` |
| `current_goal` | Active objective or problem the user is pursuing | Free-text structured summary bound to conversation or task |
| `urgency` | Time sensitivity / directness requirement | `low`, `normal`, `high`, `immediate` |

### 3.2 State Metadata

Every `state_item` carries explicit provenance and lifecycle metadata:

| Metadata Field | Type / Values | Purpose |
| :--- | :--- | :--- |
| `source` | `explicit_user` \| `inferred` \| `system_default` \| `imported` | Origin of the preference or state assertion |
| `confidence` | Float `[0.0, 1.0]` | Certainty of extraction/inference (`1.0` for explicit user directives) |
| `timestamp` | ISO-8601 UTC (`created_at`, `updated_at`) | When the state item was observed/updated |
| `priority` | Integer rank | Numeric tie-breaker aligned with precedence tier |
| `scope` | `turn` \| `task` \| `conversation` \| `global` | Lifetime and applicability boundary of the item |
| `active_status` | `active` \| `superseded` \| `expired` \| `disabled` \| `deleted` | Current lifecycle status for resolution and UI controls |
| `expiry` | Nullable ISO-8601 UTC timestamp / turn horizon | Automatic expiration boundary (especially for `turn`/`task` items) |
| `revision` | Monotonic integer (`>= 1`) | Increments on every modification to the item |
| `change_reason` | String | Human-readable explanation recorded on change/supersession |

### 3.3 Preference Precedence Rules

When resolving effective state for a turn, AURA enforces strict deterministic precedence:

1. **Current explicit instructions take priority over applicable persistent preferences.**  
   A directive in the current turn (e.g., *"keep this answer brief"* or *"explain this to me like a beginner"*) overrides conflicting `conversation` or `global` preferences for the current scope.
2. **Latest explicit persistent preferences supersede older conflicting values.**  
   Among persistent explicit preferences at the same scope, the newest explicit value marks older conflicting items as `superseded` while preserving audit history in `state_event`.
3. **Inferred habits have lower priority than explicit preferences.**  
   An inferred item (`source = inferred`) can fill an unset slot or refine defaults, but can never overwrite or outrank an active `explicit_user` preference at the same or broader scope.
4. **Turn-scoped and task-scoped overrides preserve underlying persistent values.**  
   `turn`-scoped and `task`-scoped items shadow `conversation` or `global` preferences only while that turn or task is active. Once the turn completes or the task closes/expires, the underlying persistent `conversation`/`global` value remains intact and active.

### 3.4 Baseline Context Policies (S1–S4, Module 9)

All baselines (`apps/api/app/baselines/`) implement the shared `BaselineSystemPolicy` interface (`contracts.py`, `context.py`, `runner.py`) using the exact same active model, generation config, `num_ctx=6144` / `num_predict=2048` ceilings, shared `respond-v1.0.2` instructions (with canonical answer-level `cited_source_ids` grounding and four-state RAG failure taxonomy: `no_relevant_evidence_retrieved`, `evidence_insufficient_for_question`, `generation_failed`, `citation_validation_failed`), and shared `AuraPlanSchema` tool routing (`calculator`, `document_rag`) while **never** reading or mutating `state_item` or `state_event` (`Run.effective_state_snapshot = null`):

- **S1 (`s1-ctx-v1.0.0`, Current Question Only)**: Passes only the current user message (and explicitly selected turn documents if chosen) to planning and generation. Zero prior messages, vectors, AURA state, or S4 profile. Stages emitted: `plan → act → respond → finalize`.
- **S2 (`s2-ctx-v1.0.0`, Recent History Window)**: Passes up to the last `S2_HISTORY_MAX_MESSAGES=20` *messages* (chronological, NOT turns) from the same conversation with `status == 'completed'`, `is_diagnostic == false`, `state_extraction_eligible == true`, and `created_at > preferences_cleared_at`. Excludes failed/cancelled/pending messages, applies lowest-priority-first oldest-message trimming under `context_budget`, and records exact `included_message_ids`, counts, and exclusions in `Run.retrieval_result_json`. Stages emitted: `plan → act → respond → finalize`.
- **S3 (`s3-ctx-v1.0.0`, Retrieved Conversation Memory)**: Uses an inline indexing barrier before retrieval (`_ensure_prior_messages_indexed`) so prior completed eligible messages in the same conversation lacking current-generation embeddings are embedded synchronously in-process (preventing single-worker deadlock against `index_messages` jobs), then queries top-k pgvector cosine matches (`owner_and_conversation` namespace, `before_sequence_num`, `before_created_at`, `memory_generation`) without adding a sliding history window. Queues `index_messages` on finalize (S1/S2/S4 incur zero embedding work). Stages emitted: `retrieve → plan → act → respond → finalize`.
- **S4 (`s4-ctx-v1.0.0`, Fixed User Profile)**: Captures an immutable normalized copy of `user.s4_profile_json` + canonical SHA-256 `s4_profile_version_hash` onto `conversations` at creation (`0009_module9_s4_conv_snapshot`). Later Settings edits affect only newly created S4 conversations; existing S4 threads and retries retain their initial frozen snapshot injected explicitly as `[FIXED_USER_PROFILE]`. Stages emitted: `plan → act → respond → finalize`.

---

## 4. Domain Entities, Ownership, and Relationships

All user-owned data is strictly scoped to `user_id` for isolation and privacy controls.

```
User (1) ──< (N) Conversation (1) ──< (N) Message
  │                │                      │
  │                ├──< (N) Task          │
  │                └──< (N) Run >─────────┘
  ├──< (N) StateItem (1) ──< (N) StateEvent
  ├──< (N) Document (1) ──< (N) Chunk
  └──< (N) Experiment (1) ──< (N) Run
                 │
                 └──> (N) EvaluationCase (shared/versioned benchmark cases)
```

### Entity Summary & Ownership

| Entity | Owner | Key Relationships & Role |
| :--- | :--- | :--- |
| **user** | Self (root principal) | Owns conversations, tasks, state items, documents, and experiments; holds auth credentials, information-control settings, and S4 fixed profile. |
| **conversation** | `user` | Groups a multi-turn session for a selected system (`aura`, `s1`, `s2`, `s3`, `s4`); contains `messages`, optional `tasks`, and `runs`. |
| **task** | `user` (scoped to `conversation`) | Represents an explicit sub-goal within a conversation; owns `task`-scoped `state_item` overrides and lifecycle status (`active`, `completed`, `cancelled`). |
| **message** | `user` (via `conversation`) | Immutable turn record (`user`, `assistant`, `system`, `tool`) with sequence index, text, and embedding vector (used by S3 and AURA retrieval). |
| **state_item** | `user` | Structured preference/context entry (`field_key`, `value`, metadata fields); optionally linked to `conversation_id`, `task_id`, or `origin_message_id`. |
| **state_event** | `user` (via `state_item`) | Immutable audit log entry (`created`, `updated`, `superseded`, `overridden`, `expired`, `reverted`, `deleted`) linking `state_item_id`, `run_id`, `previous_value`, `new_value`, and `change_reason`. |
| **document** | `user` | Uploaded knowledge source (filename, MIME type, checksum, ingestion status, visibility/active flag). |
| **chunk** | `user` (via `document`) | Segmented text span from a `document` with chunk index, token count, metadata, and `pgvector` embedding for `document_rag`. |
| **run** | `user` | Full execution trace for one turn (interactive or benchmark): `system_type`, `conversation_id`, `message_id`, optional `experiment_id` & `evaluation_case_id`, model/prompt/config versions, stage latencies, aggregate token usage across all LLM calls, tool calls, response plan, and final output. |
| **experiment** | `user` | Reproducible benchmark batch comparing systems (`aura`, `s1`–`s4`) against a versioned dataset snapshot, prompt bundle, and model configuration. |
| **evaluation_case** | Dataset (system/versioned) | Versioned benchmark scenario containing multi-turn user inputs, expected preference/state targets (for AURA), expected tool use/answers, and rubric metadata. |

---

## 5. Research Invariants

The following experimental controls are mandatory across the codebase, evaluation runner, and reporting layer:

1. **Shared Baseline Parity**: All five systems (`AURA`, `S1`, `S2`, `S3`, `S4`) MUST use the exact same configured model (`qwen2.5:3b` for primary experiments; `qwen2.5:1.5b` for development), generation settings (temperature, top-p, seed if configured), common task instructions, tool definitions (`calculator`, `document_rag`), and context/output token ceilings (`app/models/context_budget.py`, reserving system instructions + current request + output ceiling and trimming lower-priority optional memory deterministically).
2. **Isolated Method Differentiation**: The five systems differ strictly in how memory/context is constructed and whether structured state + planning is used.
3. **Versioned AURA Prompts**: All AURA-specific extraction and planning prompt templates MUST carry explicit semantic version identifiers recorded on every `run`.
4. **Strict State Isolation for Baselines**: `S1`, `S2`, `S3`, and `S4` MUST NOT read from or write to AURA's `state_item` or `state_event` tables.
5. **Complete Resource Accounting**: Every LLM call executed during a turn—including extraction, planning, tool-retry loops, and response synthesis—MUST contribute to the `run`'s measured prompt tokens, completion tokens, total tokens, and wall-clock latency.
6. **No Fabricated Metrics**: Evaluation results displayed in the UI or exported reports MUST come exclusively from actual recorded `run` records in the database.
7. **Honest `N/A` for Non-Stateful Systems**: Systems without structured internal state (`S1`, `S2`, `S3`, `S4`) MUST report `N/A` (serialized as `null` with explicit `applicable: false` / display `N/A`) for internal state metrics (e.g., state precision, recall, conflict resolution accuracy).
8. **Full Reproducibility**: Every `experiment` and `run` MUST record exact `dataset_version`, `prompt_bundle_version`, `model_name`, and serialized `generation_config`.

---

## Module 10 Operational Notes

- **Canonical Source Citations**: Both chat turns and `/documents` `"Ask this document"` render `"Cited sources"` (`"Cited sources & memories"` when conversation memory hits are included) paired with the passage-checking note (`"Source references match the retrieved passages. Check the passages for support."`). Citations never imply verified factual entailment.
- **Worker Readiness & Queue Watchdog**: `GET /api/health/ready` reports `checks.worker` from `worker_heartbeats` (`active_workers`, `queued_jobs`, `stale_queued_jobs`), and the chat UI displays an actionable warning when a turn remains queued without an active worker.
- **Cross-Tab Consistency**: `BroadcastChannel('aura-sync')` + `visibilitychange` session checks propagate sign-out, account switching, preference clearing, state mutations, S4 profile edits, conversation deletions, and document deletions across open tabs without storing private transcripts or session tokens in `localStorage`.
