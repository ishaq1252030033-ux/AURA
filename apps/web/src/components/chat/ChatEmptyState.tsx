import { ArrowUpRight, Sparkles } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import type { SystemMetadata } from '@/lib/systems';

export interface ChatEmptyStateProps {
  system: SystemMetadata;
  onSelectPrompt: (prompt: string) => void;
}

export function ChatEmptyState({ system, onSelectPrompt }: ChatEmptyStateProps) {
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col items-start justify-center py-8 sm:py-12">
      <div className="w-full rounded-2xl border border-border bg-card p-6 shadow-[var(--shadow-subtle)] sm:p-8">
        <div className="flex items-center gap-2">
          <Badge variant={system.id === 'aura' ? 'primarySoft' : 'secondary'}>
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            <span>{system.badgeLabel}</span>
          </Badge>
        </div>

        <h2 className="mt-4 text-xl font-semibold tracking-tight text-foreground">
          {system.emptyHeading}
        </h2>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          {system.memoryExplanation}
        </p>

        <div className="mt-6">
          <p className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Suggested prompts (click to fill composer)
          </p>
          <div className="grid gap-2 sm:grid-cols-3">
            {system.suggestedPrompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => onSelectPrompt(prompt)}
                className="group flex flex-col justify-between gap-2 rounded-xl border border-border bg-surface-subtle/60 p-3 text-left text-xs font-medium text-foreground aura-transition hover:border-primary/40 hover:bg-primary-soft/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-pointer"
              >
                <span className="leading-relaxed">{prompt}</span>
                <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground group-hover:text-primary">
                  <span>Use prompt</span>
                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
