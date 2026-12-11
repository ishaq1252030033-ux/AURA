import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, ExternalLink, FileText, Loader2 } from 'lucide-react';

import { fetchDocumentChunkSource } from '@/api/documents';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { AccessibleDialog } from '@/components/ui/dialog';

export interface SourceViewerTarget {
  documentId: string;
  chunkId: string;
  fallbackTitle?: string;
}

export function SourceViewerDialog({
  target,
  onClose,
}: {
  target: SourceViewerTarget | null;
  onClose: () => void;
}) {
  const open = target !== null;

  const query = useQuery({
    queryKey: ['document-chunk-source', target?.documentId, target?.chunkId],
    queryFn: () => fetchDocumentChunkSource(target!.documentId, target!.chunkId),
    enabled: Boolean(target?.documentId && target?.chunkId),
    retry: false,
  });

  const data = query.data;

  return (
    <AccessibleDialog
      open={open}
      onClose={onClose}
      title={data ? data.document_title : (target?.fallbackTitle ?? 'Source viewer')}
      description={
        data
          ? `Authorized chunk inspection (${data.source_id})`
          : 'Inspect verified document provenance and excerpt safely.'
      }
      className="max-w-2xl"
    >
      {query.isLoading && (
        <div className="flex items-center gap-2 py-8 justify-center text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
          <span>Loading verified source chunk…</span>
        </div>
      )}

      {query.error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-danger mt-0.5" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-semibold">Source unavailable</p>
            <p className="text-muted-foreground">
              {query.error instanceof Error
                ? query.error.message
                : 'This source chunk was deleted or is no longer accessible to your account.'}
            </p>
          </div>
        </div>
      )}

      {data && (
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="primarySoft" className="font-mono">
              {data.source_id}
            </Badge>
            {data.page_number !== null && (
              <Badge variant="outline">
                Physical page {data.page_number}
                {data.printed_page_label && data.printed_page_label !== String(data.page_number)
                  ? ` (printed: ${data.printed_page_label})`
                  : ''}
              </Badge>
            )}
            {data.section_title && <Badge variant="secondary">{data.section_title}</Badge>}
            {data.line_start !== null && data.line_end !== null && (
              <Badge variant="outline" className="font-mono">
                lines {data.line_start}–{data.line_end}
              </Badge>
            )}
            {data.token_count !== null && (
              <Badge variant="outline" className="font-mono">
                {data.token_count} tokens
              </Badge>
            )}
          </div>

          <p className="rounded-lg border border-border bg-surface-subtle/60 px-3 py-2 text-[11px] text-muted-foreground">
            {data.page_numbering_note}
          </p>

          <div className="space-y-1">
            <p className="font-medium text-foreground">Exact retrieved excerpt</p>
            <div className="max-h-72 overflow-y-auto rounded-xl border border-border bg-background p-3 font-sans text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words">
              {data.chunk_text}
            </div>
          </div>

          <dl className="grid grid-cols-2 gap-2 rounded-xl border border-border bg-surface-subtle/50 p-2.5 text-[11px]">
            <div>
              <dt className="text-muted-foreground">Embedding model &amp; revision</dt>
              <dd className="font-mono text-foreground truncate" title={data.embedding_revision ?? ''}>
                {data.embedding_model ?? '—'} ({(data.embedding_revision ?? '').slice(0, 10) || '—'})
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Chunking version / MIME</dt>
              <dd className="font-mono text-foreground">
                {data.chunking_version ?? '—'} · {data.mime_type}
              </dd>
            </div>
          </dl>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <a
              href={data.original_file_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-1.5 text-xs font-medium text-primary hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                Open original document
                {data.page_number !== null ? ` at page ${data.page_number}` : ''}
              </span>
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      )}
    </AccessibleDialog>
  );
}
