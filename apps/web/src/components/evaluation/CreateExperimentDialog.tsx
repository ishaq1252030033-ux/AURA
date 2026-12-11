import { useQuery } from '@tanstack/react-query';
import { AlertCircle, CheckSquare, Loader2, Play, Plus, ShieldAlert, Square } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { ApiRequestError } from '@/api/client';
import {
  createExperiment,
  fetchDatasetCases,
  type DatasetCatalogResponse,
  type ExperimentDetailResponse,
  type SystemType,
} from '@/api/evaluation';
import {
  ABLATION_SYSTEM_ORDER,
  STANDARD_SYSTEM_ORDER,
  SYSTEM_LABELS,
  SYSTEM_ORDER,
} from '@/components/evaluation/evaluationUtils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { AccessibleDialog } from '@/components/ui/dialog';

interface CreateExperimentDialogProps {
  open: boolean;
  onClose: () => void;
  catalog: DatasetCatalogResponse;
  onCreated: (exp: ExperimentDetailResponse) => void;
}

function makeClientIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `eval-${crypto.randomUUID()}`;
  }
  return `eval-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function CreateExperimentDialog({
  open,
  onClose,
  catalog,
  onCreated,
}: CreateExperimentDialogProps) {
  const defaultDataset = catalog.datasets[0]?.dataset_version ?? 'aura-benchmark-v1.0.0-candidate';
  const defaultGen = catalog.default_generation_config as Record<string, unknown>;

  const [name, setName] = useState('Dev smoke comparison');
  const [mode, setMode] = useState<'development_smoke' | 'validation' | 'research'>(
    'development_smoke',
  );
  const [datasetVersion, setDatasetVersion] = useState(defaultDataset);
  const [split, setSplit] = useState<'dev' | 'validation' | 'held_out_candidate'>('dev');
  const [selectedSystems, setSelectedSystems] = useState<SystemType[]>([
    'aura',
    's1',
    's2',
    's3',
    's4',
  ]);
  const [selectedCaseIds, setSelectedCaseIds] = useState<string[]>([]);
  const [categoryFilter, setCategoryFilter] = useState<string>('all');
  const [modelName, setModelName] = useState<string>(catalog.default_model ?? 'qwen2.5:1.5b');
  const [repetitions, setRepetitions] = useState<number>(1);
  const [executionSeed, setExecutionSeed] = useState<number>(42);
  const [warmupEnabled, setWarmupEnabled] = useState<boolean>(true);
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => makeClientIdempotencyKey());
  const [submittingAction, setSubmittingAction] = useState<'create' | 'start' | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const initializedDefaultsRef = useRef(false);

  const selectedDataset = useMemo(
    () =>
      catalog.datasets.find(
        (d) => d.dataset_version === datasetVersion || d.release_version === datasetVersion,
      ) ?? catalog.datasets[0],
    [catalog.datasets, datasetVersion],
  );

  // Regenerate idempotency key when user intentionally modifies form inputs
  useEffect(() => {
    setIdempotencyKey(makeClientIdempotencyKey());
    setSubmitError(null);
  }, [
    name,
    mode,
    datasetVersion,
    split,
    selectedSystems,
    selectedCaseIds,
    modelName,
    repetitions,
    executionSeed,
    warmupEnabled,
  ]);

  // Reset case selection when dataset or split changes or dialog closes
  useEffect(() => {
    setSelectedCaseIds([]);
    setCategoryFilter('all');
    initializedDefaultsRef.current = false;
  }, [datasetVersion, split, open]);

  const casesQuery = useQuery({
    queryKey: ['eval-dataset-cases', datasetVersion, split],
    queryFn: ({ signal }) => fetchDatasetCases(datasetVersion, split, signal),
    enabled: open && Boolean(datasetVersion),
    retry: false,
  });

  const cases = casesQuery.data?.cases ?? [];
  const categories = useMemo(
    () => Array.from(new Set(cases.map((c) => c.primary_category))).sort(),
    [cases],
  );
  const visibleCases = useMemo(
    () =>
      categoryFilter === 'all' ? cases : cases.filter((c) => c.primary_category === categoryFilter),
    [cases, categoryFilter],
  );

  // Default to first 3 dev cases once on initial load (never override an explicit Clear)
  useEffect(() => {
    if (
      open &&
      !initializedDefaultsRef.current &&
      cases.length > 0 &&
      mode === 'development_smoke'
    ) {
      initializedDefaultsRef.current = true;
      setSelectedCaseIds(cases.slice(0, 3).map((c) => c.case_id));
    }
  }, [cases, mode, open]);

  const maxAllowedCases = mode === 'development_smoke' ? (catalog.smoke_max_cases ?? 10) : 120;

  const selectedCasesMeta = useMemo(
    () => cases.filter((c) => selectedCaseIds.includes(c.case_id)),
    [cases, selectedCaseIds],
  );
  const plannedTurnExecutions = useMemo(() => {
    const turnsPerRep = selectedCasesMeta.reduce((sum, c) => sum + c.turn_count, 0);
    return turnsPerRep * selectedSystems.length * repetitions;
  }, [selectedCasesMeta, selectedSystems.length, repetitions]);

  const gateBlockedReason = useMemo(() => {
    if (!selectedDataset) return 'No registered dataset available.';
    if (split === 'held_out_candidate') {
      return 'Held-out candidate split cannot be run until human review and sealing are completed.';
    }
    if (!selectedDataset.allowed_modes.includes(mode)) {
      return `Dataset '${selectedDataset.dataset_version}' has status '${selectedDataset.status}' (${selectedDataset.review_status}) and only permits: ${selectedDataset.allowed_modes.join(', ')}.`;
    }
    if (mode === 'development_smoke' && split !== 'dev') {
      return 'Development smoke mode is restricted to the dev split.';
    }
    if (mode !== 'development_smoke' && !selectedDataset.human_reviewed) {
      return `${mode} mode requires an approved, human-reviewed sealed release.`;
    }
    return null;
  }, [selectedDataset, mode, split]);

  function toggleSystem(sys: SystemType) {
    setSelectedSystems((prev) => {
      if (prev.includes(sys)) {
        return prev.length > 1 ? prev.filter((s) => s !== sys) : prev;
      }
      return SYSTEM_ORDER.filter((s) => prev.includes(s) || s === sys);
    });
  }

  function toggleCase(caseId: string) {
    setSelectedCaseIds((prev) => {
      if (prev.includes(caseId)) {
        return prev.filter((id) => id !== caseId);
      }
      if (prev.length >= maxAllowedCases) {
        return prev;
      }
      return [...prev, caseId];
    });
  }

  async function handleSubmit(startImmediately: boolean) {
    if (submittingAction) return;
    if (selectedCaseIds.length === 0) {
      setSubmitError('Select at least one case before creating the experiment.');
      return;
    }
    setSubmittingAction(startImmediately ? 'start' : 'create');
    setSubmitError(null);
    try {
      const created = await createExperiment(
        {
          name: name.trim(),
          mode,
          split,
          systems: selectedSystems,
          repetitions,
          execution_seed: executionSeed,
          dataset_version: selectedDataset?.dataset_version ?? datasetVersion,
          dataset_release_version: selectedDataset?.release_version ?? null,
          case_ids: selectedCaseIds,
          model_name: modelName,
          temperature:
            typeof defaultGen.temperature === 'number' ? defaultGen.temperature : undefined,
          num_ctx: typeof defaultGen.num_ctx === 'number' ? defaultGen.num_ctx : undefined,
          num_predict:
            typeof defaultGen.num_predict === 'number' ? defaultGen.num_predict : undefined,
          seed: typeof defaultGen.seed === 'number' ? defaultGen.seed : undefined,
          warmup_enabled: warmupEnabled,
          start_immediately: startImmediately,
          idempotency_key: idempotencyKey,
        },
        idempotencyKey,
      );
      onCreated(created);
      onClose();
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setSubmitError(`${err.code}: ${err.message}`);
      } else {
        setSubmitError(err instanceof Error ? err.message : 'Failed to create experiment.');
      }
    } finally {
      setSubmittingAction(null);
    }
  }

  return (
    <AccessibleDialog
      open={open}
      onClose={() => {
        if (!submittingAction) onClose();
      }}
      title="New Evaluation Experiment"
      description="Configure an isolated, reproducible comparison across AURA and baselines S1–S4."
      className="max-w-3xl"
    >
      <div className="space-y-4 text-xs">
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label htmlFor="exp-name" className="font-medium text-foreground">
              Experiment name
            </label>
            <input
              id="exp-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={255}
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs text-foreground"
            />
          </div>

          <div className="space-y-1">
            <label htmlFor="exp-model" className="font-medium text-foreground">
              Allowed model configuration
            </label>
            <select
              id="exp-model"
              value={modelName}
              onChange={(e) => setModelName(e.target.value)}
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs font-mono text-foreground"
            >
              {(catalog.supported_models ?? [catalog.default_model ?? 'qwen2.5:1.5b']).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <label htmlFor="exp-mode" className="font-medium text-foreground">
              Experiment mode
            </label>
            <select
              id="exp-mode"
              value={mode}
              onChange={(e) =>
                setMode(e.target.value as 'development_smoke' | 'validation' | 'research')
              }
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs text-foreground"
            >
              <option value="development_smoke">Development smoke (dev split, &lt;=10 cases)</option>
              <option value="validation">Validation (sealed release required)</option>
              <option value="research">Research (sealed &amp; reviewed release required)</option>
            </select>
          </div>

          <div className="space-y-1">
            <label htmlFor="exp-dataset" className="font-medium text-foreground">
              Dataset / release &amp; split
            </label>
            <div className="flex gap-2">
              <select
                id="exp-dataset"
                value={datasetVersion}
                onChange={(e) => setDatasetVersion(e.target.value)}
                className="h-9 min-w-0 flex-1 rounded-xl border border-border bg-surface-subtle px-2.5 text-xs text-foreground"
              >
                {catalog.datasets.map((d) => (
                  <option key={d.dataset_version} value={d.dataset_version}>
                    {d.dataset_version} ({d.review_status})
                  </option>
                ))}
              </select>
              <select
                aria-label="Dataset split"
                value={split}
                onChange={(e) =>
                  setSplit(e.target.value as 'dev' | 'validation' | 'held_out_candidate')
                }
                className="h-9 rounded-xl border border-border bg-surface-subtle px-2.5 text-xs text-foreground"
              >
                <option value="dev">dev</option>
                <option value="validation">validation</option>
                <option value="held_out_candidate">held_out_candidate</option>
              </select>
            </div>
          </div>
        </div>

        {gateBlockedReason && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-warning-border bg-warning-soft p-3 text-xs text-foreground"
          >
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
            <div>
              <p className="font-semibold">Release gate restriction</p>
              <p className="mt-0.5 text-muted-foreground">{gateBlockedReason}</p>
            </div>
          </div>
        )}

        {/* Systems + Repetitions + Seed + Warm-up */}
        <div className="space-y-2">
          <p className="font-medium text-foreground">Systems to include</p>
          <div className="flex flex-wrap gap-2">
            {STANDARD_SYSTEM_ORDER.map((sys) => {
              const checked = selectedSystems.includes(sys);
              return (
                <button
                  key={sys}
                  type="button"
                  role="checkbox"
                  aria-checked={checked}
                  onClick={() => toggleSystem(sys)}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium aura-transition ${
                    checked
                      ? 'border-primary bg-primary/10 text-foreground'
                      : 'border-border bg-surface-subtle text-muted-foreground'
                  }`}
                >
                  {checked ? (
                    <CheckSquare className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  ) : (
                    <Square className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{SYSTEM_LABELS[sys]}</span>
                </button>
              );
            })}
          </div>

          <details className="rounded-xl border border-border bg-surface-subtle/40 px-3 py-2">
            <summary className="cursor-pointer font-medium text-foreground">
              Optional AURA ablation variants (Module 15)
            </summary>
            <p className="mt-1 text-[11px] text-muted-foreground">
              Ablations isolate individual AURA mechanisms (state updates, precedence conflict
              resolution, or state-informed planning) using the same model and budget.
            </p>
            <div className="mt-2 grid gap-2 sm:grid-cols-3">
              {ABLATION_SYSTEM_ORDER.map((sys) => {
                const checked = selectedSystems.includes(sys);
                const spec = (catalog.ablation_variants ?? []).find((v) => v.system_type === sys);
                return (
                  <button
                    key={sys}
                    type="button"
                    role="checkbox"
                    aria-checked={checked}
                    onClick={() => toggleSystem(sys)}
                    className={`flex flex-col items-start gap-1 rounded-lg border p-2 text-left text-xs aura-transition ${
                      checked
                        ? 'border-primary bg-primary/10 text-foreground'
                        : 'border-border bg-card text-muted-foreground'
                    }`}
                  >
                    <div className="flex items-center gap-1.5 font-medium">
                      {checked ? (
                        <CheckSquare className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                      ) : (
                        <Square className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      )}
                      <span>{spec?.display_name ?? SYSTEM_LABELS[sys]}</span>
                    </div>
                    {spec && (
                      <span className="text-[11px] font-normal text-muted-foreground">
                        Removed: {spec.removed_component}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </details>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1">
            <label htmlFor="exp-reps" className="font-medium text-foreground">
              Repetitions
            </label>
            <input
              id="exp-reps"
              type="number"
              min={1}
              max={10}
              value={repetitions}
              onChange={(e) => setRepetitions(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 font-mono text-xs text-foreground"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="exp-seed" className="font-medium text-foreground">
              Execution seed
            </label>
            <input
              id="exp-seed"
              type="number"
              min={0}
              value={executionSeed}
              onChange={(e) => setExecutionSeed(Math.max(0, Number(e.target.value) || 0))}
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 font-mono text-xs text-foreground"
            />
          </div>
          <div className="flex items-end pb-1">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-foreground">
              <input
                type="checkbox"
                checked={warmupEnabled}
                onChange={(e) => setWarmupEnabled(e.target.checked)}
                className="h-4 w-4 rounded border-border"
              />
              <span>Include warm-up probe (excluded from totals)</span>
            </label>
          </div>
        </div>

        {/* Case Selection */}
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-foreground">
              Case selection ({selectedCaseIds.length} / {maxAllowedCases} max)
            </span>
            <div className="flex items-center gap-2">
              <select
                aria-label="Filter cases by category"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className="h-8 rounded-lg border border-border bg-surface-subtle px-2 text-xs text-foreground"
              >
                <option value="all">All categories</option>
                {categories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  setSelectedCaseIds(visibleCases.slice(0, maxAllowedCases).map((c) => c.case_id))
                }
                disabled={visibleCases.length === 0}
              >
                Select up to {maxAllowedCases}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setSelectedCaseIds([])}
                disabled={selectedCaseIds.length === 0}
              >
                Clear
              </Button>
            </div>
          </div>

          {casesQuery.isLoading && (
            <div className="flex items-center gap-2 rounded-xl border border-border p-4 text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
              <span>Loading server-registered cases…</span>
            </div>
          )}

          {casesQuery.error && (
            <div
              role="alert"
              className="rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
            >
              {casesQuery.error instanceof Error
                ? casesQuery.error.message
                : 'Unable to list cases for this split.'}
            </div>
          )}

          {cases.length > 0 && (
            <div className="max-h-44 overflow-y-auto rounded-xl border border-border bg-surface-subtle/50 p-2 space-y-1">
              {visibleCases.map((c) => {
                const isSelected = selectedCaseIds.includes(c.case_id);
                const disabled = !isSelected && selectedCaseIds.length >= maxAllowedCases;
                return (
                  <label
                    key={c.case_id}
                    className={`flex items-start gap-2 rounded-lg px-2 py-1.5 text-xs ${
                      disabled ? 'opacity-50' : 'cursor-pointer hover:bg-card'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={isSelected}
                      disabled={disabled}
                      onChange={() => toggleCase(c.case_id)}
                      className="mt-0.5 h-3.5 w-3.5"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono font-semibold text-foreground">{c.case_id}</span>
                        <Badge variant="outline">{c.primary_category}</Badge>
                        <span className="text-muted-foreground">{c.turn_count} turns</span>
                      </div>
                      <p className="truncate text-[11px] text-muted-foreground">{c.description}</p>
                    </div>
                  </label>
                );
              })}
            </div>
          )}
        </div>

        {/* Pre-start Summary */}
        <div className="rounded-xl border border-border bg-surface-subtle p-3 space-y-1.5">
          <p className="font-semibold text-foreground">Pre-start summary</p>
          <div className="grid gap-2 sm:grid-cols-3 text-[11px]">
            <div>
              <span className="text-muted-foreground">Selected cases:</span>{' '}
              <span className="font-mono font-semibold text-foreground">
                {selectedCaseIds.length}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Selected systems:</span>{' '}
              <span className="font-mono font-semibold text-foreground">
                {selectedSystems.join(', ').toUpperCase()}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Repetitions:</span>{' '}
              <span className="font-mono font-semibold text-foreground">{repetitions}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Planned user-turn executions:</span>{' '}
              <span className="font-mono font-semibold text-foreground">
                {plannedTurnExecutions}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Concurrency policy:</span>{' '}
              <span className="font-medium text-foreground">Serial (1 active execution)</span>
            </div>
            <div>
              <span className="text-muted-foreground">Dataset review status:</span>{' '}
              <Badge variant={selectedDataset?.human_reviewed ? 'success' : 'warning'}>
                {selectedDataset?.human_reviewed
                  ? 'Dataset release reviewed & sealed'
                  : 'Dataset review pending'}
              </Badge>
            </div>
          </div>
          <p className="text-[11px] text-muted-foreground">
            Planned turn executions are derived strictly from selected case turn counts and do not
            estimate token cost or completion time.
          </p>
        </div>

        {submitError && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{submitError}</span>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-border">
          <Button
            type="button"
            variant="ghost"
            onClick={onClose}
            disabled={Boolean(submittingAction)}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={
              Boolean(submittingAction) ||
              Boolean(gateBlockedReason) ||
              selectedCaseIds.length === 0 ||
              name.trim().length < 2
            }
            onClick={() => handleSubmit(false)}
          >
            {submittingAction === 'create' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>Create experiment (pending)</span>
          </Button>
          <Button
            type="button"
            disabled={
              Boolean(submittingAction) ||
              Boolean(gateBlockedReason) ||
              selectedCaseIds.length === 0 ||
              name.trim().length < 2
            }
            onClick={() => handleSubmit(true)}
          >
            {submittingAction === 'start' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>Create &amp; start inference</span>
          </Button>
        </div>
      </div>
    </AccessibleDialog>
  );
}
