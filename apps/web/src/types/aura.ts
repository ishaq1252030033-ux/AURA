export type SystemId = 'aura' | 's1' | 's2' | 's3' | 's4';

export type StateFieldKey =
  | 'answer_length'
  | 'language'
  | 'example_style'
  | 'knowledge_level'
  | 'current_goal'
  | 'urgency';

export type PreferenceScope = 'turn' | 'task' | 'conversation' | 'persistent' | 'global';

export type PreferenceSource =
  | 'explicit_user'
  | 'explicit'
  | 'inferred'
  | 'manual'
  | 'system_default'
  | 'system'
  | 'imported';

export type PreferenceStatus =
  | 'active'
  | 'overridden'
  | 'superseded'
  | 'expired'
  | 'disabled'
  | 'deleted';

export interface StateItemViewModel {
  id: string;
  fieldKey: StateFieldKey;
  label: string;
  value: string;
  scope: PreferenceScope;
  source: PreferenceSource;
  updatedAt: string;
  confidence: number | null;
  status: PreferenceStatus;
  priority: number;
  revision: number;
  expiry: string | null;
  changeReason: string;
  taskId?: string | null;
  overriddenByValue?: string;
  overriddenByScope?: PreferenceScope;
}

export interface StateChangeEventViewModel {
  id: string;
  fieldKey: StateFieldKey | null;
  preferenceName: string;
  previousValue: string | null;
  newValue: string;
  scope: PreferenceScope | 'system';
  timestamp: string;
  source: PreferenceSource;
  reason: string;
  operation?: string;
  outcome?: string;
  reasonCode?: string | null;
  isTemporaryOverride?: boolean;
  preservedPersistentValue?: string;
}

export interface ActiveTaskViewModel {
  id: string;
  conversationId: string;
  goal: string;
  status: 'active' | 'completed' | 'expired';
  startedAt: string;
}

export interface SourceCitationViewModel {
  id: string;
  title: string;
  sourceType: 'document' | 'conversation_memory';
  snippet: string;
  score: number;
  chunkLabel?: string;
  documentId?: string;
  chunkId?: string;
  pageNumber?: number | null;
  printedPageLabel?: string | null;
  sectionTitle?: string | null;
  originalFileUrl?: string;
}

export interface ToolResultViewModel {
  id: string;
  toolName: 'calculator' | 'document_rag';
  status: 'success' | 'error';
  inputSummary: string;
  outputSummary: string;
  latencyMs: number;
}

export interface AppliedPreferenceSummary {
  fieldKey: StateFieldKey;
  label: string;
  value: string;
  scope: PreferenceScope;
}

export interface ResponseDecisionRecordViewModel {
  turnId: string;
  messageId: string;
  appliedPreferences: AppliedPreferenceSummary[];
  currentGoal: string | null;
  selectedAction: string;
  retrievedSources: SourceCitationViewModel[];
  decisionSummary: string;
  modelName: string;
  promptBundleVersion: string;
  totalTokens: number;
  latencyMs: number;
  doneReason?: string | null;
  isTruncated?: boolean;
  snapshotCleared?: boolean;
}

export type PipelineStageKey =
  | 'extract'
  | 'update_state'
  | 'retrieve'
  | 'plan'
  | 'act'
  | 'respond'
  | 'finalize';

export interface PipelineStageState {
  key: PipelineStageKey;
  label: string;
  status: 'pending' | 'active' | 'completed' | 'error';
  durationMs?: number;
}

export interface ChatMessageViewModel {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  citations?: SourceCitationViewModel[];
  toolResults?: ToolResultViewModel[];
  decisionRecord?: ResponseDecisionRecordViewModel;
  errorMessage?: string;
  isStopped?: boolean;
  isTruncated?: boolean;
  runId?: string;
  runStatus?: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
}

export type DocumentIngestionStatus =
  | 'uploading'
  | 'processing'
  | 'ready'
  | 'failed'
  | 'cancelled';

export interface DocumentItemViewModel {
  id: string;
  filename: string;
  mimeType: string;
  sizeBytes: number;
  chunkCount: number | null;
  status: DocumentIngestionStatus;
  uploadedAt: string;
  errorDetail?: string;
  previewExcerpt?: string;
}

export interface EvaluationSystemMetricsViewModel {
  systemId: SystemId;
  systemLabel: string;
  taskQuality: number | null;
  preferenceAdherence: number | null;
  toolAccuracy: number | null;
  statePrecision: number | null;
  stateRecall: number | null;
  conflictResolution: number | null;
  avgTokens: number | null;
  avgLatencyMs: number | null;
}

export interface EvaluationCaseResultViewModel {
  id: string;
  caseTitle: string;
  category: string;
  auraScore: number;
  baselineBestScore: number;
  notes: string;
}

export interface EvaluationExperimentViewModel {
  id: string;
  name: string;
  datasetVersion: string;
  promptBundleVersion: string;
  modelName: string;
  status: 'idle' | 'running' | 'completed' | 'failed';
  completedCases: number;
  totalCases: number;
  metrics: EvaluationSystemMetricsViewModel[];
  caseDetails: EvaluationCaseResultViewModel[];
}

export const CHAT_INPUT_MAX_CHARS = 4000;
