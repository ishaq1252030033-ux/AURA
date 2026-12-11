import { apiFetchJson, apiUploadWithProgress } from '@/api/client';
import type { DocumentIngestionStatus } from '@/types/aura';

export interface DocumentJobSummary {
  job_id: string;
  status: string;
  stage: string | null;
  attempts: number;
  max_attempts: number;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ApiDocumentItem {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  content_hash: string;
  status: DocumentIngestionStatus;
  active_version: number;
  target_version: number;
  chunk_count: number | null;
  page_count: number | null;
  has_custom_page_labels: boolean;
  page_numbering_note: string | null;
  chunking_version: string | null;
  embedding_model: string | null;
  embedding_revision: string | null;
  error_message: string | null;
  preview_excerpt: string | null;
  duplicate_of_document_id: string | null;
  latest_job: DocumentJobSummary | null;
  created_at: string;
  updated_at: string;
}

export interface RetrievalConfigSnapshot {
  top_k: number;
  min_similarity: number;
  max_tokens: number;
  namespace_policy: string;
  embedding_model: string;
  embedding_revision: string;
  embedding_dimension: number;
  chunking_version: string;
  similarity_metric: string;
  distance_operator: string;
  dedupe_by_message: boolean;
}

export interface DocumentListPayload {
  documents: ApiDocumentItem[];
  max_upload_bytes: number;
  allowed_extensions: string[];
  retrieval_config: RetrievalConfigSnapshot;
}

export interface DocumentDeletePayload {
  deleted: boolean;
  document_id: string;
  chunks_deleted: number;
  jobs_cancelled: number;
  file_deleted: boolean;
  cleanup_status: 'completed' | 'pending_retry';
  cleanup_error: string | null;
}

export interface DocumentChunkSourcePayload {
  chunk_id: string;
  document_id: string;
  document_title: string;
  source_id: string;
  mime_type: string;
  ingestion_version: number;
  chunk_index: number;
  chunk_text: string;
  page_number: number | null;
  printed_page_label: string | null;
  section_title: string | null;
  line_start: number | null;
  line_end: number | null;
  token_count: number | null;
  char_start: number | null;
  char_end: number | null;
  chunking_version: string | null;
  embedding_model: string | null;
  embedding_revision: string | null;
  page_numbering_note: string;
  original_file_url: string;
}

export interface DocumentRagMatchPayload {
  source_id: string;
  chunk_id: string;
  document_id: string;
  document_title: string;
  chunk_index: number;
  page_number: number | null;
  printed_page_label: string | null;
  section_title: string | null;
  line_start: number | null;
  line_end: number | null;
  excerpt: string;
  token_count: number;
  cosine_similarity: number;
  cosine_distance: number;
  embedding_model: string;
  embedding_revision: string;
  chunking_version: string;
}

export interface DocumentRagResultPayload {
  query: string;
  selected_document_ids: string[];
  matches: DocumentRagMatchPayload[];
  total_tokens_returned: number;
  insufficient_evidence: boolean;
  insufficient_reason: string | null;
  retrieval_config: RetrievalConfigSnapshot;
}

export interface ToolExecutionRecordPayload {
  tool_name: 'calculator' | 'document_rag';
  validated_arguments: Record<string, unknown>;
  status: 'success' | 'error';
  result: Record<string, unknown> | null;
  duration_ms: number;
  error_code: string | null;
  error_message: string | null;
  run_id: string | null;
}

export interface DocumentSearchPayload {
  rag_result: DocumentRagResultPayload;
  tool_record: ToolExecutionRecordPayload;
}

export interface DocumentAskResultPayload {
  run_id: string;
  query: string;
  answer: string;
  insufficient_evidence: boolean;
  cited_source_ids: string[];
  invalid_citations_detected: string[];
  citation_repair_attempted: boolean;
  citation_repair_succeeded: boolean;
  rag_result: DocumentRagResultPayload;
  tool_record: ToolExecutionRecordPayload;
  model_name: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  latency_ms: number;
}

export interface CalculatorResultPayload {
  expression: string;
  value: number | null;
  formatted_value: string | null;
  precision_note: string;
  error_code: string | null;
  error_message: string | null;
}

export interface CalculatorDiagnosticPayload {
  calculator: CalculatorResultPayload;
  tool_record: ToolExecutionRecordPayload;
}

export function fetchDocuments(): Promise<DocumentListPayload> {
  return apiFetchJson<DocumentListPayload>('/api/documents');
}

export function uploadDocumentFile(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<ApiDocumentItem> {
  const formData = new FormData();
  formData.append('file', file);
  return apiUploadWithProgress<ApiDocumentItem>('/api/documents', formData, onProgress);
}

export function fetchDocumentChunkSource(
  documentId: string,
  chunkId: string,
): Promise<DocumentChunkSourcePayload> {
  return apiFetchJson<DocumentChunkSourcePayload>(
    `/api/documents/${encodeURIComponent(documentId)}/chunks/${encodeURIComponent(chunkId)}`,
  );
}

export function retryDocumentIngestion(documentId: string): Promise<ApiDocumentItem> {
  return apiFetchJson<ApiDocumentItem>(
    `/api/documents/${encodeURIComponent(documentId)}/retry`,
    { method: 'POST' },
  );
}

export function cancelDocumentIngestion(documentId: string): Promise<ApiDocumentItem> {
  return apiFetchJson<ApiDocumentItem>(
    `/api/documents/${encodeURIComponent(documentId)}/cancel`,
    { method: 'POST' },
  );
}

export function deleteOwnedDocument(documentId: string): Promise<DocumentDeletePayload> {
  return apiFetchJson<DocumentDeletePayload>(
    `/api/documents/${encodeURIComponent(documentId)}`,
    { method: 'DELETE' },
  );
}

export function searchDocuments(payload: {
  query: string;
  document_ids?: string[] | null;
  top_k?: number | null;
  min_similarity?: number | null;
}): Promise<DocumentSearchPayload> {
  return apiFetchJson<DocumentSearchPayload>('/api/documents/search', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function askDocumentsDiagnostic(payload: {
  query: string;
  document_ids?: string[] | null;
  top_k?: number | null;
  min_similarity?: number | null;
}): Promise<DocumentAskResultPayload> {
  const res = await apiFetchJson<{ result: DocumentAskResultPayload }>('/api/documents/ask', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.result;
}

export function runCalculatorDiagnostic(expression: string): Promise<CalculatorDiagnosticPayload> {
  return apiFetchJson<CalculatorDiagnosticPayload>('/api/tools/calculator', {
    method: 'POST',
    body: JSON.stringify({ expression }),
  });
}
