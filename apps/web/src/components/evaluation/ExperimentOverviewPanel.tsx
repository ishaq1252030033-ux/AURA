import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Loader2,
  Play,
  RotateCcw,
  ShieldAlert,
  Square,
  XCircle,
} from 'lucide-react';
import { useState } from 'react';

import {
  type DenominatorView,
  type ExperimentDetailResponse,
  type SystemType,
} from '@/api/evaluation';
import { extractExperimentSummary } from '@/components/evaluation/evaluationUtils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AccessibleDialog } from '@/components/ui/dialog';

interface ExperimentOverviewPanelProps {
  experiment: ExperimentDetailResponse;
  lastRefreshedAt: string | null;
  actionPending: 'start' | 'cancel' | 'resume' | null;
  actionError: string | null;
  activeSystemFilter: SystemType | 'all';
  denominatorView: DenominatorView;
  onStart: () => void;
  onCancel: () => void;
  onResume: () => void;
  onExportJson: () => void;
  onExportCsv: () => void;
  exporting: 'json' | 'csv' | null;
}

export function ExperimentOverviewPanel({
  experiment,
  lastRefreshedAt,
  actionPending,
  actionError,
  activeSystemFilter,
  denominatorView,
  onStart,
  onCancel,
  onResume,
  onExportJson,
  onExportCsv,
  exporting,
}: ExperimentOverviewPanelProps) {
  const [cancelConfirmOpen, setCancelConfirmOpen] = useState(false);

  const summary = extractExperimentSummary(experiment.summary);
  const cov = summary.coverage ?? (experiment.coverage as Record<string, number>);
  const totalScheduled = cov.total_scheduled_turns ?? 0;
  const completed = cov.completed_turns ?? 0;
  const failed = cov.failed_turns ?? 0;
  const cancelled = cov.cancelled_turns ?? 0;
  const blocked = cov.blocked_turns ?? 0;
  const pending = cov.pending_turns ?? 0;
  const attempted = completed + failed;

  const executionCoveragePct =
    totalScheduled > 0
      ? Math.round(((completed + failed + cancelled + blocked) / totalScheduled) * 100)
      : 0;
  const terminalProgressPct =
    totalScheduled > 0 ? Math.round((completed / totalScheduled) * 100) : 0;
  const successRateAmongAttemptedPct =
    attempted > 0 ? Math.round((completed / attempted) * 100) : null;

  const manifest = (experiment.manifest ?? {}) as Record<string, unknown>;
  const versions = (manifest.versions ?? {}) as Record<string, unknown>;
  const isSealed = Boolean(experiment.dataset_release_version);
  const humanSummary = summary.human_review_summary;
  const reviewStatus = humanSummary?.rubric_review_status ?? summary.rubric_review_status ?? 'pending_human_review';
  const isHumanReviewed = reviewStatus === 'reviewed_adjudicated';
  const isPartialReview =
    reviewStatus === 'partial_in_review' || reviewStatus === 'disagreements_pending';
  const containsSyntheticTest = Boolean(humanSummary?.contains_synthetic_test_labels);
  const activeExec = experiment.active_execution as Record<string, unknown> | null;
  const warmup = summary.warmup_telemetry;

  const canStart = experiment.status === 'pending';
  const canCancel = experiment.status === 'pending' || experiment.status === 'running';
  const canResume =
    (experiment.status === 'cancelled' || experiment.status === 'failed') &&
    (pending > 0 || cancelled > 0);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>{experiment.name}</CardTitle>
              <Badge
                variant={
                  experiment.status === 'completed'
                    ? 'success'
                    : experiment.status === 'running'
                      ? 'primarySoft'
                      : experiment.status === 'failed'
                        ? 'destructive'
                        : 'secondary'
                }
              >
                {experiment.status === 'running' && (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                )}
                {experiment.status === 'completed' && (
                  <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                )}
                {experiment.status === 'failed' && <XCircle className="h-3 w-3" aria-hidden="true" />}
                <span className="capitalize">{experiment.status}</span>
              </Badge>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              {experiment.mode === 'development_smoke' && (
                <Badge variant="warning">Development smoke — not final research results</Badge>
              )}
              <Badge variant={isSealed ? 'success' : 'outline'}>
                {isSealed ? 'Dataset release reviewed & sealed' : 'Dataset review pending'}
              </Badge>
              <Badge
                variant={
                  isHumanReviewed ? 'success' : isPartialReview ? 'warning' : 'outline'
                }
              >
                {isHumanReviewed
                  ? `Answer review complete (${humanSummary?.adjudicated_count ?? 0}/${humanSummary?.eligible_responses ?? 0})`
                  : isPartialReview
                    ? `Answer review in progress (${humanSummary?.adjudicated_count ?? 0}/${humanSummary?.eligible_responses ?? 0}, ${humanSummary?.pending_count ?? 0} pending)`
                    : 'Human answer-quality review pending'}
              </Badge>
              {containsSyntheticTest && (
                <Badge variant="destructive">
                  TEST SYNTHETIC JUDGMENTS PRESENT (NOT HUMAN LABELS)
                </Badge>
              )}
            </div>
            <p className="text-[11px] text-muted-foreground">
              Dataset review validates case labels/evidence to seal a release; human answer-quality
              review judges actual generated responses per experiment (sealing a dataset never
              populates experiment answer-quality scores).
            </p>

            <CardDescription className="pt-1">
              Model <span className="font-mono text-foreground">{experiment.model_name}</span> ·{' '}
              Split <span className="font-mono text-foreground">{experiment.split}</span> · Dataset{' '}
              <span className="font-mono text-foreground">{experiment.dataset_version}</span>
              {lastRefreshedAt ? ` · Refreshed ${lastRefreshedAt}` : ''}
            </CardDescription>
          </div>

          {/* Lifecycle & Export Actions */}
          <div className="flex flex-wrap items-center gap-2">
            {canStart && (
              <Button
                type="button"
                size="sm"
                onClick={onStart}
                disabled={Boolean(actionPending)}
              >
                {actionPending === 'start' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>Start execution</span>
              </Button>
            )}
            {canCancel && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setCancelConfirmOpen(true)}
                disabled={Boolean(actionPending)}
              >
                <Square className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Cancel</span>
              </Button>
            )}
            {canResume && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={onResume}
                disabled={Boolean(actionPending)}
              >
                {actionPending === 'resume' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>Resume pending</span>
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onExportJson}
              disabled={Boolean(exporting)}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Export JSON (whole experiment)</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onExportCsv}
              disabled={Boolean(exporting)}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                Export CSV ({activeSystemFilter === 'all' ? 'whole experiment' : activeSystemFilter.toUpperCase()})
              </span>
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 text-xs">
        {/* Progress & Coverage Separation */}
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-border bg-surface-subtle/60 p-3">
            <p className="text-[11px] text-muted-foreground">Execution coverage</p>
            <p className="mt-1 font-mono text-base font-semibold text-foreground">
              {completed + failed + cancelled + blocked}/{totalScheduled} ({executionCoveragePct}%)
            </p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              Scheduled turns that reached any terminal state
            </p>
          </div>
          <div className="rounded-xl border border-border bg-surface-subtle/60 p-3">
            <p className="text-[11px] text-muted-foreground">Terminal completion</p>
            <p className="mt-1 font-mono text-base font-semibold text-foreground">
              {completed}/{totalScheduled} ({terminalProgressPct}%)
            </p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              Scheduled turns completed cleanly
            </p>
          </div>
          <div className="rounded-xl border border-border bg-surface-subtle/60 p-3">
            <p className="text-[11px] text-muted-foreground">Successful completion rate</p>
            <p className="mt-1 font-mono text-base font-semibold text-foreground">
              {successRateAmongAttemptedPct !== null
                ? `${completed}/${attempted} (${successRateAmongAttemptedPct}%)`
                : '0/0 (Not attempted)'}
            </p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              Completed turns among attempted turns
            </p>
          </div>
        </div>

        {/* Turn Status Counts */}
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="success" className="font-mono">
            Completed: {completed}
          </Badge>
          <Badge variant={failed > 0 ? 'destructive' : 'outline'} className="font-mono">
            Failed: {failed}
          </Badge>
          <Badge variant={blocked > 0 ? 'warning' : 'outline'} className="font-mono">
            Blocked: {blocked}
          </Badge>
          <Badge variant="secondary" className="font-mono">
            Cancelled: {cancelled}
          </Badge>
          <Badge variant="outline" className="font-mono">
            Pending: {pending}
          </Badge>
        </div>

        {activeExec && (
          <div className="flex items-center gap-2 rounded-xl border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden="true" />
            <span>
              Currently executing:{' '}
              <span className="font-mono font-semibold">
                {String(activeExec.system_type).toUpperCase()} · {String(activeExec.case_id)} · rep{' '}
                {String(activeExec.repetition)} · turn {String(activeExec.turn_number)}
              </span>
            </span>
          </div>
        )}

        {experiment.worker_warning && (
          <div
            role="status"
            className="flex items-start gap-2 rounded-xl border border-warning-border bg-warning-soft p-3 text-xs text-foreground"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
            <span>{experiment.worker_warning}</span>
          </div>
        )}

        {experiment.error_message && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{experiment.error_message}</span>
          </div>
        )}

        {actionError && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-semibold">Action blocked</p>
              <p className="text-muted-foreground">{actionError}</p>
              {actionError.includes('EXPERIMENT_DRIFT_DETECTED') && (
                <p className="text-foreground">
                  Frozen manifest, model digest, or runtime settings changed since creation. Create
                  a new experiment to run under the updated configuration.
                </p>
              )}
            </div>
          </div>
        )}

        {/* Export metadata note */}
        <p className="text-[11px] text-muted-foreground">
          JSON export contains the entire experiment manifest, summary, and case runs. CSV export
          reflects {activeSystemFilter === 'all' ? 'all systems' : activeSystemFilter.toUpperCase()}{' '}
          under the <span className="font-mono">{denominatorView}</span> denominator view using
          server-authoritative metrics.
        </p>

        {/* Progressive disclosure: Frozen Configuration & Manifest */}
        <details className="rounded-xl border border-border bg-surface-subtle/40 p-3">
          <summary className="cursor-pointer font-semibold text-foreground">
            Technical Configuration &amp; Frozen Manifest
          </summary>
          <div className="mt-3 grid gap-2 sm:grid-cols-2 text-[11px]">
            <div>
              <span className="text-muted-foreground">Experiment ID:</span>{' '}
              <span className="font-mono text-foreground">{experiment.id}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Prompt bundle:</span>{' '}
              <span className="font-mono text-foreground">{experiment.prompt_bundle_version}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Scorer version:</span>{' '}
              <span className="font-mono text-foreground">
                {String(versions.scorer_version ?? 'eval-metrics-v1.0.0')}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Model digest:</span>{' '}
              <span className="font-mono text-foreground break-all">
                {experiment.model_digest ?? 'Pending resolution'}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Config hash:</span>{' '}
              <span className="font-mono text-foreground break-all">{experiment.config_hash}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Dataset hash:</span>{' '}
              <span className="font-mono text-foreground break-all">{experiment.dataset_hash}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Created / Started / Finished:</span>{' '}
              <span className="font-mono text-foreground">
                {new Date(experiment.created_at).toLocaleString()}
                {experiment.started_at
                  ? ` → ${new Date(experiment.started_at).toLocaleString()}`
                  : ''}
                {experiment.finished_at
                  ? ` → ${new Date(experiment.finished_at).toLocaleString()}`
                  : ''}
              </span>
            </div>
            {warmup && (
              <div>
                <span className="text-muted-foreground">Warm-up probe:</span>{' '}
                <span className="font-mono text-foreground">
                  {warmup.status} · {warmup.total_tokens ?? 0} tok · {warmup.wall_clock_ms ?? 0} ms
                  (excluded from primary totals)
                </span>
              </div>
            )}
          </div>
          <pre className="mt-2 max-h-40 overflow-auto rounded-lg border border-border bg-card p-2 font-mono text-[11px] text-foreground">
            {JSON.stringify(experiment.generation_config, null, 2)}
          </pre>
        </details>
      </CardContent>

      {/* Cancel confirmation dialog */}
      <AccessibleDialog
        open={cancelConfirmOpen}
        onClose={() => setCancelConfirmOpen(false)}
        title="Cancel running experiment?"
        description="Cooperative cancellation stops unstarted turns cleanly."
      >
        <div className="space-y-4 text-xs">
          <p className="leading-relaxed text-muted-foreground">
            Already completed turns and their recorded metrics/telemetry will remain preserved in
            this experiment. Unstarted pending turns will be marked{' '}
            <span className="font-mono text-foreground">cancelled</span>. If you later resume,
            only remaining pending turns execute; completed or failed turns are never replayed.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setCancelConfirmOpen(false)}>
              Keep running
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                setCancelConfirmOpen(false);
                onCancel();
              }}
            >
              Confirm cancellation
            </Button>
          </div>
        </div>
      </AccessibleDialog>
    </Card>
  );
}
