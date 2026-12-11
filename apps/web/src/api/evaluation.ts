import { apiDownloadFile, apiFetchJson, apiUploadWithProgress } from '@/api/client';
import type { components } from '@/api/schema.generated';

export type DatasetCatalogEntry = components['schemas']['DatasetCatalogEntry'];
export type DatasetCatalogResponse = components['schemas']['DatasetCatalogResponse'];
export type AblationVariantCatalogItem = components['schemas']['AblationVariantCatalogItem'];
export type DatasetCaseSummary = components['schemas']['DatasetCaseSummary'];
export type DatasetCasesResponse = components['schemas']['DatasetCasesResponse'];
export type ExperimentCreateRequest = components['schemas']['ExperimentCreateRequest'];
export type ExperimentSummaryItem = components['schemas']['ExperimentSummaryItem'];
export type ExperimentListResponse = components['schemas']['ExperimentListResponse'];
export type ExperimentDetailResponse = components['schemas']['ExperimentDetailResponse'];
export type CaseRunItem = components['schemas']['CaseRunItem'];
export type ExperimentResultsPageResponse = components['schemas']['ExperimentResultsPageResponse'];
export type CaseRunInspectionResponse = components['schemas']['CaseRunInspectionResponse'];
export type CaseRunModelCallItem = components['schemas']['CaseRunModelCallItem'];
export type EvaluationSourceResponse = components['schemas']['EvaluationSourceResponse'];
export type AnswerReviewJudgmentSchema = components['schemas']['AnswerReviewJudgmentSchema'];
export type AnswerReviewImportRequest = components['schemas']['AnswerReviewImportRequest'];
export type AnswerReviewImportResponse = components['schemas']['AnswerReviewImportResponse'];
export type AnswerReviewSummaryResponse = components['schemas']['AnswerReviewSummaryResponse'];

export type SystemType = components['schemas']['AblationVariantCatalogItem']['system_type'];
export type DenominatorView = 'all_eligible_attempted' | 'conditional_completed_only';

export interface ExperimentResultsFilter {
  system_type?: SystemType;
  category?: string;
  case_id?: string;
  repetition?: number;
  status?: 'pending' | 'running' | 'completed' | 'failed' | 'blocked' | 'cancelled';
  metric_failure?:
    | 'any_failure'
    | 'state_mismatch'
    | 'tool_mismatch'
    | 'calculator_mismatch'
    | 'citation_invalid'
    | 'explicit_constraint_failed';
  offset?: number;
  limit?: number;
}

export function fetchEvaluationDatasets(signal?: AbortSignal): Promise<DatasetCatalogResponse> {
  return apiFetchJson<DatasetCatalogResponse>('/api/evaluation/datasets', { signal });
}

export function fetchDatasetCases(
  datasetVersion: string,
  split: 'dev' | 'validation' | 'held_out_candidate',
  signal?: AbortSignal,
): Promise<DatasetCasesResponse> {
  const qs = new URLSearchParams({ split });
  return apiFetchJson<DatasetCasesResponse>(
    `/api/evaluation/datasets/${encodeURIComponent(datasetVersion)}/cases?${qs.toString()}`,
    { signal },
  );
}

export function fetchExperiments(
  offset = 0,
  limit = 25,
  signal?: AbortSignal,
): Promise<ExperimentListResponse> {
  const qs = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  return apiFetchJson<ExperimentListResponse>(`/api/evaluation/experiments?${qs.toString()}`, {
    signal,
  });
}

export function fetchExperimentDetail(
  experimentId: string,
  signal?: AbortSignal,
): Promise<ExperimentDetailResponse> {
  return apiFetchJson<ExperimentDetailResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}`,
    { signal },
  );
}

export function createExperiment(
  payload: ExperimentCreateRequest,
  idempotencyKey?: string,
): Promise<ExperimentDetailResponse> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) {
    headers['Idempotency-Key'] = idempotencyKey;
  }
  return apiFetchJson<ExperimentDetailResponse>('/api/evaluation/experiments', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  });
}

export function startExperiment(experimentId: string): Promise<ExperimentDetailResponse> {
  return apiFetchJson<ExperimentDetailResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/start`,
    { method: 'POST' },
  );
}

export function cancelExperiment(experimentId: string): Promise<ExperimentDetailResponse> {
  return apiFetchJson<ExperimentDetailResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/cancel`,
    { method: 'POST' },
  );
}

export function resumeExperiment(experimentId: string): Promise<ExperimentDetailResponse> {
  return apiFetchJson<ExperimentDetailResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/resume`,
    { method: 'POST' },
  );
}

export function fetchExperimentResults(
  experimentId: string,
  filters: ExperimentResultsFilter = {},
  signal?: AbortSignal,
): Promise<ExperimentResultsPageResponse> {
  const qs = new URLSearchParams();
  if (filters.system_type) qs.set('system_type', filters.system_type);
  if (filters.category) qs.set('category', filters.category);
  if (filters.case_id) qs.set('case_id', filters.case_id);
  if (filters.repetition !== undefined) qs.set('repetition', String(filters.repetition));
  if (filters.status) qs.set('status', filters.status);
  if (filters.metric_failure) qs.set('metric_failure', filters.metric_failure);
  qs.set('offset', String(filters.offset ?? 0));
  qs.set('limit', String(filters.limit ?? 25));
  return apiFetchJson<ExperimentResultsPageResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/results?${qs.toString()}`,
    { signal },
  );
}

export function fetchCaseRunDetail(
  experimentId: string,
  caseRunId: string,
  signal?: AbortSignal,
): Promise<CaseRunInspectionResponse> {
  return apiFetchJson<CaseRunInspectionResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/case-runs/${encodeURIComponent(caseRunId)}`,
    { signal },
  );
}

export function fetchEvaluationSource(
  experimentId: string,
  caseRunId: string,
  sourceId: string,
  signal?: AbortSignal,
): Promise<EvaluationSourceResponse> {
  return apiFetchJson<EvaluationSourceResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/case-runs/${encodeURIComponent(caseRunId)}/sources/${encodeURIComponent(sourceId)}`,
    { signal },
  );
}

export function downloadExperimentJson(experimentId: string) {
  return apiDownloadFile(`/api/evaluation/experiments/${encodeURIComponent(experimentId)}/export`);
}

export function downloadExperimentCsv(
  experimentId: string,
  options: { systemType?: SystemType; denominatorView?: DenominatorView } = {},
) {
  const qs = new URLSearchParams();
  if (options.systemType) qs.set('system_type', options.systemType);
  if (options.denominatorView) qs.set('denominator_view', options.denominatorView);
  const query = qs.toString();
  return apiDownloadFile(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/export.csv${query ? `?${query}` : ''}`,
  );
}

export function fetchAnswerReviewSummary(
  experimentId: string,
  signal?: AbortSignal,
): Promise<AnswerReviewSummaryResponse> {
  return apiFetchJson<AnswerReviewSummaryResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/answer-reviews`,
    { signal },
  );
}

export function downloadAnswerReviewPacket(
  experimentId: string,
  options: {
    format?: 'json' | 'csv';
    includeOwnerMapping?: boolean;
    role?: 'reviewer' | 'adjudicator';
  } = {},
) {
  const qs = new URLSearchParams();
  if (options.format) qs.set('format', options.format);
  if (options.includeOwnerMapping) qs.set('include_owner_mapping', 'true');
  if (options.role) qs.set('role', options.role);
  const query = qs.toString();
  return apiDownloadFile(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/answer-reviews/packet${query ? `?${query}` : ''}`,
  );
}

export function importAnswerReviewsJson(
  experimentId: string,
  payload: AnswerReviewImportRequest,
): Promise<AnswerReviewImportResponse> {
  return apiFetchJson<AnswerReviewImportResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/answer-reviews/import`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export function uploadAnswerReviewsFile(
  experimentId: string,
  file: File,
  allowSyntheticTest = false,
  onProgress?: (percent: number) => void,
): Promise<AnswerReviewImportResponse> {
  const form = new FormData();
  form.append('file', file);
  form.append('allow_synthetic_test', allowSyntheticTest ? 'true' : 'false');
  return apiUploadWithProgress<AnswerReviewImportResponse>(
    `/api/evaluation/experiments/${encodeURIComponent(experimentId)}/answer-reviews/import-file`,
    form,
    onProgress,
  );
}
