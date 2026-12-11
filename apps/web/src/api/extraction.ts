import { apiFetchJson } from '@/api/client';
import type { DiagnosticRunSummary } from '@/api/models';
import type { ApiStateOverviewResponse } from '@/api/state';
import type { StateFieldKey } from '@/types/aura';

export interface ExtractionProposalApi {
  field_key: StateFieldKey;
  value: string;
  scope: 'persistent' | 'task' | 'turn';
  classification: 'explicit' | 'inferred';
  source_span: string;
  span_start: number;
  span_end: number;
  confidence: number;
  reason: string;
}

export interface ExtractionBatchOutcomeApi {
  field_key: StateFieldKey;
  outcome: 'applied' | 'superseded' | 'ignored' | 'rejected';
  reason_code: string;
  reason: string;
  state_item_id: string | null;
}

export interface DiagnosticExtractionResponseApi {
  mode: 'preview' | 'apply';
  outcome: 'proposed' | 'no_op' | 'clarification_needed' | 'skipped';
  method: 'model' | 'repaired_model' | 'fallback' | 'no_op';
  skipped_reason: string | null;
  state_capture_enabled: boolean;
  would_skip_if_applied: boolean;
  prompt_version: string;
  schema_version: string;
  clarification_question: string | null;
  validation_warnings: string[];
  proposals: ExtractionProposalApi[];
  batch_outcomes: ExtractionBatchOutcomeApi[];
  conversation_id: string | null;
  source_message_id: string | null;
  run: DiagnosticRunSummary | null;
  effective_state: ApiStateOverviewResponse | null;
}

export interface DiagnosticExtractionPayload {
  message_text: string;
  conversation_id?: string | null;
  task_id?: string | null;
  has_prior_assistant_turn?: boolean | null;
}

export function previewExtractionDiagnostic(
  payload: DiagnosticExtractionPayload,
): Promise<DiagnosticExtractionResponseApi> {
  return apiFetchJson<DiagnosticExtractionResponseApi>('/api/extraction/diagnostic/preview', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function applyExtractionDiagnostic(
  payload: DiagnosticExtractionPayload,
  idempotencyKey?: string,
): Promise<DiagnosticExtractionResponseApi> {
  return apiFetchJson<DiagnosticExtractionResponseApi>('/api/extraction/diagnostic/apply', {
    method: 'POST',
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
    body: JSON.stringify(payload),
  });
}
