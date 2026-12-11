import { apiFetchJson } from '@/api/client';
import type {
  ActiveTaskViewModel,
  PreferenceScope,
  PreferenceSource,
  StateChangeEventViewModel,
  StateFieldKey,
  StateItemViewModel,
} from '@/types/aura';

export interface StateFieldDefinition {
  key: StateFieldKey;
  label: string;
  helperText: string;
  options?: Array<{ value: string; label: string }>;
  placeholder?: string;
}

export const STATE_FIELD_DEFINITIONS: StateFieldDefinition[] = [
  {
    key: 'answer_length',
    label: 'Answer length',
    helperText: 'Controls default depth and length of assistant explanations.',
    options: [
      { value: 'concise', label: 'Concise' },
      { value: 'balanced', label: 'Balanced' },
      { value: 'detailed', label: 'Detailed' },
      { value: 'step_by_step', label: 'Step by step' },
    ],
  },
  {
    key: 'language',
    label: 'Language',
    helperText: 'Preferred response language tag (e.g., en, ur, es, bilingual_en_ur).',
    options: [
      { value: 'en', label: 'English (en)' },
      { value: 'ur', label: 'Urdu (ur)' },
      { value: 'bilingual_en_ur', label: 'Bilingual EN + UR' },
      { value: 'es', label: 'Spanish (es)' },
      { value: 'fr', label: 'French (fr)' },
      { value: 'ar', label: 'Arabic (ar)' },
    ],
    placeholder: 'e.g., en, ur, bilingual_en_ur',
  },
  {
    key: 'example_style',
    label: 'Example style',
    helperText: 'Preferred style for illustrations and examples.',
    options: [
      { value: 'code_first', label: 'Code first' },
      { value: 'real_world', label: 'Real world' },
      { value: 'mathematical', label: 'Mathematical' },
      { value: 'minimal', label: 'Minimal' },
      { value: 'stepwise', label: 'Stepwise' },
    ],
  },
  {
    key: 'knowledge_level',
    label: 'Knowledge level',
    helperText: 'Calibrates assumed background depth and terminology.',
    options: [
      { value: 'beginner', label: 'Beginner' },
      { value: 'intermediate', label: 'Intermediate' },
      { value: 'advanced', label: 'Advanced' },
      { value: 'expert', label: 'Expert' },
    ],
  },
  {
    key: 'current_goal',
    label: 'Current goal',
    helperText: 'Short description of your active goal (2–280 characters).',
    placeholder: 'e.g., Prepare database migration review notes',
  },
  {
    key: 'urgency',
    label: 'Urgency',
    helperText: 'Signals time sensitivity for directness vs deep background.',
    options: [
      { value: 'low', label: 'Low' },
      { value: 'normal', label: 'Normal' },
      { value: 'high', label: 'High' },
      { value: 'immediate', label: 'Immediate' },
    ],
  },
];

export const STATE_FIELD_LABELS: Record<StateFieldKey, string> = {
  answer_length: 'Answer length',
  language: 'Language',
  example_style: 'Example style',
  knowledge_level: 'Knowledge level',
  current_goal: 'Current goal',
  urgency: 'Urgency',
};

export interface ConversationSummaryApi {
  id: string;
  system_type: 'aura' | 's1' | 's2' | 's3' | 's4';
  title: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiStateItem {
  id: string;
  user_id: string;
  field_key: StateFieldKey;
  value: string;
  scope: 'persistent' | 'task' | 'turn';
  conversation_id: string | null;
  task_id: string | null;
  turn_id: string | null;
  origin: 'explicit' | 'inferred' | 'manual';
  source_message_id: string | null;
  confidence: number | null;
  priority: number;
  active_status: 'active' | 'overridden' | 'superseded' | 'expired' | 'disabled' | 'deleted';
  expiry: string | null;
  revision: number;
  memory_generation: number;
  key_generation: number;
  source_sequence_num: number | null;
  change_reason: string | null;
  superseded_by_id: string | null;
  overridden_by_value: string | null;
  overridden_by_scope: 'persistent' | 'task' | 'turn' | null;
  created_at: string;
  updated_at: string;
}

export interface ApiEffectiveFieldValue {
  field_key: StateFieldKey;
  value: string;
  winning_item_id: string;
  revision: number;
  scope: 'persistent' | 'task' | 'turn';
  origin: 'explicit' | 'inferred' | 'manual';
  confidence: number | null;
  priority: number;
  decision_reason: string;
  overridden_persistent: {
    state_item_id: string;
    value: string;
    revision: number;
    scope: 'persistent';
    origin: 'explicit' | 'inferred' | 'manual';
  } | null;
}

export interface ApiTask {
  id: string;
  user_id: string;
  conversation_id: string;
  goal: string;
  status: 'active' | 'completed' | 'expired';
  started_at: string;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiStateOverviewResponse {
  resolved: Partial<Record<StateFieldKey, ApiEffectiveFieldValue>>;
  items: ApiStateItem[];
  active_task: ApiTask | null;
  memory_generation: number;
  state_capture_enabled: boolean;
  memory_retention_enabled: boolean;
}

export interface ApiStateEvent {
  id: string;
  state_item_id: string | null;
  field_key: StateFieldKey | null;
  old_value: unknown;
  new_value: unknown;
  operation: string;
  outcome: string;
  reason_code: string | null;
  reason: string;
  source: string;
  memory_generation: number;
  run_id: string | null;
  request_id: string | null;
  created_at: string;
}

export interface ApiStateEventsPageResponse {
  items: ApiStateEvent[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiForgetPreferenceResponse {
  forgotten: boolean;
  field_key: StateFieldKey;
  deleted_items_count: number;
  runs_scrubbed_count: number;
  key_generation: number;
  memory_generation: number;
}

export interface ApiEndTaskResponse {
  task: ApiTask;
  expired_items_count: number;
}

function formatRelativeTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatUnknownEventValue(val: unknown): string {
  if (val === null || val === undefined) return 'Cleared';
  if (typeof val === 'string') return val;
  if (typeof val === 'object') {
    const obj = val as Record<string, unknown>;
    if (typeof obj.goal === 'string') return `Task: ${obj.goal}`;
    if (typeof obj.status === 'string') return `Task ${obj.status}`;
    if ('value' in obj && obj.value !== undefined) return String(obj.value);
    return JSON.stringify(val);
  }
  return String(val);
}

export function mapApiTaskToViewModel(task: ApiTask | null): ActiveTaskViewModel | null {
  if (!task) return null;
  return {
    id: task.id,
    conversationId: task.conversation_id,
    goal: task.goal,
    status: task.status,
    startedAt: task.started_at,
  };
}

export function mapApiStateItemToViewModel(item: ApiStateItem): StateItemViewModel {
  return {
    id: item.id,
    fieldKey: item.field_key,
    label: STATE_FIELD_LABELS[item.field_key] ?? item.field_key,
    value: item.value,
    scope: item.scope as PreferenceScope,
    source: item.origin as PreferenceSource,
    updatedAt: formatRelativeTime(item.updated_at),
    confidence: item.confidence,
    status: item.active_status,
    priority: item.priority,
    revision: item.revision,
    expiry: item.expiry,
    changeReason: item.change_reason ?? 'Recorded user preference.',
    taskId: item.task_id,
    overriddenByValue: item.overridden_by_value ?? undefined,
    overriddenByScope: (item.overridden_by_scope as PreferenceScope | null) ?? undefined,
  };
}

export function mapApiStateEventToViewModel(ev: ApiStateEvent): StateChangeEventViewModel {
  const preferenceName = ev.field_key
    ? (STATE_FIELD_LABELS[ev.field_key] ?? ev.field_key)
    : 'Task lifecycle';
  return {
    id: ev.id,
    fieldKey: ev.field_key,
    preferenceName,
    previousValue:
      ev.old_value === null || ev.old_value === undefined
        ? null
        : formatUnknownEventValue(ev.old_value),
    newValue: formatUnknownEventValue(ev.new_value),
    scope: ev.field_key ? 'persistent' : 'system',
    timestamp: formatRelativeTime(ev.created_at),
    source: ev.source as PreferenceSource,
    reason: ev.reason,
    operation: ev.operation,
    outcome: ev.outcome,
    reasonCode: ev.reason_code,
  };
}

export function fetchConversations(signal?: AbortSignal): Promise<ConversationSummaryApi[]> {
  return apiFetchJson<ConversationSummaryApi[]>('/api/conversations', { signal });
}

export function createConversation(payload: {
  system_type?: 'aura' | 's1' | 's2' | 's3' | 's4';
  title?: string;
}): Promise<ConversationSummaryApi> {
  return apiFetchJson<ConversationSummaryApi>('/api/conversations', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function fetchStateOverview(params?: {
  conversationId?: string | null;
  taskId?: string | null;
  signal?: AbortSignal;
}): Promise<ApiStateOverviewResponse> {
  const qs = new URLSearchParams();
  if (params?.conversationId) qs.set('conversation_id', params.conversationId);
  if (params?.taskId) qs.set('task_id', params.taskId);
  const query = qs.toString();
  return apiFetchJson<ApiStateOverviewResponse>(`/api/state${query ? `?${query}` : ''}`, {
    signal: params?.signal,
  });
}

export function fetchStateEvents(params?: {
  fieldKey?: StateFieldKey;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}): Promise<ApiStateEventsPageResponse> {
  const qs = new URLSearchParams();
  if (params?.fieldKey) qs.set('field_key', params.fieldKey);
  if (params?.limit !== undefined) qs.set('limit', String(params.limit));
  if (params?.offset !== undefined) qs.set('offset', String(params.offset));
  const query = qs.toString();
  return apiFetchJson<ApiStateEventsPageResponse>(
    `/api/state/events${query ? `?${query}` : ''}`,
    { signal: params?.signal },
  );
}

export function createManualPreference(
  payload: {
    field_key: StateFieldKey;
    value: string;
    scope: 'persistent' | 'task';
    conversation_id?: string | null;
    task_id?: string | null;
    change_reason?: string;
  },
  idempotencyKey?: string,
): Promise<ApiStateItem> {
  return apiFetchJson<ApiStateItem>('/api/state', {
    method: 'POST',
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
    body: JSON.stringify(payload),
  });
}

export function updateManualPreference(
  stateItemId: string,
  payload: {
    expected_revision: number;
    value?: string;
    scope?: 'persistent' | 'task';
    conversation_id?: string | null;
    task_id?: string | null;
    change_reason?: string;
  },
  idempotencyKey?: string,
): Promise<ApiStateItem> {
  return apiFetchJson<ApiStateItem>(`/api/state/${stateItemId}`, {
    method: 'PATCH',
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
    body: JSON.stringify(payload),
  });
}

export function forgetPreferenceItem(
  stateItemId: string,
  expectedRevision?: number,
): Promise<ApiForgetPreferenceResponse> {
  const qs = expectedRevision ? `?expected_revision=${expectedRevision}` : '';
  return apiFetchJson<ApiForgetPreferenceResponse>(`/api/state/${stateItemId}${qs}`, {
    method: 'DELETE',
  });
}

export function forgetPreferenceKey(fieldKey: StateFieldKey): Promise<ApiForgetPreferenceResponse> {
  return apiFetchJson<ApiForgetPreferenceResponse>(`/api/state/key/${fieldKey}`, {
    method: 'DELETE',
  });
}

export function startConversationTask(
  conversationId: string,
  goal: string,
  idempotencyKey?: string,
): Promise<ApiTask> {
  return apiFetchJson<ApiTask>(`/api/conversations/${conversationId}/tasks`, {
    method: 'POST',
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
    body: JSON.stringify({ goal }),
  });
}

export function endConversationTask(
  taskId: string,
  idempotencyKey?: string,
): Promise<ApiEndTaskResponse> {
  return apiFetchJson<ApiEndTaskResponse>(`/api/tasks/${taskId}/end`, {
    method: 'POST',
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
  });
}
