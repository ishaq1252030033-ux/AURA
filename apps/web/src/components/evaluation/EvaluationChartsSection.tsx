import { BarChart3, Table as TableIcon } from 'lucide-react';
import { useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';

import type { DenominatorView, ExperimentDetailResponse, SystemType } from '@/api/evaluation';
import {
  extractExperimentSummary,
  formatRatioCell,
  pickDualMetric,
  SYSTEM_COLORS,
  SYSTEM_LABELS,
  SYSTEM_ORDER,
} from '@/components/evaluation/evaluationUtils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

type AccuracyMetricKey =
  | 'tool_selection'
  | 'calculator_exact'
  | 'citation_id_validity'
  | 'explicit_constraints'
  | 'retrieval_recall_over_labeled'
  | 'retrieval_precision_among_returned';

const ACCURACY_OPTIONS: { key: AccuracyMetricKey; label: string; dual: boolean }[] = [
  { key: 'tool_selection', label: 'Tool selection accuracy', dual: true },
  { key: 'calculator_exact', label: 'Calculator exact accuracy', dual: true },
  { key: 'citation_id_validity', label: 'Citation ID provenance validity', dual: true },
  { key: 'explicit_constraints', label: 'Explicit constraint pass rate', dual: true },
  { key: 'retrieval_recall_over_labeled', label: 'Retrieval recall (labeled)', dual: false },
  { key: 'retrieval_precision_among_returned', label: 'Retrieval precision (returned)', dual: false },
];

interface EvaluationChartsSectionProps {
  experiment: ExperimentDetailResponse;
  denominatorView: DenominatorView;
}

export function EvaluationChartsSection({
  experiment,
  denominatorView,
}: EvaluationChartsSectionProps) {
  const [selectedMetric, setSelectedMetric] = useState<AccuracyMetricKey>('tool_selection');
  const [showTableAlt, setShowTableAlt] = useState(false);

  const summary = extractExperimentSummary(experiment.summary);
  const perSystem = summary.per_system ?? {};
  const systems = SYSTEM_ORDER.filter(
    (s) => (experiment.systems as SystemType[]).includes(s) || Boolean(perSystem[s]),
  );
  const activeSystems = systems.length > 0 ? systems : SYSTEM_ORDER;

  const metricMeta =
    ACCURACY_OPTIONS.find((o) => o.key === selectedMetric) ?? ACCURACY_OPTIONS[0];

  const accuracyData = activeSystems.map((sys) => {
    const mBlock = perSystem[sys]?.metrics;
    let rawMetric = undefined;
    if (selectedMetric === 'tool_selection') {
      rawMetric = pickDualMetric(mBlock?.tool_selection, denominatorView);
    } else if (selectedMetric === 'calculator_exact') {
      rawMetric = pickDualMetric(mBlock?.calculator_exact, denominatorView);
    } else if (selectedMetric === 'citation_id_validity') {
      rawMetric = pickDualMetric(mBlock?.citation_id_validity, denominatorView);
    } else if (selectedMetric === 'explicit_constraints') {
      rawMetric = pickDualMetric(mBlock?.explicit_constraints, denominatorView);
    } else if (selectedMetric === 'retrieval_recall_over_labeled') {
      rawMetric = mBlock?.retrieval_recall_over_labeled;
    } else if (selectedMetric === 'retrieval_precision_among_returned') {
      rawMetric = mBlock?.retrieval_precision_among_returned;
    }

    const cell = formatRatioCell(rawMetric, Boolean(perSystem[sys]));
    return {
      sys,
      system: sys.toUpperCase(),
      systemLabel: SYSTEM_LABELS[sys],
      value: cell.percentValue, // null stays null (gap, never zero-height bar!)
      displayText: cell.primaryText,
      ratioText: cell.secondaryText ?? cell.status,
      color: SYSTEM_COLORS[sys],
    };
  });

  const tokenData = activeSystems.map((sys) => {
    const eff = perSystem[sys]?.metrics?.efficiency;
    const exact = eff?.total_tokens_exact;
    const subtotal = eff?.known_total_tokens_subtotal;
    const value = exact ?? subtotal ?? null;
    return {
      sys,
      system: sys.toUpperCase(),
      tokens: value,
      isComplete: exact !== null && exact !== undefined,
      modelCalls: eff?.total_model_calls ?? 0,
      color: SYSTEM_COLORS[sys],
    };
  });

  const latencyData = activeSystems.map((sys) => {
    const eff = perSystem[sys]?.metrics?.efficiency;
    return {
      sys,
      system: sys.toUpperCase(),
      meanMs: eff?.wall_clock_ms_mean_known ?? null,
      sampleCount: eff?.total_runs ?? 0,
      color: SYSTEM_COLORS[sys],
    };
  });

  const outcomeData = activeSystems.map((sys) => {
    const cov = perSystem[sys]?.coverage ?? {};
    return {
      sys,
      system: sys.toUpperCase(),
      completed: cov.completed_turns ?? 0,
      failed: cov.failed_turns ?? 0,
      blocked: cov.blocked_turns ?? 0,
      cancelled: cov.cancelled_turns ?? 0,
      pending: cov.pending_turns ?? 0,
    };
  });

  const unavailableAccuracy = accuracyData.filter((d) => d.value === null);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Charts &amp; System Distributions</span>
            </CardTitle>
            <CardDescription className="mt-1">
              Honest separate scales: accuracy (0–100%), tokens (count), mean wall-clock latency
              (ms with sample count n), and turn outcomes. Missing values remain gaps, never zero.
            </CardDescription>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Select accuracy metric for chart"
              value={selectedMetric}
              onChange={(e) => setSelectedMetric(e.target.value as AccuracyMetricKey)}
              className="h-8 rounded-lg border border-border bg-surface-subtle px-2.5 text-xs text-foreground"
            >
              {ACCURACY_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.label}
                </option>
              ))}
            </select>

            <Button
              type="button"
              size="sm"
              variant="outline"
              aria-pressed={showTableAlt}
              className={showTableAlt ? 'border-primary bg-primary/10 text-foreground' : undefined}
              onClick={() => setShowTableAlt((prev) => !prev)}
            >
              <TableIcon className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{showTableAlt ? 'Hide data table' : 'Show data table'}</span>
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-6">
        <div className="grid gap-6 lg:grid-cols-2">
          {/* Chart 1: Accuracy (0-100%) */}
          <div className="rounded-xl border border-border bg-surface-subtle/30 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-foreground">
                {metricMeta.label} (%)
              </h3>
              <Badge variant="outline" className="text-[10px]">
                {metricMeta.dual
                  ? denominatorView === 'conditional_completed_only'
                    ? 'Completed only'
                    : 'All eligible attempted'
                  : 'All eligible'}
              </Badge>
            </div>
            <div className="h-[220px] w-full min-w-0">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={accuracyData} margin={{ top: 8, right: 12, left: -12, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="system" stroke="var(--muted-foreground)" fontSize={11} />
                  <YAxis domain={[0, 100]} unit="%" stroke="var(--muted-foreground)" fontSize={11} />
                  <RechartsTooltip
                    formatter={(val, _name, props) => {
                      const p = props?.payload as (typeof accuracyData)[number] | undefined;
                      if (val === null || val === undefined) {
                        return [p?.displayText ?? 'Unavailable', metricMeta.label];
                      }
                      return [`${val}% (${p?.ratioText ?? ''})`, metricMeta.label];
                    }}
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '10px',
                      color: 'var(--foreground)',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="value" name={metricMeta.label} radius={[6, 6, 0, 0]}>
                    {accuracyData.map((entry) => (
                      <Cell key={entry.sys} fill={entry.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
            {unavailableAccuracy.length > 0 && (
              <p className="text-[11px] text-muted-foreground">
                Unavailable (unplotted):{' '}
                {unavailableAccuracy.map((u) => `${u.system} (${u.displayText})`).join(', ')}
              </p>
            )}
          </div>

          {/* Chart 2: Total Tokens */}
          <div className="rounded-xl border border-border bg-surface-subtle/30 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-foreground">Total token usage (tokens)</h3>
              <Badge variant="outline" className="text-[10px]">
                Warm-up excluded
              </Badge>
            </div>
            <div className="h-[220px] w-full min-w-0">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={tokenData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="system" stroke="var(--muted-foreground)" fontSize={11} />
                  <YAxis stroke="var(--muted-foreground)" fontSize={11} />
                  <RechartsTooltip
                    formatter={(val, _name, props) => {
                      const p = props?.payload as (typeof tokenData)[number] | undefined;
                      if (val === null || val === undefined) return ['Unknown', 'Tokens'];
                      const suffix = p?.isComplete ? 'exact' : 'known subtotal (incomplete)';
                      return [
                        `${Number(val).toLocaleString()} tokens (${suffix}, ${p?.modelCalls ?? 0} calls)`,
                        'Tokens',
                      ];
                    }}
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '10px',
                      color: 'var(--foreground)',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="tokens" name="Total tokens" radius={[6, 6, 0, 0]}>
                    {tokenData.map((entry) => (
                      <Cell key={entry.sys} fill={entry.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Chart 3: Mean Wall-Clock Latency */}
          <div className="rounded-xl border border-border bg-surface-subtle/30 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-foreground">
                Mean wall-clock latency (ms)
              </h3>
              <span className="font-mono text-[10px] text-muted-foreground">
                {latencyData.map((d) => `${d.system}: n=${d.sampleCount}`).join(' · ')}
              </span>
            </div>
            <div className="h-[220px] w-full min-w-0">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={latencyData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="system" stroke="var(--muted-foreground)" fontSize={11} />
                  <YAxis unit=" ms" stroke="var(--muted-foreground)" fontSize={11} />
                  <RechartsTooltip
                    formatter={(val, _name, props) => {
                      const p = props?.payload as (typeof latencyData)[number] | undefined;
                      if (val === null || val === undefined) return ['Unknown', 'Mean latency'];
                      return [
                        `${Number(val).toLocaleString()} ms (n = ${p?.sampleCount ?? 0} runs)`,
                        'Mean wall-clock latency',
                      ];
                    }}
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '10px',
                      color: 'var(--foreground)',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="meanMs" name="Mean latency (ms)" radius={[6, 6, 0, 0]}>
                    {latencyData.map((entry) => (
                      <Cell key={entry.sys} fill={entry.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Chart 4: Execution Outcome Counts */}
          <div className="rounded-xl border border-border bg-surface-subtle/30 p-3 space-y-2">
            <h3 className="text-xs font-semibold text-foreground">
              Turn execution outcomes by system (count)
            </h3>
            <div className="h-[220px] w-full min-w-0">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={outcomeData} margin={{ top: 8, right: 12, left: -12, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="system" stroke="var(--muted-foreground)" fontSize={11} />
                  <YAxis allowDecimals={false} stroke="var(--muted-foreground)" fontSize={11} />
                  <RechartsTooltip
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '10px',
                      color: 'var(--foreground)',
                      fontSize: '12px',
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Bar dataKey="completed" name="Completed" stackId="out" fill="#047857" />
                  <Bar dataKey="failed" name="Failed" stackId="out" fill="#DC2626" />
                  <Bar dataKey="blocked" name="Blocked" stackId="out" fill="#D97706" />
                  <Bar dataKey="cancelled" name="Cancelled" stackId="out" fill="#6B7280" />
                  <Bar dataKey="pending" name="Pending" stackId="out" fill="#94A3B8" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        {/* Accessible Data Table Alternative */}
        {showTableAlt && (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full min-w-[680px] border-collapse text-left text-xs">
              <caption className="sr-only">
                Accessible tabular equivalent for {metricMeta.label}, tokens, mean latency, and
                turn execution outcomes.
              </caption>
              <thead>
                <tr className="border-b border-border bg-surface-subtle text-muted-foreground">
                  <th scope="col" className="px-3 py-2 font-semibold">
                    System
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {metricMeta.label}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Total tokens
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Mean latency (ms)
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Outcomes (C/F/B/Canc/P)
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border bg-card font-mono">
                {activeSystems.map((sys, idx) => {
                  const acc = accuracyData[idx];
                  const tok = tokenData[idx];
                  const lat = latencyData[idx];
                  const out = outcomeData[idx];
                  return (
                    <tr key={sys}>
                      <th scope="row" className="px-3 py-2 font-sans font-semibold text-foreground">
                        {SYSTEM_LABELS[sys]}
                      </th>
                      <td className="px-3 py-2">
                        {acc.displayText} {acc.ratioText ? `(${acc.ratioText})` : ''}
                      </td>
                      <td className="px-3 py-2">
                        {tok.tokens !== null
                          ? `${tok.tokens.toLocaleString()}${tok.isComplete ? '' : ' (subtotal)'}`
                          : 'Unknown'}
                      </td>
                      <td className="px-3 py-2">
                        {lat.meanMs !== null
                          ? `${lat.meanMs.toLocaleString()} ms (n=${lat.sampleCount})`
                          : 'Unknown'}
                      </td>
                      <td className="px-3 py-2">
                        {out.completed}/{out.failed}/{out.blocked}/{out.cancelled}/{out.pending}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
