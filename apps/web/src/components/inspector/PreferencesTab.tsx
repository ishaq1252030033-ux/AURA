import { Edit3, Info, Plus, Trash2 } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tooltip } from '@/components/ui/tooltip';
import type { StateFieldKey, StateItemViewModel } from '@/types/aura';

const ALL_STATE_FIELDS: Array<{ key: StateFieldKey; label: string }> = [
  { key: 'answer_length', label: 'Answer length' },
  { key: 'language', label: 'Language' },
  { key: 'example_style', label: 'Example style' },
  { key: 'knowledge_level', label: 'Knowledge level' },
  { key: 'current_goal', label: 'Current goal' },
  { key: 'urgency', label: 'Urgency' },
];

function formatScope(scope: StateItemViewModel['scope']): string {
  return scope === 'global' ? 'persistent' : scope;
}

function formatSource(source: StateItemViewModel['source']): string {
  switch (source) {
    case 'explicit_user':
    case 'explicit':
      return 'Explicit';
    case 'manual':
      return 'Manual';
    case 'inferred':
      return 'Inferred';
    case 'system_default':
    case 'system':
      return 'Default';
    case 'imported':
      return 'Imported';
  }
}

export interface PreferencesTabProps {
  items: StateItemViewModel[];
  controlsDisabled?: boolean;
  stateCaptureEnabled?: boolean;
  loading?: boolean;
  errorMessage?: string | null;
  onAddPreference?: () => void;
  onEditItem?: (item: StateItemViewModel) => void;
  onForgetItem?: (item: StateItemViewModel) => void;
}

export function PreferencesTab({
  items,
  controlsDisabled = true,
  stateCaptureEnabled = true,
  loading = false,
  errorMessage = null,
  onAddPreference,
  onEditItem,
  onForgetItem,
}: PreferencesTabProps) {
  if (loading && items.length === 0) {
    return (
      <div className="rounded-2xl border border-border bg-surface-subtle/60 p-5 text-center text-xs text-muted-foreground">
        Loading saved preferences...
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="space-y-4">
        {errorMessage && (
          <p
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
          >
            {errorMessage}
          </p>
        )}

        {!stateCaptureEnabled && !controlsDisabled && (
          <p className="flex items-start gap-1.5 rounded-xl border border-warning-border bg-warning-soft p-2.5 text-[11px] text-warning">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              Automatic preference capture is paused in Settings. You can still add or edit
              preferences manually below.
            </span>
          </p>
        )}

        <div className="rounded-2xl border border-dashed border-border bg-surface-subtle/60 p-5 text-center space-y-2.5">
          <p className="text-sm font-medium text-foreground">
            {controlsDisabled
              ? 'Preferences appear here when you share them.'
              : 'No saved preferences yet.'}
          </p>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {controlsDisabled
              ? 'State inspection, editing, and forgetting become active once preference extraction and the state API are connected.'
              : 'Share preferences in chat or add explicit defaults or task overrides below.'}
          </p>
          {!controlsDisabled && onAddPreference && (
            <Button size="sm" onClick={onAddPreference} className="mt-1">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Add preference</span>
            </Button>
          )}
        </div>

        <div className="space-y-2">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            Tracked State Schema (6 fields)
          </p>
          <ul className="grid gap-1.5">
            {ALL_STATE_FIELDS.map((field) => (
              <li
                key={field.key}
                className="flex items-center justify-between rounded-xl border border-border bg-card px-3 py-2 text-xs"
              >
                <span className="font-medium text-foreground">{field.label}</span>
                <span className="font-mono text-[11px] text-muted-foreground">Unset</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {errorMessage && (
        <p
          role="alert"
          className="rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
        >
          {errorMessage}
        </p>
      )}

      {!controlsDisabled && onAddPreference && (
        <div className="flex items-center justify-between gap-2">
          <p className="text-[11px] text-muted-foreground">
            {items.length} active or shadowed {items.length === 1 ? 'entry' : 'entries'}
          </p>
          <Button size="sm" variant="outline" onClick={onAddPreference} className="h-7 px-2.5 text-xs">
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Add preference</span>
          </Button>
        </div>
      )}

      {!stateCaptureEnabled && !controlsDisabled && (
        <p className="flex items-start gap-1.5 rounded-xl border border-warning-border bg-warning-soft p-2.5 text-[11px] text-warning">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            Automatic capture is paused in Settings. Manual Inspector edits remain active.
          </span>
        </p>
      )}

      {controlsDisabled && (
        <p className="flex items-start gap-1.5 rounded-xl border border-border bg-surface-subtle/70 p-2.5 text-[11px] text-muted-foreground">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
          <span>
            Edit and Forget controls stay disabled in preview mode.
          </span>
        </p>
      )}

      {items.map((item) => {
        const isOverridden = item.status === 'overridden';
        return (
          <div
            key={item.id}
            data-testid={`preference-card-${item.fieldKey}-${formatScope(item.scope)}`}
            className="rounded-2xl border border-border bg-card p-3.5 shadow-[var(--shadow-subtle)] space-y-2.5"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-xs font-medium text-muted-foreground">{item.label}</p>
                <p
                  data-testid={`preference-value-${item.fieldKey}-${formatScope(item.scope)}`}
                  className="mt-0.5 text-sm font-semibold text-foreground break-words"
                >
                  {item.value}
                </p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <span className="font-mono text-[10px] text-muted-foreground">
                  rev {item.revision}
                </span>
                <Badge variant={isOverridden ? 'warning' : 'success'}>
                  {isOverridden ? 'Overridden' : 'Active'}
                </Badge>
              </div>
            </div>

            {isOverridden && item.overriddenByValue && (
              <p className="rounded-lg border border-warning-border bg-warning-soft px-2.5 py-1.5 text-[11px] text-warning">
                Temporarily shadowed by <strong>{item.overriddenByValue}</strong> (
                {item.overriddenByScope ?? 'turn'} scope); persistent value preserved.
              </p>
            )}

            <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11px]">
              <div className="flex justify-between gap-1">
                <dt className="text-muted-foreground">Scope</dt>
                <dd className="font-mono font-medium text-foreground">{formatScope(item.scope)}</dd>
              </div>
              <div className="flex justify-between gap-1">
                <dt className="text-muted-foreground">Source</dt>
                <dd className="font-medium text-foreground">{formatSource(item.source)}</dd>
              </div>
              <div className="flex justify-between gap-1">
                <dt className="text-muted-foreground">Confidence</dt>
                <dd className="font-mono font-medium text-foreground">
                  {item.confidence !== null ? `${Math.round(item.confidence * 100)}%` : 'Manual'}
                </dd>
              </div>
              <div className="flex justify-between gap-1">
                <dt className="text-muted-foreground">Updated</dt>
                <dd className="text-foreground truncate">{item.updatedAt}</dd>
              </div>
            </dl>

            <div className="flex items-center justify-end gap-1.5 border-t border-border/70 pt-2">
              <Tooltip
                label={controlsDisabled ? 'Disabled in preview mode' : `Edit ${item.label}`}
                side="top"
              >
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={controlsDisabled}
                  onClick={() => onEditItem?.(item)}
                  aria-label={`Edit ${item.label}`}
                  className="h-7 px-2.5 text-xs"
                >
                  <Edit3 className="h-3 w-3" aria-hidden="true" />
                  <span>Edit</span>
                </Button>
              </Tooltip>
              <Tooltip
                label={controlsDisabled ? 'Disabled in preview mode' : `Forget ${item.label}`}
                side="top"
              >
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={controlsDisabled}
                  onClick={() => onForgetItem?.(item)}
                  aria-label={`Forget ${item.label}`}
                  className="h-7 px-2.5 text-xs text-destructive hover:text-destructive"
                >
                  <Trash2 className="h-3 w-3" aria-hidden="true" />
                  <span>Forget</span>
                </Button>
              </Tooltip>
            </div>
          </div>
        );
      })}
    </div>
  );
}
