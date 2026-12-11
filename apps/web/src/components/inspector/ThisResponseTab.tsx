import { CheckSquare, Compass, FileText, History, ShieldCheck, Wrench } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { ResponseDecisionRecordViewModel } from '@/types/aura';

export function ThisResponseTab({
  record,
  turnOptions = [],
  onSelectTurn,
  isLatestTurn = true,
  onReturnToLatest,
}: {
  record: ResponseDecisionRecordViewModel | null;
  turnOptions?: Array<{ messageId: string; label: string }>;
  onSelectTurn?: (messageId: string) => void;
  isLatestTurn?: boolean;
  onReturnToLatest?: () => void;
}) {
  if (!record) {
    return (
      <div className="rounded-2xl border border-dashed border-border bg-surface-subtle/60 p-5 text-center">
        <p className="text-sm font-medium text-foreground">No application decision record yet</p>
        <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
          Each AURA turn records applied preferences, active goal, selected action, and retrieved
          sources here once chat is active.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3.5">
      {!isLatestTurn && (
        <div
          data-testid="historical-turn-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-primary/30 bg-primary-soft/70 px-3 py-2 text-xs text-primary-soft-foreground"
        >
          <span className="flex items-center gap-1.5 font-medium">
            <History className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>Inspecting historical turn ({record.turnId})</span>
          </span>
          {onReturnToLatest && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onReturnToLatest}
              className="h-7 rounded-lg px-2.5 text-[11px]"
            >
              Return to latest
            </Button>
          )}
        </div>
      )}

      {record.snapshotCleared && (
        <div
          data-testid="erased-snapshot-notice"
          className="rounded-xl border border-warning-border bg-warning-soft p-3 text-xs leading-relaxed text-warning"
        >
          <p className="font-semibold">Historical preference values erased</p>
          <p className="mt-1 opacity-90">
            Saved preference values and decision snapshots for this historical turn were removed
            when preferences were cleared. They are not reconstructed from retained transcript text.
          </p>
        </div>
      )}

      <div className="rounded-xl border border-border bg-surface-subtle/70 p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <ShieldCheck className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span>Application Decision Record</span>
          </span>
          <Badge variant="outline" className="font-mono text-[10px]">
            {record.turnId}
          </Badge>
        </div>
        <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
          Deterministic system record of state resolution, retrieval, and tool selection—not
          internal model chain-of-thought.
        </p>

        {turnOptions.length > 1 && onSelectTurn && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {turnOptions.map((opt) => (
              <button
                key={opt.messageId}
                type="button"
                onClick={() => onSelectTurn(opt.messageId)}
                aria-pressed={opt.messageId === record.messageId}
                className={`rounded-lg border px-2 py-1 text-[11px] font-medium aura-transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  opt.messageId === record.messageId
                    ? 'border-primary/40 bg-primary-soft text-primary-soft-foreground'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Applied Preferences */}
      <div className="rounded-2xl border border-border bg-card p-3.5 space-y-2">
        <p className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
          <CheckSquare className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>Applied preferences</span>
        </p>
        {record.appliedPreferences.length === 0 ? (
          <p className="text-xs text-muted-foreground">No preference overrides applied.</p>
        ) : (
          <div data-testid="this-response-applied-preferences" className="flex flex-wrap gap-1.5">
            {record.appliedPreferences.map((pref) => (
              <Badge key={`${pref.fieldKey}-${pref.scope}`} variant="secondary" className="text-[11px]">
                <span>{pref.label}:</span>
                <strong className="font-semibold">{pref.value}</strong>
                <span className="opacity-75">({pref.scope === 'global' ? 'persistent' : pref.scope})</span>
              </Badge>
            ))}
          </div>
        )}
      </div>

      {/* Current Goal & Selected Action */}
      <div className="grid gap-2.5">
        <div className="rounded-2xl border border-border bg-card p-3.5 space-y-1">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <Compass className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span>Current goal</span>
          </p>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {record.currentGoal ?? 'No active task goal specified for this turn.'}
          </p>
        </div>

        <div className="rounded-2xl border border-border bg-card p-3.5 space-y-1">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <Wrench className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span>Selected action</span>
          </p>
          <p className="font-mono text-xs text-foreground">{record.selectedAction}</p>
        </div>
      </div>

      {/* Retrieved Sources */}
      <div className="rounded-2xl border border-border bg-card p-3.5 space-y-2">
        <p className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
          <FileText className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>Retrieved sources ({record.retrievedSources.length})</span>
        </p>
        {record.retrievedSources.length === 0 ? (
          <p className="text-xs text-muted-foreground">No external or memory chunks retrieved.</p>
        ) : (
          <ul className="space-y-1.5">
            {record.retrievedSources.map((src) => (
              <li
                key={src.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-border bg-surface-subtle/60 px-2.5 py-1.5 text-[11px]"
              >
                <span className="truncate font-medium text-foreground">{src.title}</span>
                <span className="shrink-0 font-mono text-muted-foreground">
                  {src.score.toFixed(2)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Summary & Telemetry */}
      <div className="rounded-2xl border border-border bg-card p-3.5 space-y-2">
        <p className="text-xs font-semibold text-foreground">Decision summary</p>
        <p className="text-xs leading-relaxed text-muted-foreground">{record.decisionSummary}</p>
        <div className="flex flex-wrap gap-2 border-t border-border/70 pt-2 font-mono text-[11px] text-muted-foreground">
          <span>{record.modelName}</span>
          <span>·</span>
          <span>{record.totalTokens} tokens</span>
          <span>·</span>
          <span>{record.latencyMs} ms</span>
          {record.doneReason && (
            <>
              <span>·</span>
              <span>
                end: {record.doneReason}
                {record.isTruncated ? ' (truncated)' : ''}
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
