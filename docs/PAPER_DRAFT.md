# AURA Research Paper Draft (Manuscript Outline — Results Pending Evaluation)

> **Integrity Notice**: This manuscript draft defines the structure, problem statement, exact implemented methodology, and evaluation protocol for AURA. All primary empirical tables (`qwen2.5:3b`, held-out split, ablations, and human answer-quality rubric scores) are explicitly marked `[PENDING RESEARCH EVALUATION]` and must only be populated from sealed research exports. No external citations or unverified numbers are fabricated.

---

## Title
**AURA: Evaluating Evolving Structured User State and Precedence Resolution Against Unstructured Memory Baselines in Small Local Language Models**

## 1. Introduction & Research Question
Small locally hosted language models (e.g., 1.5B–3B parameters) struggle to consistently balance persistent user preferences, temporary single-turn or task-scoped overrides, tool invocation decisions, and privacy-respecting preference erasure across multi-turn conversations.

**Research Question**: *Does evolving structured user state with deterministic precedence resolution and state-conditioned planning improve preference adherence, context consistency, and tool selection compared with simpler memory policies (`S1–S4`) using the same small model, and at what token and latency cost?*

## 2. System & Baseline Methodology

### 2.1 Shared Parity Contract
All evaluated systems share identical configured model tags/digests, temperature, `num_ctx`, output token ceilings, common response/RAG prompt templates, deterministic `calculator` and `document_rag` tool schemas, and `PostgresInferenceCoordinator` execution. Baselines (`S1–S4`) are isolated in the service layer from ever reading or writing `state_items` or `state_events`.

### 2.2 Compared Systems
- **AURA**: `extract -> update_state -> retrieve -> plan -> act -> respond -> finalize`, maintaining 6 typed fields (`answer_length`, `language`, `example_style`, `knowledge_level`, `current_goal`, `urgency`), source-span & semantic evidence checks, forgiving barriers (`memory_generation`), and strict 4-tier precedence resolution (`turn > task > persistent explicit > eligible inferred`).
- **S1 (Current Question)**: Current turn user prompt and attached documents only.
- **S2 (Sliding Window)**: Up to 20 chronological eligible prior conversation messages.
- **S3 (Vector Retrieval)**: Top-k cosine similarity retrieval over eligible own-conversation embeddings (`all-MiniLM-L6-v2`, 384d).
- **S4 (Fixed Profile)**: Static conversation-creation snapshot (`S4ProfileSnapshot`) with identical initial preferences where configured.

### 2.3 Architectural Ablations (`ablation-specs-v1.0.0`)
1. **`aura_no_update`**: Disables dynamic preference extraction/state writes while keeping seeded initial preferences and planning.
2. **`aura_no_conflict_resolution`**: Preserves extraction and forgetting barriers while replacing precedence tiers with flat last-write-wins overwrites.
3. **`aura_no_state_planning`**: Preserves state updates and response-stage conditioning while omitting structured user state from tool/action planning (`plan_node`).

## 3. Benchmark & Evaluation Protocol
- **Dataset (`aura-benchmark-v1.0.0-candidate`)**: `120` multi-turn cases (`449` turns) partitioned into `dev` (`30`/`112`), `validation` (`30`/`112`), and `held_out` (`60`/`225`) across 7 behavioral categories, audited for zero family/fixture/message overlap (`leakage-audit`).
- **Metrics**:
  - *State metrics (AURA & ablations only; honest `N/A` for S1–S4)*: field/value/scope accuracy, latest-preference accuracy, evolution accuracy, conflict/override resolution accuracy.
  - *Dual-denominator operational metrics*: tool selection, calculator exactness, citation-ID provenance validity (explicitly separated from semantic factual support), and explicit constraints across all-eligible-attempted vs. conditional-completed turns.
  - *Efficiency*: full token accounting across extraction, planning, repair, and response calls + monotonic wall-clock latency (excluding warm-up).
  - *Blinded Human Answer Review (`answer-rubric-v1.0.0`)*: Dual independent ratings on `opaque_response_id`-blinded, shuffled packets with third-party adjudication for `correct`/`partially_correct`/`incorrect`/`unscorable` verdicts and preference adherence/factual grounding/abstention checks.

## 4. Results

### Table 1: Primary Comparison on Sealed Held-Out Split (`qwen2.5:3b`)
*Status: `[PENDING HUMAN DATASET REVIEW, RELEASE SEALING, AND qwen2.5:3b EXECUTION]`*

| System | State & Scope Acc. | Override Resolution | Tool Selection | Calc. Exact | Citation ID Valid | Blinded Human Rubric (0–2) | Total Tokens | Mean Latency (ms) |
|---|---|---|---|---|---|---|---|---|
| **AURA** | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* |
| **S1** | N/A | N/A | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* |
| **S2** | N/A | N/A | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* |
| **S3** | N/A | N/A | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* |
| **S4** | N/A | N/A | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* | *Pending* |

*(Development smoke instrumentation runs on `qwen2.5:1.5b` — e.g., `m12_dev_smoke_v1.json` across `dev_conflict_013`, `dev_tool_022`, `dev_tool_024` — are archived separately in `datasets/results/` strictly as system-verification evidence.)*

### Table 2: AURA Ablation Study (`qwen2.5:3b`, Held-Out Split)
*Status: `[PENDING RESEARCH EXECUTION & HUMAN ANSWER REVIEW]`*

| Variant | State Update | Precedence Stack | State-Informed Planner | State Acc. | Override Res. | Tool Acc. | Rubric Score |
|---|---|---|---|---|---|---|---|
| **AURA (Full)** | Yes | Yes | Yes | *Pending* | *Pending* | *Pending* | *Pending* |
| **`aura_no_update`** | **No** | Yes | Yes | *Pending* | *Pending* | *Pending* | *Pending* |
| **`aura_no_conflict_resolution`** | Yes | **No (Flat LWW)** | Yes | *Pending* | *Pending* | *Pending* | *Pending* |
| **`aura_no_state_planning`** | Yes | Yes | **No** | *Pending* | *Pending* | *Pending* | *Pending* |

## 5. Threats to Validity & Limitations
1. Small local model variance (observed `qwen2.5:1.5b` query-echoing variance on unanswerable RAG and occasional hallucinated extraction spans requiring deterministic filtering).
2. Citation-ID validation guarantees passage provenance rather than claim-level semantic entailment.
3. System-label blinding hides explicit `system_type` metadata and shuffles presentation order, though answer length or style differences can still leak hints to raters.
4. Initial benchmark evaluation focuses on English retrieval (`all-MiniLM-L6-v2`).

## 6. Conclusion & Artifacts
*Pending final experiment completion.* Complete reproducible manifests, open OpenAPI/database schemas, blinded review tooling, and Docker/Compose local deployment specifications are delivered in `d:\AURA\docs/`.
