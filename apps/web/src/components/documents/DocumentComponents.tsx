import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ExternalLink,
  FileText,
  Info,
  Loader2,
  RotateCcw,
  Trash2,
  Upload,
  XCircle,
} from 'lucide-react';
import { useRef, useState, type DragEvent } from 'react';

import type { ApiDocumentItem } from '@/api/documents';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AccessibleDialog } from '@/components/ui/dialog';
import { Tooltip } from '@/components/ui/tooltip';
import type { DocumentIngestionStatus, DocumentItemViewModel } from '@/types/aura';

export function DocumentStatusBadge({ status }: { status: DocumentIngestionStatus }) {
  switch (status) {
    case 'uploading':
      return (
        <Badge variant="primarySoft">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          <span>Queued</span>
        </Badge>
      );
    case 'processing':
      return (
        <Badge variant="warning">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          <span>Processing</span>
        </Badge>
      );
    case 'ready':
      return (
        <Badge variant="success">
          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
          <span>Ready</span>
        </Badge>
      );
    case 'failed':
      return (
        <Badge variant="destructive">
          <XCircle className="h-3 w-3" aria-hidden="true" />
          <span>Failed</span>
        </Badge>
      );
    case 'cancelled':
      return (
        <Badge variant="secondary">
          <Ban className="h-3 w-3" aria-hidden="true" />
          <span>Cancelled</span>
        </Badge>
      );
  }
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export type UnifiedDocumentItem = DocumentItemViewModel & {
  activeVersion?: number;
  targetVersion?: number;
  pageCount?: number | null;
  hasCustomPageLabels?: boolean;
  pageNumberingNote?: string | null;
  chunkingVersion?: string | null;
  embeddingModel?: string | null;
  embeddingRevision?: string | null;
  duplicateOfDocumentId?: string | null;
  latestJob?: ApiDocumentItem['latest_job'];
};

export function toUnifiedDocumentItem(doc: ApiDocumentItem): UnifiedDocumentItem {
  return {
    id: doc.id,
    filename: doc.filename,
    mimeType: doc.mime_type,
    sizeBytes: doc.size_bytes,
    chunkCount: doc.chunk_count,
    status: doc.status,
    uploadedAt: new Date(doc.created_at).toLocaleString(),
    errorDetail: doc.error_message ?? undefined,
    previewExcerpt: doc.preview_excerpt ?? undefined,
    activeVersion: doc.active_version,
    targetVersion: doc.target_version,
    pageCount: doc.page_count,
    hasCustomPageLabels: doc.has_custom_page_labels,
    pageNumberingNote: doc.page_numbering_note,
    chunkingVersion: doc.chunking_version,
    embeddingModel: doc.embedding_model,
    embeddingRevision: doc.embedding_revision,
    duplicateOfDocumentId: doc.duplicate_of_document_id,
    latestJob: doc.latest_job,
  };
}

export function DocumentUploadCard({
  disabled = true,
  availabilityReason = 'Document upload, chunking, and embedding arrive in Module 7 (/api/documents).',
  uploading = false,
  uploadProgress = null,
  maxUploadBytes = 10 * 1024 * 1024,
  errorMessage = null,
  onSelectFile,
}: {
  disabled?: boolean;
  availabilityReason?: string;
  uploading?: boolean;
  uploadProgress?: number | null;
  maxUploadBytes?: number;
  errorMessage?: string | null;
  onSelectFile?: (file: File) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragActive, setDragActive] = useState(false);

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0 || disabled || uploading || !onSelectFile) return;
    onSelectFile(files[0]);
  };

  const onDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    if (!disabled && !uploading) setDragActive(true);
  };

  const onDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
  };

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
    handleFiles(e.dataTransfer.files);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload Documents for RAG</CardTitle>
        <CardDescription>
          PDF, Markdown (<code>.md</code>), and plain text (<code>.txt</code>) files (up to{' '}
          {formatBytes(maxUploadBytes)}) are parsed in an isolated worker, chunked deterministically,
          embedded on CPU, and stored in <code>pgvector</code> strictly under your account.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {errorMessage && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{errorMessage}</span>
          </div>
        )}

        <div
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          onDrop={onDrop}
          className={`flex flex-col items-center justify-center rounded-2xl border border-dashed px-6 py-8 text-center aura-transition ${
            dragActive
              ? 'border-primary bg-primary-soft/40'
              : 'border-border bg-surface-subtle/60'
          }`}
        >
          <Upload className="h-6 w-6 text-muted-foreground" aria-hidden="true" />
          <p className="mt-2 text-sm font-medium text-foreground">
            Drop Markdown, TXT, or PDF files here
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Explicit document uploads are user-curated RAG sources (separate from conversation-memory
            retention) and remain private to your account.
          </p>

          <input
            ref={inputRef}
            id="document-upload-input"
            type="file"
            accept=".pdf,.txt,.md,.markdown"
            disabled={disabled || uploading}
            onChange={(e) => {
              handleFiles(e.target.files);
              e.target.value = '';
            }}
            className="sr-only"
            aria-label="Choose document file (.pdf, .txt, .md)"
          />

          <Tooltip label={disabled ? availabilityReason : 'Select file to upload'} side="top">
            <Button
              type="button"
              disabled={disabled || uploading}
              onClick={() => inputRef.current?.click()}
              className="mt-4"
              size="sm"
            >
              {uploading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{uploading ? `Uploading ${uploadProgress ?? 0}%` : 'Select document'}</span>
            </Button>
          </Tooltip>

          {uploading && uploadProgress !== null && (
            <div className="mt-4 w-full max-w-xs space-y-1">
              <div className="h-2 w-full overflow-hidden rounded-full bg-surface-subtle border border-border">
                <div
                  role="progressbar"
                  aria-valuenow={uploadProgress}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  className="h-full bg-primary aura-transition"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
              <p className="font-mono text-[11px] text-muted-foreground">{uploadProgress}% uploaded</p>
            </div>
          )}
        </div>

        {disabled && (
          <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{availabilityReason}</span>
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export function DocumentWorkspaceGrid({
  documents,
  selectedDocId,
  onSelectDoc,
  actionsDisabled = true,
  ragSelectedIds,
  onToggleRagDoc,
  onRetryDoc,
  onCancelDoc,
  onDeleteDoc,
  busyDocId = null,
}: {
  documents: UnifiedDocumentItem[];
  selectedDocId: string | null;
  onSelectDoc: (id: string) => void;
  actionsDisabled?: boolean;
  ragSelectedIds?: string[];
  onToggleRagDoc?: (id: string) => void;
  onRetryDoc?: (id: string) => void;
  onCancelDoc?: (id: string) => void;
  onDeleteDoc?: (id: string) => Promise<void> | void;
  busyDocId?: string | null;
}) {
  const selected = documents.find((d) => d.id === selectedDocId) ?? documents[0] ?? null;
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const deleteTriggerRef = useRef<HTMLButtonElement>(null);

  if (documents.length === 0) {
    return (
      <Card>
        <CardContent className="py-10 text-center">
          <FileText className="mx-auto h-6 w-6 text-muted-foreground" aria-hidden="true" />
          <p className="mt-2.5 text-sm font-medium text-foreground">No documents uploaded yet</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Upload a PDF, Markdown, or TXT file above. Once the background ingestion worker finishes
            chunking and embedding, chunks will become searchable here.
          </p>
        </CardContent>
      </Card>
    );
  }

  const isBusySelected = selected !== null && busyDocId === selected.id;

  return (
    <>
      <div className="grid gap-5 lg:grid-cols-[1.2fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>Document Index ({documents.length})</CardTitle>
            <CardDescription>
              Inspect ingestion status, or select Ready documents for RAG search and Q&amp;A.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2">
              {documents.map((doc) => {
                const isSelected = selected?.id === doc.id;
                const isRagChecked = Boolean(ragSelectedIds?.includes(doc.id));
                return (
                  <li key={doc.id} className="flex items-center gap-2">
                    {onToggleRagDoc && (
                      <input
                        type="checkbox"
                        checked={isRagChecked}
                        disabled={doc.status !== 'ready'}
                        onChange={() => onToggleRagDoc(doc.id)}
                        aria-label={`Include ${doc.filename} in document search and Q&A`}
                        title={
                          doc.status === 'ready'
                            ? 'Include in Ask/Search queries'
                            : 'Only Ready documents can be queried'
                        }
                        className="h-4 w-4 shrink-0 rounded border-border accent-primary disabled:opacity-40"
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => onSelectDoc(doc.id)}
                      aria-pressed={isSelected}
                      className={`flex min-w-0 flex-1 items-center justify-between gap-3 rounded-xl border p-3 text-left aura-transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                        isSelected
                          ? 'border-primary/40 bg-primary-soft/50'
                          : 'border-border bg-card hover:bg-surface-subtle'
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-foreground">{doc.filename}</p>
                        <p className="mt-0.5 text-[11px] text-muted-foreground">
                          {formatBytes(doc.sizeBytes)} ·{' '}
                          {doc.chunkCount !== null ? `${doc.chunkCount} chunks` : 'Pending chunks'} ·{' '}
                          {doc.uploadedAt}
                        </p>
                      </div>
                      <DocumentStatusBadge status={doc.status} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Document Details</CardTitle>
            <CardDescription>Ingestion diagnostics, versioning, and chunk preview.</CardDescription>
          </CardHeader>
          <CardContent>
            {selected ? (
              <div className="space-y-3 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 space-y-1">
                    <p className="text-sm font-semibold text-foreground break-words">
                      {selected.filename}
                    </p>
                    {selected.duplicateOfDocumentId && (
                      <Badge variant="outline" className="text-[10px]">
                        Matches hash of your earlier upload
                      </Badge>
                    )}
                  </div>
                  <DocumentStatusBadge status={selected.status} />
                </div>

                <dl className="grid grid-cols-2 gap-2 rounded-xl border border-border bg-surface-subtle/60 p-3">
                  <div>
                    <dt className="text-muted-foreground">MIME type</dt>
                    <dd className="font-mono font-medium text-foreground">{selected.mimeType}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Size</dt>
                    <dd className="font-mono font-medium text-foreground">
                      {formatBytes(selected.sizeBytes)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Chunks / Pages</dt>
                    <dd className="font-mono font-medium text-foreground">
                      {selected.chunkCount ?? 'N/A'}
                      {selected.pageCount ? ` (${selected.pageCount}p)` : ''}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Version / Stage</dt>
                    <dd className="font-mono font-medium text-foreground">
                      v{selected.activeVersion ?? 0}
                      {selected.latestJob?.stage ? ` · ${selected.latestJob.stage}` : ''}
                    </dd>
                  </div>
                  {selected.embeddingModel && (
                    <div className="col-span-2">
                      <dt className="text-muted-foreground">Embedding &amp; Chunking</dt>
                      <dd className="font-mono text-[11px] text-foreground break-all">
                        {selected.embeddingModel} ({(selected.embeddingRevision ?? '').slice(0, 10) || '—'}) ·{' '}
                        {selected.chunkingVersion ?? '—'}
                      </dd>
                    </div>
                  )}
                </dl>

                {selected.errorDetail && (
                  <p
                    role="alert"
                    className="rounded-xl border border-danger/30 bg-danger/10 p-3 text-foreground"
                  >
                    {selected.errorDetail}
                  </p>
                )}

                {selected.previewExcerpt && (
                  <div className="rounded-xl border border-border bg-surface-subtle/50 p-3">
                    <p className="mb-1 font-medium text-foreground">First chunk excerpt</p>
                    <p className="leading-relaxed text-muted-foreground whitespace-pre-wrap break-words">
                      {selected.previewExcerpt}
                    </p>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  {!actionsDisabled ? (
                    <a
                      href={`/api/documents/${encodeURIComponent(selected.id)}/file`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-xl border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-primary hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <span>Open original</span>
                      <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  ) : (
                    <span />
                  )}

                  <div className="flex flex-wrap items-center gap-2">
                    {!actionsDisabled &&
                      onCancelDoc &&
                      (selected.status === 'uploading' || selected.status === 'processing') && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={isBusySelected}
                          onClick={() => onCancelDoc(selected.id)}
                        >
                          <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Cancel ingestion</span>
                        </Button>
                      )}

                    {!actionsDisabled &&
                      onRetryDoc &&
                      (selected.status === 'failed' || selected.status === 'cancelled') && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={isBusySelected}
                          onClick={() => onRetryDoc(selected.id)}
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Retry ingestion</span>
                        </Button>
                      )}

                    <Tooltip
                      label={
                        actionsDisabled
                          ? 'Document deletion requires /api/documents (Module 7)'
                          : 'Delete document permanently'
                      }
                      side="top"
                    >
                      <Button
                        ref={deleteTriggerRef}
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={actionsDisabled || isBusySelected}
                        onClick={() => {
                          if (!actionsDisabled) setDeleteDialogOpen(true);
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Delete document</span>
                      </Button>
                    </Tooltip>
                  </div>
                </div>
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>

      <AccessibleDialog
        open={deleteDialogOpen && selected !== null}
        onClose={() => setDeleteDialogOpen(false)}
        returnFocusRef={deleteTriggerRef}
        title="Delete document permanently?"
        description={
          selected
            ? `Deleting "${selected.filename}" immediately removes all indexed chunks and vectors and deletes the stored file.`
            : undefined
        }
      >
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => setDeleteDialogOpen(false)}>
            Keep document
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            disabled={!selected || isBusySelected}
            onClick={() => {
              if (!selected || !onDeleteDoc) return;
              void Promise.resolve(onDeleteDoc(selected.id)).then(() => {
                setDeleteDialogOpen(false);
              });
            }}
          >
            Confirm delete
          </Button>
        </div>
      </AccessibleDialog>
    </>
  );
}
