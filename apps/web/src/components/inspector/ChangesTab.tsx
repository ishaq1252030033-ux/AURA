import { ArrowRight, CheckCircle, History, Layers, Play } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tooltip } from '@/components/ui/tooltip';
import type { StateChangeEventViewModel } from '@/types/aura';

export function ChangesTab({
  events,
  hasActiveTask = false,
  activeTaskGoal,
  taskControlDisabled = true,
  endingTask = false,
  eventsTotal = 0,
  onStartTask,
  onEndTask,
  onLoadMoreEvents,
}: {
  events: StateChangeEventViewModel[];
  hasActiveTask?: boolean;
  activeTaskGoal?: string | null;
  taskControlDisabled?: boolean;
  endingTask?: boolean;
  eventsTotal?: number;
  onStartTask?: () => void;
  onEndTask?: () => void;
  onLoadMoreEvents?: () => void;
}) {
  return (
    <div className="space-y-3.5">
      {/* Task lifecycle control */}
      <div className="flex items-center justify-between gap-2 rounded-2xl border border-border bg-card p-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-foreground">
            {hasActiveTask ? 'Active task' : 'Task scope'}
          </p>
          <p className="text-[11px] text-muted-foreground break-words">
            {hasActiveTask
              ? activeTaskGoal ?? 'Task-scoped preferences expire when the task ends.'
              : 'Start a task to group temporary overrides cleanly.'}
          </p>
        </div>
        {hasActiveTask ? (
          <Tooltip
            label={
              taskControlDisabled
                ? 'Task controls are disabled in preview'
                : 'End current task and restore persistent preferences'
            }
            side="top"
          >
            <Button
              variant="outline"
              size="sm"
              disabled={taskControlDisabled || endingTask}
              onClick={onEndTask}
              className="shrink-0 text-xs"
            >
              <CheckCircle className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{endingTask ? 'Ending...' : 'End task'}</span>
            </Button>
          </Tooltip>
        ) : (
          <Tooltip
            label={
              taskControlDisabled
                ? 'Task controls are disabled in preview'
                : 'Start a temporary task scope'
            }
            side="top"
          >
            <Button
              variant="outline"
              size="sm"
              disabled={taskControlDisabled}
              onClick={onStartTask}
              className="shrink-0 text-xs"
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Start task</span>
            </Button>
          </Tooltip>
        )}
      </div>

      {events.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-border bg-surface-subtle/60 p-5 text-center">
          <History className="mx-auto h-5 w-5 text-muted-foreground" aria-hidden="true" />
          <p className="mt-2 text-sm font-medium text-foreground">No preference changes yet</p>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            Supersessions, turn/task overrides, and preserved persistent values appear here as an
            immutable audit timeline.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <ol className="space-y-2.5">
            {events.map((ev) => (
              <li
                key={ev.id}
                className="rounded-2xl border border-border bg-card p-3.5 shadow-[var(--shadow-subtle)] space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-foreground">{ev.preferenceName}</span>
                  <div className="flex items-center gap-1.5">
                    {ev.outcome && (
                      <Badge
                        variant={
                          ev.outcome === 'rejected'
                            ? 'destructive'
                            : ev.outcome === 'ignored' || ev.outcome === 'expired'
                              ? 'warning'
                              : 'outline'
                        }
                        className="text-[10px]"
                      >
                        {ev.outcome}
                      </Badge>
                    )}
                    <Badge
                      variant={ev.isTemporaryOverride ? 'warning' : 'outline'}
                      className="text-[10px]"
                    >
                      {ev.scope === 'global' ? 'persistent' : ev.scope}
                    </Badge>
                    <time className="text-[11px] text-muted-foreground">{ev.timestamp}</time>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 rounded-xl bg-surface-subtle px-2.5 py-1.5 text-xs">
                  <span className="text-muted-foreground line-through">
                    {ev.previousValue ?? 'Unset'}
                  </span>
                  <ArrowRight className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="font-semibold text-foreground">{ev.newValue}</span>
                </div>

                {ev.isTemporaryOverride && ev.preservedPersistentValue && (
                  <p className="flex items-start gap-1.5 rounded-lg border border-primary/20 bg-primary-soft/60 px-2.5 py-1.5 text-[11px] text-primary-soft-foreground">
                    <Layers className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>
                      Temporary override only — persistent value{' '}
                      <strong>{ev.preservedPersistentValue}</strong> remains preserved underneath.
                    </span>
                  </p>
                )}

                <p className="text-[11px] leading-relaxed text-muted-foreground">
                  <span className="font-medium text-foreground">{ev.source}:</span> {ev.reason}
                </p>
              </li>
            ))}
          </ol>

          {eventsTotal > events.length && onLoadMoreEvents && (
            <Button
              variant="outline"
              size="sm"
              className="w-full text-xs"
              onClick={onLoadMoreEvents}
            >
              Load older events ({eventsTotal - events.length} remaining)
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
