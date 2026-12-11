import { AlertCircle, RefreshCw } from 'lucide-react';
import { useEffect, useState, type FormEvent } from 'react';

import { STATE_FIELD_DEFINITIONS } from '@/api/state';
import { Button } from '@/components/ui/button';
import { AccessibleDialog } from '@/components/ui/dialog';
import type { ActiveTaskViewModel, StateFieldKey, StateItemViewModel } from '@/types/aura';

export interface PreferenceDialogSubmitPayload {
  mode: 'create' | 'edit';
  itemId?: string;
  expectedRevision?: number;
  fieldKey: StateFieldKey;
  value: string;
  scope: 'persistent' | 'task';
  taskId?: string | null;
  changeReason: string;
}

export interface AddOrEditPreferenceDialogProps {
  open: boolean;
  mode: 'create' | 'edit';
  initialItem: StateItemViewModel | null;
  activeTask: ActiveTaskViewModel | null;
  submitting: boolean;
  errorMessage: string | null;
  isRevisionConflict: boolean;
  latestConflictItem?: StateItemViewModel | null;
  onReloadLatest: () => void;
  onClose: () => void;
  onSubmit: (payload: PreferenceDialogSubmitPayload) => void;
}

export function AddOrEditPreferenceDialog({
  open,
  mode,
  initialItem,
  activeTask,
  submitting,
  errorMessage,
  isRevisionConflict,
  latestConflictItem,
  onReloadLatest,
  onClose,
  onSubmit,
}: AddOrEditPreferenceDialogProps) {
  const [fieldKey, setFieldKey] = useState<StateFieldKey>('answer_length');
  const [value, setValue] = useState('concise');
  const [scope, setScope] = useState<'persistent' | 'task'>('persistent');
  const [expectedRevision, setExpectedRevision] = useState<number>(1);
  const [changeReason, setChangeReason] = useState('');

  useEffect(() => {
    if (!open) return;
    if (mode === 'edit' && initialItem) {
      setFieldKey(initialItem.fieldKey);
      setValue(initialItem.value);
      setScope(initialItem.scope === 'task' ? 'task' : 'persistent');
      setExpectedRevision(initialItem.revision);
      setChangeReason('Updated manually in AURA Inspector');
    } else {
      setFieldKey('answer_length');
      setValue('concise');
      setScope('persistent');
      setExpectedRevision(1);
      setChangeReason('Added manually in AURA Inspector');
    }
  }, [open, mode, initialItem]);

  // Update form cleanly after reloading latest revision during a conflict
  useEffect(() => {
    if (!latestConflictItem) return;
    setValue(latestConflictItem.value);
    setScope(latestConflictItem.scope === 'task' ? 'task' : 'persistent');
    setExpectedRevision(latestConflictItem.revision);
  }, [latestConflictItem]);

  const fieldDef =
    STATE_FIELD_DEFINITIONS.find((f) => f.key === fieldKey) ?? STATE_FIELD_DEFINITIONS[0];

  function handleFieldKeyChange(nextKey: StateFieldKey) {
    setFieldKey(nextKey);
    const nextDef = STATE_FIELD_DEFINITIONS.find((f) => f.key === nextKey);
    if (nextDef?.options && nextDef.options.length > 0) {
      setValue(nextDef.options[0].value);
    } else {
      setValue('');
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    onSubmit({
      mode,
      itemId: initialItem?.id,
      expectedRevision: mode === 'edit' ? expectedRevision : undefined,
      fieldKey,
      value: value.trim(),
      scope,
      taskId: scope === 'task' ? (activeTask?.id ?? initialItem?.taskId ?? null) : null,
      changeReason:
        changeReason.trim() ||
        (mode === 'edit'
          ? 'Updated manually in AURA Inspector'
          : 'Added manually in AURA Inspector'),
    });
  }

  const canChooseTaskScope = Boolean(activeTask);
  const presetMatch = fieldDef.options?.some((opt) => opt.value === value) ?? false;

  return (
    <AccessibleDialog
      open={open}
      onClose={onClose}
      title={mode === 'edit' ? `Edit ${fieldDef.label}` : 'Add preference'}
      description={
        mode === 'edit'
          ? `Revision ${expectedRevision} — changes immediately update AURA's resolved state.`
          : 'Save a persistent preference or temporary active-task override.'
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {errorMessage && (
          <div
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive space-y-2"
          >
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{errorMessage}</span>
            </div>
            {isRevisionConflict && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onReloadLatest}
                className="h-7 bg-card text-foreground text-xs"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                <span>Reload latest revision</span>
              </Button>
            )}
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="state-field-select" className="text-xs font-medium text-foreground">
            Preference field
          </label>
          <select
            id="state-field-select"
            data-autofocus
            disabled={mode === 'edit' || submitting}
            value={fieldKey}
            onChange={(e) => handleFieldKeyChange(e.target.value as StateFieldKey)}
            className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          >
            {STATE_FIELD_DEFINITIONS.map((def) => (
              <option key={def.key} value={def.key}>
                {def.label}
              </option>
            ))}
          </select>
          <p className="text-[11px] text-muted-foreground">{fieldDef.helperText}</p>
        </div>

        <div className="space-y-1.5">
          <label htmlFor="state-value-input" className="text-xs font-medium text-foreground">
            Value
          </label>
          {fieldDef.options && fieldKey !== 'language' ? (
            <select
              id="state-value-input"
              disabled={submitting}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {fieldDef.options.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          ) : (
            <div className="space-y-2">
              {fieldDef.options && (
                <select
                  aria-label="Language preset"
                  disabled={submitting}
                  value={presetMatch ? value : '__custom__'}
                  onChange={(e) => {
                    if (e.target.value !== '__custom__') {
                      setValue(e.target.value);
                    }
                  }}
                  className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {fieldDef.options.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                  {!presetMatch && <option value="__custom__">Custom language tag</option>}
                </select>
              )}
              <input
                id="state-value-input"
                type="text"
                required
                minLength={2}
                maxLength={280}
                disabled={submitting}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder={fieldDef.placeholder ?? 'Enter preference value'}
                className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
          )}
        </div>

        <div className="space-y-1.5">
          <label htmlFor="state-scope-select" className="text-xs font-medium text-foreground">
            Scope
          </label>
          <select
            id="state-scope-select"
            disabled={submitting}
            value={scope}
            onChange={(e) => setScope(e.target.value as 'persistent' | 'task')}
            className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <option value="persistent">Persistent (across future chats)</option>
            <option value="task" disabled={!canChooseTaskScope}>
              {activeTask
                ? `Active task only (${activeTask.goal})`
                : 'Active task only (start a task first)'}
            </option>
          </select>
        </div>

        <div className="space-y-1.5">
          <label htmlFor="state-reason-input" className="text-xs font-medium text-foreground">
            Change note
          </label>
          <input
            id="state-reason-input"
            type="text"
            minLength={2}
            maxLength={280}
            disabled={submitting}
            value={changeReason}
            onChange={(e) => setChangeReason(e.target.value)}
            placeholder="Reason recorded in preference change history"
            className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
        </div>

        <div className="flex items-center justify-end gap-2 pt-2">
          <Button type="button" variant="ghost" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting || !value.trim()}>
            {submitting ? 'Saving...' : mode === 'edit' ? 'Save changes' : 'Save preference'}
          </Button>
        </div>
      </form>
    </AccessibleDialog>
  );
}

export interface ForgetPreferenceDialogProps {
  item: StateItemViewModel | null;
  submitting: boolean;
  errorMessage: string | null;
  onClose: () => void;
  onConfirm: (item: StateItemViewModel) => void;
}

export function ForgetPreferenceDialog({
  item,
  submitting,
  errorMessage,
  onClose,
  onConfirm,
}: ForgetPreferenceDialogProps) {
  return (
    <AccessibleDialog
      open={Boolean(item)}
      onClose={onClose}
      title={item ? `Forget ${item.label}?` : 'Forget preference'}
      description="Removes active and overridden entries for this key and places a barrier so delayed pre-forget writes cannot restore it. Chat transcripts and S4 profile are preserved."
    >
      {item && (
        <div className="space-y-4">
          {errorMessage && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{errorMessage}</span>
            </div>
          )}

          <div className="rounded-xl border border-border bg-surface-subtle/60 p-3 text-xs space-y-1">
            <p className="font-semibold text-foreground">{item.label}</p>
            <p className="text-muted-foreground">
              Current value: <strong className="text-foreground">{item.value}</strong>
            </p>
          </div>

          <div className="flex items-center justify-end gap-2">
            <Button type="button" variant="ghost" onClick={onClose} disabled={submitting}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              data-autofocus
              disabled={submitting}
              onClick={() => onConfirm(item)}
            >
              {submitting ? 'Forgetting...' : 'Forget preference'}
            </Button>
          </div>
        </div>
      )}
    </AccessibleDialog>
  );
}

export interface StartTaskDialogProps {
  open: boolean;
  submitting: boolean;
  errorMessage: string | null;
  onClose: () => void;
  onSubmit: (goal: string) => void;
}

export function StartTaskDialog({
  open,
  submitting,
  errorMessage,
  onClose,
  onSubmit,
}: StartTaskDialogProps) {
  const [goal, setGoal] = useState('');

  useEffect(() => {
    if (open) setGoal('');
  }, [open]);

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleaned = goal.trim();
    if (cleaned.length < 2) return;
    onSubmit(cleaned);
  }

  return (
    <AccessibleDialog
      open={open}
      onClose={onClose}
      title="Start temporary task scope"
      description="Task-scoped preference overrides apply while this task is active and expire automatically when you click End task."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {errorMessage && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorMessage}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="task-goal-input" className="text-xs font-medium text-foreground">
            Task goal
          </label>
          <input
            id="task-goal-input"
            data-autofocus
            type="text"
            required
            minLength={2}
            maxLength={500}
            disabled={submitting}
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="e.g., Debug PostgreSQL index migration"
            className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
        </div>

        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting || goal.trim().length < 2}>
            {submitting ? 'Starting...' : 'Start task'}
          </Button>
        </div>
      </form>
    </AccessibleDialog>
  );
}
