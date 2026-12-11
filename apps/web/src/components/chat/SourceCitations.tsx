import { ChevronDown, ChevronRight, ExternalLink, FileText, History } from 'lucide-react';
import { useState } from 'react';

import { Badge } from '@/components/ui/badge';
import type { SourceCitationViewModel } from '@/types/aura';

export function SourceCitations({
  citations,
  defaultExpanded = false,
  onInspectSource,
}: {
  citations: SourceCitationViewModel[];
  defaultExpanded?: boolean;
  onInspectSource?: (cite: SourceCitationViewModel) => void;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  if (citations.length === 0) return null;

  return (
    <div className="mt-3 rounded-xl border border-border bg-surface-subtle/70 p-2.5">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-2 rounded-lg px-1.5 py-1 text-left text-xs font-medium text-foreground hover:bg-accent/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-pointer"
      >
        <span className="flex items-center gap-1.5">
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          )}
          <span>
            {citations.every((c) => c.sourceType === 'document')
              ? `Cited sources (${citations.length})`
              : `Cited sources & memories (${citations.length})`}
          </span>
        </span>
        <span className="text-[11px] font-normal text-muted-foreground">
          {expanded ? 'Hide excerpts' : 'Show excerpts'}
        </span>
      </button>

      {expanded && (
        <div className="mt-2 space-y-2">
          <p className="px-1 text-[11px] text-muted-foreground">
            Source references match the retrieved passages. Check the passages for support.
          </p>
          <ul className="space-y-2">
            {citations.map((cite) => {
              const Icon = cite.sourceType === 'document' ? FileText : History;
              return (
                <li
                  key={cite.id}
                  className="rounded-lg border border-border bg-card p-2.5 text-xs space-y-1"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 font-medium text-foreground">
                      <Icon className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      <span>{cite.title}</span>
                      {cite.chunkLabel && (
                        <span className="font-mono text-[11px] text-muted-foreground">
                          · {cite.chunkLabel}
                        </span>
                      )}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline" className="font-mono text-[10px]">
                        cos {cite.score.toFixed(2)}
                      </Badge>
                      {onInspectSource && cite.documentId && cite.chunkId && (
                        <button
                          type="button"
                          onClick={() => onInspectSource(cite)}
                          className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-subtle px-1.5 py-0.5 text-[11px] font-medium text-primary hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-pointer"
                        >
                          <span>View source</span>
                          <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                  <p className="text-muted-foreground leading-relaxed whitespace-pre-wrap break-words">
                    {cite.snippet}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
