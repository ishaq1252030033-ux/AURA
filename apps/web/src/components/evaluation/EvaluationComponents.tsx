import { BarChart3, CheckCircle2, Info, Loader2, Play, XCircle } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Tooltip } from '@/components/ui/tooltip';
import type {
  EvaluationCaseResultViewModel,
  EvaluationExperimentViewModel,
  EvaluationSystemMetricsViewModel,
} from '@/types/aura';

function formatMetric(value: number | null, suffix = ''): string {
  if (value === null) return 'N/A';
  return `${value}${suffix}`;
}

export function EvaluationProgress({
  experiment,
}: {
  experiment: Pick<
    EvaluationExperimentViewModel,
    'status' | 'completedCases' | 'totalCases' | 'name'
  >;
}) {
  const pct =
    experiment.totalCases > 0
      ? Math.round((experiment.completedCases / experiment.totalCases) * 100)
      : 0;

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>{experiment.name}</CardTitle>
            <CardDescription className="mt-0.5">
              {experiment.completedCases} of {experiment.totalCases} evaluation cases completed (
              {pct}%)
            </CardDescription>
          </div>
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
      </CardHeader>
      <CardContent>
        <div
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Experiment completion progress"
          className="h-2.5 w-full overflow-hidden rounded-full bg-surface-subtle"
        >
          <div
            className="h-full rounded-full bg-primary aura-transition"
            style={{ width: `${pct}%` }}
          />
        </div>
      </CardContent>
    </Card>
  );
}

export function EvaluationComparisonMatrix({
  metrics,
}: {
  metrics: EvaluationSystemMetricsViewModel[];
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>System Comparison Matrix</CardTitle>
        <CardDescription>
          Baselines without structured user state (S1–S4) report <code>N/A</code> for internal state
          metrics rather than <code>0</code>.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="w-full overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[720px] border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-border bg-surface-subtle text-muted-foreground">
                <th className="px-3 py-2.5 font-semibold">System</th>
                <th className="px-3 py-2.5 font-semibold">Task quality</th>
                <th className="px-3 py-2.5 font-semibold">Preference adherence</th>
                <th className="px-3 py-2.5 font-semibold">Tool accuracy</th>
                <th className="px-3 py-2.5 font-semibold">State precision</th>
                <th className="px-3 py-2.5 font-semibold">State recall</th>
                <th className="px-3 py-2.5 font-semibold">Conflict resolution</th>
                <th className="px-3 py-2.5 font-semibold">Avg tokens</th>
                <th className="px-3 py-2.5 font-semibold">Avg latency</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border bg-card">
              {metrics.map((row) => (
                <tr key={row.systemId} className="hover:bg-surface-subtle/50">
                  <td className="px-3 py-2.5 font-semibold text-foreground">
                    <Badge variant={row.systemId === 'aura' ? 'default' : 'secondary'}>
                      {row.systemLabel}
                    </Badge>
                  </td>
                  <td className="px-3 py-2.5 font-mono">{formatMetric(row.taskQuality, '%')}</td>
                  <td className="px-3 py-2.5 font-mono">
                    {formatMetric(row.preferenceAdherence, '%')}
                  </td>
                  <td className="px-3 py-2.5 font-mono">{formatMetric(row.toolAccuracy, '%')}</td>
                  <td className="px-3 py-2.5 font-mono text-muted-foreground">
                    {formatMetric(row.statePrecision, '%')}
                  </td>
                  <td className="px-3 py-2.5 font-mono text-muted-foreground">
                    {formatMetric(row.stateRecall, '%')}
                  </td>
                  <td className="px-3 py-2.5 font-mono text-muted-foreground">
                    {formatMetric(row.conflictResolution, '%')}
                  </td>
                  <td className="px-3 py-2.5 font-mono">{formatMetric(row.avgTokens)}</td>
                  <td className="px-3 py-2.5 font-mono">
                    {formatMetric(row.avgLatencyMs, ' ms')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}

export function EvaluationCharts({ metrics }: { metrics: EvaluationSystemMetricsViewModel[] }) {
  const chartData = metrics.map((m) => ({
    system: m.systemLabel,
    taskQuality: m.taskQuality ?? 0,
    preferenceAdherence: m.preferenceAdherence ?? 0,
    toolAccuracy: m.toolAccuracy ?? 0,
  }));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BarChart3 className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Quality &amp; Adherence by System</span>
        </CardTitle>
        <CardDescription>
          Task quality, preference adherence, and tool accuracy across AURA and baselines S1–S4.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="h-[280px] w-full min-w-0">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={chartData}
              margin={{ top: 8, right: 16, left: -12, bottom: 4 }}
              barCategoryGap="22%"
            >
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
              <XAxis
                dataKey="system"
                type="category"
                scale="band"
                padding={{ left: 16, right: 16 }}
                stroke="var(--muted-foreground)"
                fontSize={12}
              />
              <YAxis domain={[0, 100]} stroke="var(--muted-foreground)" fontSize={12} />
              <RechartsTooltip
                contentStyle={{
                  backgroundColor: 'var(--card)',
                  borderColor: 'var(--border)',
                  borderRadius: '12px',
                  color: 'var(--foreground)',
                  fontSize: '12px',
                }}
              />
              <Legend wrapperStyle={{ fontSize: '12px' }} />
              <Bar dataKey="taskQuality" name="Task quality (%)" fill="#4338CA" radius={[6, 6, 0, 0]} />
              <Bar
                dataKey="preferenceAdherence"
                name="Preference adherence (%)"
                fill="#047857"
                radius={[6, 6, 0, 0]}
              />
              <Bar
                dataKey="toolAccuracy"
                name="Tool accuracy (%)"
                fill="#B45309"
                radius={[6, 6, 0, 0]}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  );
}

export function EvaluationCaseDetailList({
  cases,
}: {
  cases: EvaluationCaseResultViewModel[];
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Case-Level Inspection</CardTitle>
        <CardDescription>
          Per-case outcomes comparing AURA against the best-scoring baseline.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2.5">
          {cases.map((item) => (
            <li
              key={item.id}
              className="rounded-xl border border-border bg-surface-subtle/60 p-3.5 text-xs space-y-1.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-foreground">{item.caseTitle}</span>
                  <Badge variant="outline">{item.category}</Badge>
                </div>
                <div className="flex items-center gap-2 font-mono">
                  <Badge variant="success">AURA {item.auraScore}%</Badge>
                  <Badge variant="secondary">Best baseline {item.baselineBestScore}%</Badge>
                </div>
              </div>
              <p className="text-muted-foreground leading-relaxed">{item.notes}</p>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export function EvaluationControlBar({
  defaultModel,
  experimentModel,
  runDisabled = true,
  availabilityReason = 'Evaluation runner becomes available after dataset and Ollama model integration (Modules 11–12).',
}: {
  defaultModel: string;
  experimentModel: string;
  runDisabled?: boolean;
  availabilityReason?: string;
}) {
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>Experiment Configuration</CardTitle>
            <CardDescription className="mt-1">
              Runs all five systems (AURA, S1–S4) under identical model, generation settings, tools,
              and token ceilings.
            </CardDescription>
          </div>
          <Tooltip label={runDisabled ? availabilityReason : 'Start benchmark experiment'} side="bottom">
            <Button disabled={runDisabled} aria-label="Run evaluation">
              <Play className="h-4 w-4" aria-hidden="true" />
              <span>Run evaluation</span>
            </Button>
          </Tooltip>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1">
            <label htmlFor="eval-dataset-select" className="text-xs font-medium text-muted-foreground">
              Benchmark dataset
            </label>
            <select
              id="eval-dataset-select"
              disabled={runDisabled}
              defaultValue="pending"
              className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs text-foreground disabled:opacity-60"
            >
              <option value="pending">No dataset manifest loaded (Module 11)</option>
            </select>
          </div>
          <div className="rounded-xl border border-border bg-surface-subtle/60 px-3 py-2 text-xs">
            <p className="text-muted-foreground">Configured experiment model</p>
            <p className="mt-0.5 font-mono font-semibold text-foreground">{experimentModel}</p>
          </div>
          <div className="rounded-xl border border-border bg-surface-subtle/60 px-3 py-2 text-xs">
            <p className="text-muted-foreground">Configured dev model</p>
            <p className="mt-0.5 font-mono font-semibold text-foreground">{defaultModel}</p>
          </div>
        </div>

        {runDisabled && (
          <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{availabilityReason}</span>
          </p>
        )}
      </CardContent>
    </Card>
  );
}
