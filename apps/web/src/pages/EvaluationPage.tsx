import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, BarChart3, Loader2, Plus, RefreshCw } from 'lucide-react';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';

import { ApiRequestError } from '@/api/client';
import {
  cancelExperiment,
  downloadExperimentCsv,
  downloadExperimentJson,
  fetchEvaluationDatasets,
  fetchExperimentDetail,
  fetchExperiments,
  resumeExperiment,
  startExperiment,
  type DenominatorView,
  type ExperimentDetailResponse,
  type SystemType,
} from '@/api/evaluation';
import { useAuth } from '@/components/auth/AuthContext';
import { AnswerReviewSection } from '@/components/evaluation/AnswerReviewSection';
import { CaseTurnInspectorSection } from '@/components/evaluation/CaseTurnInspectorSection';
import { ComparisonMatrixSection } from '@/components/evaluation/ComparisonMatrixSection';
import { CreateExperimentDialog } from '@/components/evaluation/CreateExperimentDialog';
import { ExperimentOverviewPanel } from '@/components/evaluation/ExperimentOverviewPanel';

const LazyEvaluationChartsSection = lazy(() =>
  import('@/components/evaluation/EvaluationChartsSection').then((m) => ({
    default: m.EvaluationChartsSection,
  })),
);
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { broadcastAuraSync, subscribeAuraSync } from '@/lib/crossTabSync';

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function EvaluationPage() {
  const { user } = useAuth();
  const userId = user?.id ?? 'anonymous';
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedIdParam = searchParams.get('experiment');

  const [createOpen, setCreateOpen] = useState(false);
  const [denominatorView, setDenominatorView] =
    useState<DenominatorView>('all_eligible_attempted');
  const [systemFilter, setSystemFilter] = useState<SystemType | 'all'>('all');
  const [actionPending, setActionPending] = useState<'start' | 'cancel' | 'resume' | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<'json' | 'csv' | null>(null);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<string | null>(null);
  const [statusAnnouncement, setStatusAnnouncement] = useState<string>('');
  const prevStatusRef = useRef<string | null>(null);

  const datasetsQuery = useQuery({
    queryKey: ['eval-datasets', userId],
    queryFn: ({ signal }) => fetchEvaluationDatasets(signal),
    enabled: Boolean(user),
  });

  const experimentsQuery = useQuery({
    queryKey: ['eval-experiments', userId],
    queryFn: ({ signal }) => fetchExperiments(0, 50, signal),
    enabled: Boolean(user),
  });

  const experiments = experimentsQuery.data?.experiments ?? [];

  // Select first experiment if URL has no ?experiment= and list is non-empty
  useEffect(() => {
    if (!selectedIdParam && experiments.length > 0) {
      setSearchParams({ experiment: experiments[0].id }, { replace: true });
    }
  }, [experiments, selectedIdParam, setSearchParams]);

  const activeExperimentId = selectedIdParam ?? null;

  const detailQuery = useQuery({
    queryKey: ['eval-experiment-detail', userId, activeExperimentId],
    queryFn: async ({ signal }) => {
      const res = await fetchExperimentDetail(activeExperimentId!, signal);
      setLastRefreshedAt(new Date().toLocaleTimeString());
      return res;
    },
    enabled: Boolean(user && activeExperimentId),
    retry: false,
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st === 'running' || st === 'pending' ? 2500 : false;
    },
  });

  const selectedExperiment = detailQuery.data ?? null;

  // Announce only meaningful lifecycle status transitions to screen readers (never every tick)
  useEffect(() => {
    const nextStatus = selectedExperiment?.status ?? null;
    if (
      nextStatus &&
      prevStatusRef.current &&
      prevStatusRef.current !== nextStatus &&
      selectedExperiment
    ) {
      setStatusAnnouncement(
        `Experiment ${selectedExperiment.name} status changed to ${nextStatus}.`,
      );
      void queryClient.invalidateQueries({
        queryKey: ['eval-results', userId, selectedExperiment.id],
      });
    }
    prevStatusRef.current = nextStatus;
  }, [queryClient, selectedExperiment, userId]);

  // Cross-tab sync for experiment lifecycle actions
  useEffect(() => {
    if (!user) return;
    return subscribeAuraSync((msg) => {
      if (msg.type === 'evaluation_changed' && msg.userId === user.id) {
        void queryClient.invalidateQueries({ queryKey: ['eval-experiments', user.id] });
        if (msg.experimentId && msg.experimentId === activeExperimentId) {
          void queryClient.invalidateQueries({
            queryKey: ['eval-experiment-detail', user.id, msg.experimentId],
          });
          void queryClient.invalidateQueries({
            queryKey: ['eval-results', user.id, msg.experimentId],
          });
        }
      }
    });
  }, [activeExperimentId, queryClient, user]);

  function selectExperiment(id: string) {
    setActionError(null);
    setSystemFilter('all');
    setSearchParams({ experiment: id });
  }

  async function refreshAfterMutation(expId: string) {
    await queryClient.invalidateQueries({ queryKey: ['eval-experiments', userId] });
    await queryClient.invalidateQueries({ queryKey: ['eval-experiment-detail', userId, expId] });
    await queryClient.invalidateQueries({ queryKey: ['eval-results', userId, expId] });
    broadcastAuraSync({ type: 'evaluation_changed', userId, experimentId: expId });
  }

  async function handleStart() {
    if (!selectedExperiment || actionPending) return;
    setActionPending('start');
    setActionError(null);
    try {
      await startExperiment(selectedExperiment.id);
      await refreshAfterMutation(selectedExperiment.id);
    } catch (err) {
      setActionError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Failed to start experiment.',
      );
    } finally {
      setActionPending(null);
    }
  }

  async function handleCancel() {
    if (!selectedExperiment || actionPending) return;
    setActionPending('cancel');
    setActionError(null);
    try {
      await cancelExperiment(selectedExperiment.id);
      await refreshAfterMutation(selectedExperiment.id);
    } catch (err) {
      setActionError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Failed to cancel experiment.',
      );
    } finally {
      setActionPending(null);
    }
  }

  async function handleResume() {
    if (!selectedExperiment || actionPending) return;
    setActionPending('resume');
    setActionError(null);
    try {
      await resumeExperiment(selectedExperiment.id);
      await refreshAfterMutation(selectedExperiment.id);
    } catch (err) {
      setActionError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Failed to resume experiment.',
      );
    } finally {
      setActionPending(null);
    }
  }

  async function handleExportJson() {
    if (!selectedExperiment || exporting) return;
    setExporting('json');
    setActionError(null);
    try {
      const { blob, filename } = await downloadExperimentJson(selectedExperiment.id);
      triggerBlobDownload(blob, filename);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to export JSON report.');
    } finally {
      setExporting(null);
    }
  }

  async function handleExportCsv() {
    if (!selectedExperiment || exporting) return;
    setExporting('csv');
    setActionError(null);
    try {
      const { blob, filename } = await downloadExperimentCsv(selectedExperiment.id, {
        systemType: systemFilter === 'all' ? undefined : systemFilter,
        denominatorView,
      });
      triggerBlobDownload(blob, filename);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to export CSV summary.');
    } finally {
      setExporting(null);
    }
  }

  function handleCreated(exp: ExperimentDetailResponse) {
    setSearchParams({ experiment: exp.id });
    void refreshAfterMutation(exp.id);
  }

  return (
    <div className="min-w-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        {/* Screen-reader polite status announcement (only on status transitions) */}
        <div className="sr-only" aria-live="polite" aria-atomic="true">
          {statusAnnouncement}
        </div>

        {/* Page Header & Intro */}
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-semibold tracking-tight text-foreground">Evaluation</h1>
              <Badge variant="outline">AURA vs. S1–S4</Badge>
            </div>
            <p className="max-w-3xl text-sm text-muted-foreground">
              Compares AURA (evolving structured user state + precedence + planned tools) against
              four baselines using identical models and generation budgets: S1 (current question),
              S2 (recent 20 messages), S3 (retrieved vector memory), and S4 (fixed profile). All
              metrics render strictly from persisted database experiment runs.
            </p>
          </div>

          <Button
            type="button"
            onClick={() => setCreateOpen(true)}
            disabled={!datasetsQuery.data}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>New experiment</span>
          </Button>
        </header>

        {/* Experiments List */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>Persisted Experiments</CardTitle>
                <CardDescription>
                  Select an experiment to inspect coverage, comparison metrics, charts, and turns.
                </CardDescription>
              </div>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => {
                  void experimentsQuery.refetch();
                  if (activeExperimentId) void detailQuery.refetch();
                }}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Refresh</span>
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            {experimentsQuery.isLoading ? (
              <div className="flex items-center gap-2 py-6 text-xs text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
                <span>Loading your persisted experiments…</span>
              </div>
            ) : experimentsQuery.error ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
                <span>
                  {experimentsQuery.error instanceof Error
                    ? experimentsQuery.error.message
                    : 'Unable to load experiments.'}
                </span>
              </div>
            ) : experiments.length === 0 && !activeExperimentId ? (
              <div className="flex flex-col items-center justify-center py-10 text-center">
                <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-border bg-surface-subtle text-primary">
                  <BarChart3 className="h-5 w-5" aria-hidden="true" />
                </div>
                <p className="mt-3 text-sm font-medium text-foreground">
                  No experiments yet. Create a development experiment to compare systems.
                </p>
              </div>
            ) : experiments.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No experiments owned by this account.
              </p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {experiments.map((exp) => {
                  const isSelected = exp.id === activeExperimentId;
                  return (
                    <button
                      key={exp.id}
                      type="button"
                      onClick={() => selectExperiment(exp.id)}
                      aria-current={isSelected ? 'true' : undefined}
                      className={`rounded-xl border p-3 text-left text-xs aura-transition ${
                        isSelected
                          ? 'border-primary bg-primary/5 ring-1 ring-primary'
                          : 'border-border bg-surface-subtle/40 hover:bg-surface-subtle'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-semibold text-foreground">{exp.name}</span>
                        <Badge
                          variant={
                            exp.status === 'completed'
                              ? 'success'
                              : exp.status === 'running'
                                ? 'primarySoft'
                                : exp.status === 'failed'
                                  ? 'destructive'
                                  : 'secondary'
                          }
                        >
                          {exp.status}
                        </Badge>
                      </div>
                      <div className="mt-1.5 space-y-0.5 text-[11px] text-muted-foreground">
                        <p className="truncate font-mono">
                          {exp.model_name} · {exp.mode} ({exp.split})
                        </p>
                        <p className="truncate font-mono">{exp.dataset_version}</p>
                        <p>{new Date(exp.created_at).toLocaleString()}</p>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Unauthorized / Missing Experiment Safe State */}
        {activeExperimentId && detailQuery.error && (
          <Card>
            <CardContent className="py-8">
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-4 text-xs text-foreground"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
                <div className="space-y-1">
                  <p className="font-semibold">Experiment unavailable</p>
                  <p className="text-muted-foreground">
                    {detailQuery.error instanceof ApiRequestError &&
                    detailQuery.error.status === 0
                      ? 'Network connection interrupted while refreshing experiment state. Your selection is preserved.'
                      : 'This experiment does not exist or is not accessible to the signed-in account.'}
                  </p>
                </div>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Selected Experiment Workspace */}
        {selectedExperiment && (
          <div className="space-y-6">
            <ExperimentOverviewPanel
              experiment={selectedExperiment}
              lastRefreshedAt={lastRefreshedAt}
              actionPending={actionPending}
              actionError={actionError}
              activeSystemFilter={systemFilter}
              denominatorView={denominatorView}
              onStart={handleStart}
              onCancel={handleCancel}
              onResume={handleResume}
              onExportJson={handleExportJson}
              onExportCsv={handleExportCsv}
              exporting={exporting}
            />

            <ComparisonMatrixSection
              experiment={selectedExperiment}
              denominatorView={denominatorView}
              onDenominatorViewChange={setDenominatorView}
            />

            <AnswerReviewSection
              experiment={selectedExperiment}
              onReviewed={() => void refreshAfterMutation(selectedExperiment.id)}
            />

            <Suspense
              fallback={
                <div className="rounded-xl border border-border bg-card p-6 text-xs text-muted-foreground">
                  Loading comparison charts…
                </div>
              }
            >
              <LazyEvaluationChartsSection
                experiment={selectedExperiment}
                denominatorView={denominatorView}
              />
            </Suspense>

            <CaseTurnInspectorSection
              userId={userId}
              experiment={selectedExperiment}
              systemFilter={systemFilter}
              onSystemFilterChange={setSystemFilter}
            />
          </div>
        )}
      </div>

      {datasetsQuery.data && (
        <CreateExperimentDialog
          open={createOpen}
          onClose={() => setCreateOpen(false)}
          catalog={datasetsQuery.data}
          onCreated={handleCreated}
        />
      )}
    </div>
  );
}
