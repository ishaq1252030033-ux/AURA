import { apiFetchJson, ensureCsrfToken, setCsrfToken } from '@/api/client';
import { STATE_FIELD_LABELS } from '@/api/state';
import type {
  AppliedPreferenceSummary,
  ChatMessageViewModel,
  PipelineStageKey,
  PipelineStageState,
  PreferenceScope,
  ResponseDecisionRecordViewModel,
  SourceCitationViewModel,
  StateFieldKey,
  ToolResultViewModel,
} from '@/types/aura';

export interface ConversationSummaryItem {
  id: string;
  system_type: 'aura' | 's1' | 's2' | 's3' | 's4';
  title: string | null;
  s4_profile_snapshot?: Record<string, unknown> | null;
  s4_profile_version_hash?: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiMessageItem {
  id: string;
  conversation_id: string;
  run_id: string | null;
  role: 'user' | 'assistant' | 'system' | 'tool';
  content: string;
  sequence_num: number;
  status: 'completed' | 'pending' | 'error' | 'cancelled';
  state_extraction_eligible: boolean;
  is_truncated: boolean;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
}

export interface ApiRunSummary {
  run_id: string;
  task_id: string | null;
  user_message_id: string | null;
  assistant_message_id: string | null;
  system_type: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  done_reason: string | null;
  is_truncated: boolean;
  current_stage: string | null;
  attempt_count: number;
  selected_document_ids: string[];
  effective_state_snapshot: Record<string, unknown> | null;
  plan_record: Record<string, unknown> | null;
  tool_results: Array<Record<string, unknown>> | null;
  context_budget: Record<string, unknown> | null;
  retrieval_result?: Record<string, unknown> | null;
  model_name: string;
  model_digest: string | null;
  prompt_bundle_version: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  accounting_complete: boolean;
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  last_event_seq: number;
  created_at: string;
  finished_at: string | null;
}

export interface ApiRunSnapshot extends ApiRunSummary {
  conversation_id: string | null;
  assistant_message: ApiMessageItem | null;
  cancellation_requested: boolean;
}

export interface ConversationDetailApi {
  conversation: ConversationSummaryItem;
  messages: ApiMessageItem[];
  runs: ApiRunSummary[];
  total_messages?: number;
  has_older_messages?: boolean;
  oldest_loaded_seq?: number | null;
  newest_loaded_seq?: number | null;
}

export interface DeleteConversationApi {
  deleted: boolean;
  conversation_id: string;
  messages_deleted: number;
  runs_deleted: number;
  tasks_deleted: number;
  scoped_state_items_deleted: number;
  persistent_state_items_unlinked: number;
  memory_embeddings_deleted: number;
}

export interface ChatTurnAcceptedApi {
  idempotent_replay: boolean;
  conversation: ConversationSummaryItem;
  user_message: ApiMessageItem;
  run_id: string;
  run_status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  attempt_count: number;
  job_id: string | null;
  last_event_seq: number;
}

export interface RunCancelApi {
  run_id: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  cancellation_requested: boolean;
  message: string;
}

export interface RunEventStreamPacket {
  id: string;
  run_id: string;
  seq: number;
  attempt_number: number;
  event_type:
    | 'accepted'
    | 'retry_started'
    | 'stage_started'
    | 'stage_completed'
    | 'state_updated'
    | 'plan_ready'
    | 'tool_result'
    | 'text_delta'
    | 'completed'
    | 'failed'
    | 'cancelled';
  stage: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export const INITIAL_PIPELINE_STAGES: PipelineStageState[] = [
  { key: 'extract', label: 'extract', status: 'pending' },
  { key: 'update_state', label: 'update_state', status: 'pending' },
  { key: 'retrieve', label: 'retrieve', status: 'pending' },
  { key: 'plan', label: 'plan', status: 'pending' },
  { key: 'act', label: 'act', status: 'pending' },
  { key: 'respond', label: 'respond', status: 'pending' },
  { key: 'finalize', label: 'finalize', status: 'pending' },
];

export function getInitialStagesForSystem(
  systemId: 'aura' | 's1' | 's2' | 's3' | 's4',
): PipelineStageState[] {
  if (systemId === 'aura') {
    return INITIAL_PIPELINE_STAGES.map((s) => ({ ...s }));
  }
  const allowedKeys: PipelineStageKey[] =
    systemId === 's3'
      ? ['retrieve', 'plan', 'act', 'respond', 'finalize']
      : ['plan', 'act', 'respond', 'finalize'];
  return INITIAL_PIPELINE_STAGES.filter((s) => allowedKeys.includes(s.key)).map((s) => ({
    ...s,
  }));
}

export const STAGE_KEYS_SET = new Set<PipelineStageKey>([
  'extract',
  'update_state',
  'retrieve',
  'plan',
  'act',
  'respond',
  'finalize',
]);

export function fetchConversationDetail(
  conversationId: string,
  signal?: AbortSignal,
  options?: { limit?: number; beforeSeq?: number | null },
): Promise<ConversationDetailApi> {
  const qs = new URLSearchParams();
  if (options?.limit !== undefined) {
    qs.set('limit', String(options.limit));
  }
  if (options?.beforeSeq !== undefined && options.beforeSeq !== null) {
    qs.set('before_seq', String(options.beforeSeq));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return apiFetchJson<ConversationDetailApi>(
    `/api/conversations/${encodeURIComponent(conversationId)}${suffix}`,
    { signal },
  );
}

export function deleteConversation(conversationId: string): Promise<DeleteConversationApi> {
  return apiFetchJson<DeleteConversationApi>(
    `/api/conversations/${encodeURIComponent(conversationId)}`,
    { method: 'DELETE' },
  );
}

export function submitAuraTurn(params: {
  conversationId: string | null;
  systemType?: 'aura' | 's1' | 's2' | 's3' | 's4';
  content: string;
  selectedDocumentIds: string[];
  taskId?: string | null;
  idempotencyKey: string;
  title?: string | null;
}): Promise<ChatTurnAcceptedApi> {
  const sysType = params.systemType ?? 'aura';
  if (params.conversationId) {
    return apiFetchJson<ChatTurnAcceptedApi>(
      `/api/conversations/${encodeURIComponent(params.conversationId)}/messages`,
      {
        method: 'POST',
        headers: { 'Idempotency-Key': params.idempotencyKey },
        body: JSON.stringify({
          content: params.content,
          selected_document_ids: params.selectedDocumentIds,
          task_id: sysType === 'aura' ? (params.taskId ?? null) : null,
        }),
      },
    );
  }
  return apiFetchJson<ChatTurnAcceptedApi>('/api/chat/turns', {
    method: 'POST',
    headers: { 'Idempotency-Key': params.idempotencyKey },
    body: JSON.stringify({
      conversation_id: null,
      system_type: sysType,
      title: params.title ?? null,
      content: params.content,
      selected_document_ids: params.selectedDocumentIds,
      task_id: sysType === 'aura' ? (params.taskId ?? null) : null,
    }),
  });
}

export function fetchRunSnapshot(runId: string): Promise<ApiRunSnapshot> {
  return apiFetchJson<ApiRunSnapshot>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function cancelRun(runId: string): Promise<RunCancelApi> {
  return apiFetchJson<RunCancelApi>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export function retryRun(runId: string): Promise<ApiRunSnapshot> {
  return apiFetchJson<ApiRunSnapshot>(`/api/runs/${encodeURIComponent(runId)}/retry`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export async function streamRunEvents(params: {
  runId: string;
  afterSeq: number;
  signal: AbortSignal;
  onEvent: (packet: RunEventStreamPacket) => void;
  onControlError: (code: string, message: string) => void;
}): Promise<void> {
  const csrf = await ensureCsrfToken();
  if (csrf) setCsrfToken(csrf);

  const response = await fetch(
    `/api/runs/${encodeURIComponent(params.runId)}/events?after_seq=${Math.max(0, params.afterSeq)}`,
    {
      method: 'GET',
      credentials: 'include',
      headers: {
        Accept: 'text/event-stream',
        'Last-Event-ID': String(Math.max(0, params.afterSeq)),
      },
      signal: params.signal,
    },
  );
  if (!response.ok) {
    let msg = `Stream failed with HTTP ${response.status}.`;
    try {
      const errJson = (await response.json()) as { error?: { code?: string; message?: string } };
      if (errJson?.error?.message) msg = errJson.error.message;
      params.onControlError(errJson?.error?.code || 'STREAM_ERROR', msg);
    } catch {
      params.onControlError('STREAM_ERROR', msg);
    }
    return;
  }

  const reader = response.body?.getReader();
  if (!reader) return;

  const decoder = new TextDecoder();
  let buffer = '';

  const flushBlock = (rawBlock: string) => {
    const lines = rawBlock.split(/\r?\n/);
    let evName = '';
    const dataParts: string[] = [];
    for (const line of lines) {
      if (!line || line.startsWith(':')) continue;
      if (line.startsWith('event:')) {
        evName = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataParts.push(line.slice(5).trim());
      }
    }
    if (dataParts.length === 0) return;
    const rawJson = dataParts.join('\n');
    try {
      const parsed = JSON.parse(rawJson) as Record<string, unknown>;
      if (evName === 'control_error') {
        params.onControlError(
          String(parsed.code || 'STREAM_CONTROL_ERROR'),
          String(parsed.message || 'Run stream interrupted.'),
        );
        return;
      }
      if (typeof parsed.seq === 'number' && typeof parsed.event_type === 'string') {
        params.onEvent(parsed as unknown as RunEventStreamPacket);
      }
    } catch {
      // Ignore malformed SSE comment/fragment
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';
      for (const blk of blocks) {
        flushBlock(blk);
      }
    }
    if (buffer.trim()) {
      flushBlock(buffer);
    }
  } finally {
    try {
      await reader.cancel();
    } catch {
      // ignore cancel errors on closed reader
    }
  }
}

export function extractToolResultsAndCitations(
  toolRecordsRaw: Array<Record<string, unknown>> | null | undefined,
  retrievalResultRaw?: Record<string, unknown> | null,
): { toolResults: ToolResultViewModel[]; citations: SourceCitationViewModel[] } {
  const toolResults: ToolResultViewModel[] = [];
  const citations: SourceCitationViewModel[] = [];

  for (const rec of toolRecordsRaw ?? []) {
    const tName = String(rec.tool_name || '');
    const status = rec.status === 'error' ? 'error' : 'success';
    const args = (rec.validated_arguments as Record<string, unknown> | undefined) ?? {};
    const res = (rec.result as Record<string, unknown> | undefined) ?? {};
    const durationMs = Number(rec.duration_ms ?? 0);

    if (tName === 'calculator') {
      const expr = String(args.expression ?? res.expression ?? '');
      const errMsg = rec.error_message ? String(rec.error_message) : null;
      const outSum = errMsg
        ? `Error (${String(rec.error_code ?? 'CALC_ERROR')}): ${errMsg}`
        : String(res.formatted_value ?? res.value ?? '');
      toolResults.push({
        id: `tool-calc-${expr}`,
        toolName: 'calculator',
        status,
        inputSummary: expr,
        outputSummary: outSum,
        latencyMs: durationMs,
      });
    } else if (tName === 'document_rag') {
      const q = String(args.query ?? res.query ?? '');
      const matches = (res.matches as Array<Record<string, unknown>> | undefined) ?? [];
      const citedIds = new Set<string>(
        Array.isArray(res.cited_source_ids) ? (res.cited_source_ids as string[]) : [],
      );
      const ragOutcome = res.rag_outcome ? String(res.rag_outcome) : null;
      const failCode = res.failure_reason_code ? String(res.failure_reason_code) : null;
      const insuff = Boolean(res.insufficient_evidence);

      let outSummary: string;
      if (ragOutcome === 'citation_validation_failed' || failCode === 'citation_validation_failed') {
        const invalidList = Array.isArray(res.invalid_citations_detected)
          ? (res.invalid_citations_detected as string[])
          : [];
        outSummary =
          invalidList.length > 0
            ? `Citation validation failed (invalid IDs: ${invalidList.join(', ')})`
            : 'Citation validation failed (no valid source ID verified)';
      } else if (ragOutcome === 'generation_failed' || failCode === 'generation_failed') {
        outSummary = 'Generation failed during grounded document synthesis';
      } else if (ragOutcome === 'no_relevant_evidence_retrieved' || (insuff && matches.length === 0)) {
        outSummary = `No relevant evidence retrieved (${String(res.insufficient_reason ?? 'no matching chunks')})`;
      } else if (ragOutcome === 'evidence_insufficient_for_question' || insuff) {
        outSummary = `Evidence insufficient for question (${matches.length} excerpt(s) checked)`;
      } else {
        outSummary = `${matches.length} document excerpt(s) retrieved (${citedIds.size} cited)`;
      }

      toolResults.push({
        id: `tool-rag-${q}`,
        toolName: 'document_rag',
        status:
          ragOutcome === 'citation_validation_failed' || ragOutcome === 'generation_failed'
            ? 'error'
            : status,
        inputSummary: q,
        outputSummary: outSummary,
        latencyMs: durationMs,
      });

      const sourceRefs = (rec.source_references as Array<Record<string, unknown>> | undefined) ?? [];
      // Canonical contract: NEVER auto-attach retrieved matches as answer citations when cited_source_ids is empty
      const chosenMatches =
        citedIds.size > 0 &&
        ragOutcome !== 'citation_validation_failed' &&
        ragOutcome !== 'generation_failed'
          ? matches.filter((m) => citedIds.has(String(m.source_id ?? '')))
          : [];

      for (const m of chosenMatches) {
        const srcId = String(m.source_id ?? '');
        const matchingRef = sourceRefs.find((r) => String(r.source_id ?? '') === srcId);
        const pageNum = typeof m.page_number === 'number' ? m.page_number : null;
        const pageLbl = m.printed_page_label ? String(m.printed_page_label) : null;
        const sec = m.section_title ? String(m.section_title) : null;
        const locLabel = pageNum
          ? `p.${pageNum}${pageLbl ? ` (${pageLbl})` : ''}`
          : sec || `chunk ${String(m.chunk_index ?? 0)}`;
        citations.push({
          id: srcId || String(m.chunk_id ?? Math.random()),
          title: String(m.document_title ?? 'Document'),
          sourceType: 'document',
          snippet: String(m.excerpt ?? ''),
          score: Number(m.cosine_similarity ?? 0),
          chunkLabel: locLabel,
          documentId: String(m.document_id ?? ''),
          chunkId: String(m.chunk_id ?? ''),
          pageNumber: pageNum,
          printedPageLabel: pageLbl,
          sectionTitle: sec,
          originalFileUrl: matchingRef?.original_file_url
            ? String(matchingRef.original_file_url)
            : undefined,
        });
      }
    }
  }

  // Also include retrieved conversation memories for inspection transparency
  const memHits =
    (retrievalResultRaw?.retrieved_memory as Array<Record<string, unknown>> | undefined) ?? [];
  for (const hit of memHits) {
    citations.push({
      id: `mem-${String(hit.memory_chunk_id ?? '')}`,
      title: `Conversation turn #${String(hit.sequence_num ?? '?')}`,
      sourceType: 'conversation_memory',
      snippet: String(hit.excerpt ?? ''),
      score: Number(hit.cosine_similarity ?? 0),
      chunkLabel: String(hit.role ?? 'memory'),
    });
  }

  return { toolResults, citations };
}

export function buildDecisionRecordFromRun(
  run: ApiRunSummary,
  messageId: string,
  turnIndexLabel: string,
  options?: { snapshotErased?: boolean },
): ResponseDecisionRecordViewModel {
  const snap = (run.effective_state_snapshot ?? {}) as Record<string, unknown>;
  const plan = (run.plan_record ?? {}) as Record<string, unknown>;
  const fieldsObj = (snap.fields as Record<string, Record<string, unknown>> | undefined) ?? {};

  const appliedPrefs: AppliedPreferenceSummary[] = [];
  for (const [k, info] of Object.entries(fieldsObj)) {
    if (!info || typeof info !== 'object') continue;
    const fk = k as StateFieldKey;
    const rawScope = String(info.scope ?? 'persistent');
    const scope: PreferenceScope =
      rawScope === 'turn' || rawScope === 'task' ? rawScope : 'persistent';
    appliedPrefs.push({
      fieldKey: fk,
      label: STATE_FIELD_LABELS[fk] ?? k,
      value: String(info.value ?? ''),
      scope,
    });
  }

  const { citations } = extractToolResultsAndCitations(run.tool_results, null);
  const goal =
    (plan.current_goal ? String(plan.current_goal) : null) ||
    (snap.active_task_goal ? String(snap.active_task_goal) : null) ||
    (fieldsObj.current_goal ? String(fieldsObj.current_goal.value ?? '') : null) ||
    null;

  const action = String(plan.action ?? 'direct');
  const toolName = plan.tool_name ? String(plan.tool_name) : null;
  const actionLabel = toolName ? `${action} (${toolName})` : action;

  return {
    turnId: turnIndexLabel,
    messageId,
    appliedPreferences: appliedPrefs,
    currentGoal: goal,
    selectedAction: actionLabel,
    retrievedSources: citations,
    decisionSummary: String(
      plan.decision_summary ??
        (options?.snapshotErased
          ? 'Decision snapshot and preference values for this turn were removed when saved preferences were cleared.'
          : run.status === 'failed'
            ? `Turn failed: ${run.error_message ?? run.error_code ?? 'unknown error'}`
            : run.status === 'cancelled'
              ? 'Turn cancelled by user.'
              : 'Completed turn.'),
    ),
    modelName: run.model_name,
    promptBundleVersion: run.prompt_bundle_version,
    totalTokens: run.total_tokens ?? 0,
    latencyMs: run.latency_ms ?? 0,
    doneReason: run.done_reason,
    isTruncated: run.is_truncated || run.done_reason === 'length',
    snapshotCleared: Boolean(options?.snapshotErased),
  };
}

export function mapConversationToMessages(detail: ConversationDetailApi): {
  messages: ChatMessageViewModel[];
  runsByMessageId: Map<string, ApiRunSummary>;
  turnOptions: Array<{ messageId: string; label: string }>;
} {
  const runsById = new Map<string, ApiRunSummary>();
  for (const r of detail.runs) {
    runsById.set(r.run_id, r);
  }

  const runsByMessageId = new Map<string, ApiRunSummary>();
  const turnOptions: Array<{ messageId: string; label: string }> = [];
  let turnCounter = 0;

  const messages: ChatMessageViewModel[] = [];
  for (const msg of detail.messages) {
    if (msg.role !== 'user' && msg.role !== 'assistant') continue;
    const run = msg.run_id ? runsById.get(msg.run_id) : undefined;
    const ts = new Date(msg.created_at).toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
    });

    if (msg.role === 'user') {
      messages.push({
        id: msg.id,
        role: 'user',
        content: msg.content,
        timestamp: ts,
        runId: msg.run_id ?? undefined,
      });
      continue;
    }

    turnCounter += 1;
    let decision: ResponseDecisionRecordViewModel | undefined;
    let toolResults: ToolResultViewModel[] | undefined;
    let citations: SourceCitationViewModel[] | undefined;
    if (run) {
      runsByMessageId.set(msg.id, run);
      const snapshotErased =
        run.system_type === 'aura' &&
        run.effective_state_snapshot === null &&
        run.plan_record === null &&
        !msg.state_extraction_eligible &&
        (run.status === 'completed' || run.status === 'cancelled');
      decision = buildDecisionRecordFromRun(run, msg.id, `Turn #${turnCounter}`, {
        snapshotErased,
      });
      const extracted = extractToolResultsAndCitations(run.tool_results, null);
      if (extracted.toolResults.length > 0) toolResults = extracted.toolResults;
      if (extracted.citations.length > 0) citations = extracted.citations;
      turnOptions.push({ messageId: msg.id, label: `Turn #${turnCounter}` });
    }

    messages.push({
      id: msg.id,
      role: 'assistant',
      content: msg.content,
      timestamp: ts,
      toolResults,
      citations,
      decisionRecord: decision,
      errorMessage:
        msg.status === 'error'
          ? msg.error_message ?? run?.error_message ?? 'Generation failed.'
          : undefined,
      isStopped: msg.status === 'cancelled' || run?.status === 'cancelled',
      isTruncated: msg.is_truncated || run?.done_reason === 'length',
      runId: msg.run_id ?? undefined,
      runStatus: run?.status,
    });
  }

  for (const run of detail.runs) {
    if (
      (run.status === 'cancelled' || run.status === 'failed') &&
      !Array.from(runsByMessageId.values()).some((mappedRun) => mappedRun.run_id === run.run_id)
    ) {
      turnCounter += 1;
      const syntheticId = `run-${run.run_id}`;
      const tsSource = run.finished_at ?? run.created_at;
      const ts = new Date(tsSource).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
      });
      const decision = buildDecisionRecordFromRun(run, syntheticId, `Turn #${turnCounter}`);
      turnOptions.push({ messageId: syntheticId, label: `Turn #${turnCounter}` });
      messages.push({
        id: syntheticId,
        role: 'assistant',
        content: run.status === 'cancelled' ? 'Generation stopped before response text was produced.' : '',
        timestamp: ts,
        decisionRecord: decision,
        errorMessage:
          run.status === 'failed'
            ? run.error_message ?? run.error_code ?? 'Generation failed.'
            : undefined,
        isStopped: run.status === 'cancelled',
        isTruncated: run.done_reason === 'length',
        runId: run.run_id,
        runStatus: run.status,
      });
    }
  }

  return { messages, runsByMessageId, turnOptions };
}
