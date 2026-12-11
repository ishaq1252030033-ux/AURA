import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  BookOpenCheck,
  FileSearch,
  Info,
  Loader2,
  Search,
  Sparkles,
} from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { ApiRequestError } from '@/api/client';
import {
  askDocumentsDiagnostic,
  cancelDocumentIngestion,
  deleteOwnedDocument,
  fetchDocuments,
  retryDocumentIngestion,
  searchDocuments,
  uploadDocumentFile,
  type DocumentAskResultPayload,
  type DocumentRagMatchPayload,
  type DocumentSearchPayload,
} from '@/api/documents';
import { useAuth } from '@/components/auth/AuthContext';
import { SourceCitations } from '@/components/chat/SourceCitations';
import { ToolResultSummary } from '@/components/chat/ToolResultSummary';
import {
  DocumentUploadCard,
  DocumentWorkspaceGrid,
  toUnifiedDocumentItem,
} from '@/components/documents/DocumentComponents';
import {
  SourceViewerDialog,
  type SourceViewerTarget,
} from '@/components/documents/SourceViewerDialog';
import { broadcastAuraSync } from '@/lib/crossTabSync';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import type { SourceCitationViewModel, ToolResultViewModel } from '@/types/aura';

function mapMatchToCitation(match: DocumentRagMatchPayload): SourceCitationViewModel {
  const locParts: string[] = [];
  if (match.page_number !== null) {
    const labelSuffix =
      match.printed_page_label && match.printed_page_label !== String(match.page_number)
        ? ` (printed ${match.printed_page_label})`
        : '';
    locParts.push(`Page ${match.page_number}${labelSuffix}`);
  } else if (match.section_title) {
    locParts.push(match.section_title);
  }
  if (match.line_start !== null && match.line_end !== null) {
    locParts.push(`lines ${match.line_start}–${match.line_end}`);
  }
  locParts.push(match.source_id);

  return {
    id: match.chunk_id,
    title: match.document_title,
    sourceType: 'document',
    snippet: match.excerpt,
    score: match.cosine_similarity,
    chunkLabel: locParts.join(' · '),
    documentId: match.document_id,
    chunkId: match.chunk_id,
    pageNumber: match.page_number,
    printedPageLabel: match.printed_page_label,
    sectionTitle: match.section_title,
    originalFileUrl:
      match.page_number !== null
        ? `/api/documents/${match.document_id}/file#page=${match.page_number}`
        : `/api/documents/${match.document_id}/file`,
  };
}

function DocumentsWorkspace({ accountId }: { accountId: string }) {
  const queryClient = useQueryClient();
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [ragSelectedIds, setRagSelectedIds] = useState<string[]>([]);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyDocId, setBusyDocId] = useState<string | null>(null);

  const [queryText, setQueryText] = useState('');
  const [searchResult, setSearchResult] = useState<DocumentSearchPayload | null>(null);
  const [askResult, setAskResult] = useState<DocumentAskResultPayload | null>(null);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);
  const [viewerTarget, setViewerTarget] = useState<SourceViewerTarget | null>(null);

  const docsQuery = useQuery({
    queryKey: ['documents', accountId],
    queryFn: fetchDocuments,
    refetchInterval: (query) => {
      const list = query.state.data?.documents ?? [];
      const hasPending = list.some((d) => d.status === 'uploading' || d.status === 'processing');
      return hasPending ? 1500 : false;
    },
  });

  const unifiedDocs = useMemo(
    () => (docsQuery.data?.documents ?? []).map(toUnifiedDocumentItem),
    [docsQuery.data],
  );

  // Sync RAG checkbox list whenever ready documents change cleanly
  useEffect(() => {
    const readyIds = new Set(unifiedDocs.filter((d) => d.status === 'ready').map((d) => d.id));
    setRagSelectedIds((prev) => prev.filter((id) => readyIds.has(id)));
  }, [unifiedDocs]);

  const uploadMutation = useMutation({
    mutationFn: async (file: File) => {
      setUploadError(null);
      setActionError(null);
      setActionNotice(null);
      setUploadProgress(0);
      return uploadDocumentFile(file, (pct) => setUploadProgress(pct));
    },
    onSuccess: (created) => {
      setUploadProgress(null);
      setSelectedDocId(created.id);
      setActionNotice(`Uploaded "${created.filename}". Queued for isolated worker ingestion.`);
      void queryClient.invalidateQueries({ queryKey: ['documents', accountId] });
      broadcastAuraSync({ type: 'documents_changed', userId: accountId });
    },
    onError: (err) => {
      setUploadProgress(null);
      setUploadError(err instanceof Error ? err.message : 'Document upload failed.');
    },
  });

  const retryMutation = useMutation({
    mutationFn: (id: string) => {
      setBusyDocId(id);
      setActionError(null);
      setActionNotice(null);
      return retryDocumentIngestion(id);
    },
    onSuccess: (updated) => {
      setBusyDocId(null);
      setActionNotice(`Re-queued "${updated.filename}" (target v${updated.target_version}).`);
      void queryClient.invalidateQueries({ queryKey: ['documents', accountId] });
      broadcastAuraSync({ type: 'documents_changed', userId: accountId });
    },
    onError: (err) => {
      setBusyDocId(null);
      setActionError(err instanceof Error ? err.message : 'Retry failed.');
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (id: string) => {
      setBusyDocId(id);
      setActionError(null);
      setActionNotice(null);
      return cancelDocumentIngestion(id);
    },
    onSuccess: (updated) => {
      setBusyDocId(null);
      setActionNotice(`Cancelled ingestion for "${updated.filename}".`);
      void queryClient.invalidateQueries({ queryKey: ['documents', accountId] });
      broadcastAuraSync({ type: 'documents_changed', userId: accountId });
    },
    onError: (err) => {
      setBusyDocId(null);
      setActionError(err instanceof Error ? err.message : 'Cancel failed.');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => {
      setBusyDocId(id);
      setActionError(null);
      setActionNotice(null);
      return deleteOwnedDocument(id);
    },
    onSuccess: (res, id) => {
      setBusyDocId(null);
      if (selectedDocId === id) setSelectedDocId(null);
      setRagSelectedIds((prev) => prev.filter((item) => item !== id));
      setActionNotice(
        res.file_deleted
          ? `Deleted document and removed ${res.chunks_deleted} chunks cleanly.`
          : `Deleted document metadata/chunks; file cleanup queued for retry (${res.cleanup_error ?? 'pending'}).`,
      );
      void queryClient.invalidateQueries({ queryKey: ['documents', accountId] });
      broadcastAuraSync({ type: 'documents_changed', userId: accountId, deletedDocumentId: id });
    },
    onError: (err) => {
      setBusyDocId(null);
      setActionError(err instanceof Error ? err.message : 'Delete failed.');
    },
  });

  const searchMutation = useMutation({
    mutationFn: async () => {
      setDiagnosticError(null);
      setAskResult(null);
      return searchDocuments({
        query: queryText.trim(),
        document_ids: ragSelectedIds.length > 0 ? ragSelectedIds : null,
      });
    },
    onSuccess: (res) => {
      setSearchResult(res);
    },
    onError: (err) => {
      setSearchResult(null);
      setDiagnosticError(
        err instanceof ApiRequestError || err instanceof Error
          ? err.message
          : 'Document retrieval failed.',
      );
    },
  });

  const askMutation = useMutation({
    mutationFn: async () => {
      setDiagnosticError(null);
      setSearchResult(null);
      return askDocumentsDiagnostic({
        query: queryText.trim(),
        document_ids: ragSelectedIds.length > 0 ? ragSelectedIds : null,
      });
    },
    onSuccess: (res) => {
      setAskResult(res);
    },
    onError: (err) => {
      setAskResult(null);
      setDiagnosticError(
        err instanceof ApiRequestError || err instanceof Error
          ? err.message
          : 'Ask this document diagnostic failed.',
      );
    },
  });

  const readyDocs = unifiedDocs.filter((d) => d.status === 'ready');
  const citedSourceIdSet = new Set(askResult?.cited_source_ids ?? []);
  const activeRagMatches = askResult
    ? askResult.rag_result.matches.filter((m) => citedSourceIdSet.has(m.source_id))
    : (searchResult?.rag_result.matches ?? []);
  const activeCitations = activeRagMatches.map(mapMatchToCitation);
  const activeToolRecord: ToolResultViewModel[] = askResult
    ? [
        {
          id: askResult.run_id,
          toolName: 'document_rag',
          status: askResult.tool_record.status,
          inputSummary: `query="${askResult.query}" · docs=${askResult.rag_result.selected_document_ids.length || 'all ready'}`,
          outputSummary: askResult.insufficient_evidence
            ? 'Insufficient evidence'
            : `${askResult.rag_result.matches.length} excerpts · cited [${askResult.cited_source_ids.join(', ')}]`,
          latencyMs: askResult.tool_record.duration_ms,
        },
      ]
    : searchResult
      ? [
          {
            id: `search-${searchResult.rag_result.query}`,
            toolName: 'document_rag',
            status: searchResult.tool_record.status,
            inputSummary: `query="${searchResult.rag_result.query}" · top_k=${searchResult.rag_result.retrieval_config.top_k}`,
            outputSummary: searchResult.rag_result.insufficient_evidence
              ? 'No chunks above threshold'
              : `${searchResult.rag_result.matches.length} chunks (${searchResult.rag_result.total_tokens_returned} tok)`,
            latencyMs: searchResult.tool_record.duration_ms,
          },
        ]
      : [];

  return (
    <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-xl font-semibold tracking-tight text-foreground">Documents</h1>
              <Badge variant="outline">Document RAG Store</Badge>
            </div>
            <p className="mt-1 text-sm text-muted-foreground">
              Manage owner-scoped PDF, Markdown, and TXT sources indexed for the{' '}
              <code>document_rag</code> tool. Select Ready documents inside AURA chat or test them
              directly here.
            </p>
          </div>
          {docsQuery.data?.retrieval_config && (
            <Badge variant="secondary" className="font-mono text-[11px]">
              cos ≥ {docsQuery.data.retrieval_config.min_similarity.toFixed(2)} · top{' '}
              {docsQuery.data.retrieval_config.top_k} · {docsQuery.data.retrieval_config.chunking_version}
            </Badge>
          )}
        </header>

        {docsQuery.error && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>
              {docsQuery.error instanceof Error
                ? docsQuery.error.message
                : 'Unable to load your documents.'}
            </span>
          </div>
        )}

        {actionError && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{actionError}</span>
          </div>
        )}

        {actionNotice && (
          <div
            role="status"
            className="rounded-xl border border-success/30 bg-success/10 p-3 text-xs text-foreground"
          >
            {actionNotice}
          </div>
        )}

        <DocumentUploadCard
          disabled={docsQuery.isLoading}
          uploading={uploadMutation.isPending}
          uploadProgress={uploadProgress}
          maxUploadBytes={docsQuery.data?.max_upload_bytes}
          errorMessage={uploadError}
          onSelectFile={(file) => uploadMutation.mutate(file)}
        />

        <DocumentWorkspaceGrid
          documents={unifiedDocs}
          selectedDocId={selectedDocId}
          onSelectDoc={setSelectedDocId}
          actionsDisabled={false}
          ragSelectedIds={ragSelectedIds}
          onToggleRagDoc={(id) =>
            setRagSelectedIds((prev) =>
              prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
            )
          }
          onRetryDoc={(id) => retryMutation.mutate(id)}
          onCancelDoc={(id) => cancelMutation.mutate(id)}
          onDeleteDoc={(id) => deleteMutation.mutateAsync(id).then(() => undefined)}
          busyDocId={busyDocId}
        />

        {/* Bounded Module 7 RAG Search & "Ask this document" Diagnostic */}
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <BookOpenCheck className="h-4 w-4 text-primary" aria-hidden="true" />
                  <span>Ask this document</span>
                </CardTitle>
                <CardDescription>
                  Preview pgvector retrieval or run a bounded, citation-checked Ollama answer strictly
                  grounded in your selected Ready documents.
                </CardDescription>
              </div>
              <Badge variant="outline">Module 7 diagnostic</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="rag-diagnostic-query" className="text-xs font-medium text-foreground">
                Question or search query (
                {ragSelectedIds.length > 0
                  ? `${ragSelectedIds.length} selected Ready document(s)`
                  : `all ${readyDocs.length} Ready document(s)`}
                )
              </label>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  id="rag-diagnostic-query"
                  type="text"
                  maxLength={1000}
                  value={queryText}
                  onChange={(e) => setQueryText(e.target.value)}
                  disabled={searchMutation.isPending || askMutation.isPending}
                  placeholder="Ask a specific fact from your uploaded documents…"
                  className="flex-1 rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
                />
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={
                      !queryText.trim() ||
                      readyDocs.length === 0 ||
                      searchMutation.isPending ||
                      askMutation.isPending
                    }
                    onClick={() => searchMutation.mutate()}
                  >
                    {searchMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Search className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>Search chunks</span>
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={
                      !queryText.trim() ||
                      readyDocs.length === 0 ||
                      searchMutation.isPending ||
                      askMutation.isPending
                    }
                    onClick={() => askMutation.mutate()}
                  >
                    {askMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>Ask selected</span>
                  </Button>
                </div>
              </div>
              {readyDocs.length === 0 && (
                <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <Info className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                  <span>Wait for at least one document to reach Ready status before querying.</span>
                </p>
              )}
            </div>

            {diagnosticError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
                <span>{diagnosticError}</span>
              </div>
            )}

            {askResult && (
              <div className="rounded-xl border border-border bg-surface-subtle/50 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant={askResult.insufficient_evidence ? 'warning' : 'success'}>
                      {askResult.insufficient_evidence
                        ? 'Insufficient evidence'
                        : 'Grounded answer'}
                    </Badge>
                    {askResult.cited_source_ids.length > 0 && (
                      <Badge variant="primarySoft" className="font-mono">
                        cited: {askResult.cited_source_ids.join(', ')}
                      </Badge>
                    )}
                    {askResult.citation_repair_attempted && (
                      <Badge variant="outline">
                        citation repair:{' '}
                        {askResult.citation_repair_succeeded ? 'succeeded' : 'rejected'}
                      </Badge>
                    )}
                  </div>
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {askResult.model_name} · {askResult.total_tokens ?? 0} tok ·{' '}
                    {askResult.latency_ms} ms
                  </span>
                </div>

                <p className="text-sm leading-relaxed text-foreground whitespace-pre-wrap break-words">
                  {askResult.answer}
                </p>
              </div>
            )}

            {searchResult && searchResult.rag_result.insufficient_evidence && (
              <div className="flex items-start gap-2 rounded-xl border border-warning-border bg-warning-soft p-3 text-xs text-foreground">
                <FileSearch className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
                <span>
                  {searchResult.rag_result.insufficient_reason ??
                    'No document excerpts met the similarity threshold.'}
                </span>
              </div>
            )}

            <ToolResultSummary toolResults={activeToolRecord} />

            {activeCitations.length > 0 && (
              <SourceCitations
                citations={activeCitations}
                defaultExpanded
                onInspectSource={(cite) => {
                  if (cite.documentId && cite.chunkId) {
                    setViewerTarget({
                      documentId: cite.documentId,
                      chunkId: cite.chunkId,
                      fallbackTitle: cite.title,
                    });
                  }
                }}
              />
            )}
          </CardContent>
        </Card>
      </div>

      <SourceViewerDialog target={viewerTarget} onClose={() => setViewerTarget(null)} />
    </div>
  );
}

export function DocumentsPage() {
  const { user } = useAuth();
  if (!user) return null;
  return <DocumentsWorkspace key={user.id} accountId={user.id} />;
}
