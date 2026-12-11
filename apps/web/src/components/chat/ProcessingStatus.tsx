import { AlertCircle, CheckCircle2, Circle, Loader2 } from 'lucide-react';

import { cn } from '@/lib/utils';
import type { PipelineStageState } from '@/types/aura';

export function ProcessingStatus({
  stages,
  title = 'Turn processing stages',
}: {
  stages: PipelineStageState[];
  title?: string;
}) {
  if (stages.length === 0) return null;

  return (
    <div
      role="status"
      aria-label={title}
      className="rounded-2xl border border-border bg-card p-3.5 shadow-[var(--shadow-subtle)]"
    >
      <p className="mb-2 text-xs font-medium text-muted-foreground">{title}</p>
      <div className="flex flex-wrap items-center gap-1.5">
        {stages.map((stage, idx) => (
          <div key={stage.key} className="flex items-center gap-1.5">
            <span
              className={cn(
                'inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] font-medium aura-transition',
                stage.status === 'completed' &&
                  'border-success-border bg-success-soft text-success',
                stage.status === 'active' &&
                  'border-primary/30 bg-primary-soft text-primary-soft-foreground',
                stage.status === 'error' &&
                  'border-destructive-border bg-destructive-soft text-destructive',
                stage.status === 'pending' && 'border-border bg-surface-subtle text-muted-foreground',
              )}
            >
              {stage.status === 'completed' && (
                <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              {stage.status === 'active' && (
                <Loader2 className="h-3 w-3 shrink-0 animate-spin" aria-hidden="true" />
              )}
              {stage.status === 'error' && (
                <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              {stage.status === 'pending' && (
                <Circle className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              <span className="font-mono">{stage.label}</span>
              {stage.durationMs !== undefined && (
                <span className="font-mono opacity-75">{stage.durationMs}ms</span>
              )}
            </span>
            {idx < stages.length - 1 && (
              <span className="text-xs text-muted-foreground" aria-hidden="true">
                →
              </span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
