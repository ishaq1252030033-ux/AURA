import { Info } from 'lucide-react';

import type { DenominatorView, ExperimentDetailResponse, SystemType } from '@/api/evaluation';
import {
  extractExperimentSummary,
  formatRatioCell,
  pickDualMetric,
  SYSTEM_LABELS,
  SYSTEM_ORDER,
  type FormattedMetricCell,
} from '@/components/evaluation/evaluationUtils';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

interface ComparisonMatrixSectionProps {
  experiment: ExperimentDetailResponse;
  denominatorView: DenominatorView;
  onDenominatorViewChange: (view: DenominatorView) => void;
}

function MetricCellDisplay({ cell }: { cell: FormattedMetricCell }) {
  if (cell.status === 'measured') {
    return (
      <div className="space-y-0.5">
        <span className="font-mono font-semibold text-foreground">{cell.primaryText}</span>
        {cell.secondaryText && (
          <p className="font-mono text-[11px] text-muted-foreground">{cell.secondaryText}</p>
        )}
      </div>
    );
  }
  if (cell.status === 'na') {
    return (
      <div className="space-y-0.5">
        <Badge variant="outline">N/A</Badge>
        <p className="text-[11px] text-muted-foreground">Does not apply</p>
      </div>
    );
  }
  if (cell.status === 'undefined') {
    return (
      <div className="space-y-0.5">
        <Badge variant="secondary">Undefined</Badge>
        <p className="font-mono text-[11px] text-muted-foreground">{cell.secondaryText}</p>
      </div>
    );
  }
  if (cell.status === 'unknown') {
    return (
      <div className="space-y-0.5">
        <Badge variant="warning">Unknown</Badge>
        <p className="text-[11px] text-muted-foreground">Missing telemetry</p>
      </div>
    );
  }
  return (
    <span className="text-[11px] italic text-muted-foreground">Not run</span>
  );
}

export function ComparisonMatrixSection({
  experiment,
  denominatorView,
  onDenominatorViewChange,
}: ComparisonMatrixSectionProps) {
  const summary = extractExperimentSummary(experiment.summary);
  const perSystem = summary.per_system ?? {};
  const manifest = (experiment.manifest ?? {}) as Record<string, unknown>;
  const versions = (manifest.versions ?? {}) as Record<string, unknown>;
  const scorerVersion = String(versions.scorer_version ?? 'eval-metrics-v1.0.0');
  const selectedSystems = new Set<SystemType>(experiment.systems as SystemType[]);
  const columns = SYSTEM_ORDER.filter((s) => selectedSystems.has(s) || Boolean(perSystem[s]));
  const displayCols = columns.length > 0 ? columns : SYSTEM_ORDER;

  const humanSummary = summary.human_review_summary;
  const reviewStatus = humanSummary?.rubric_review_status ?? summary.rubric_review_status ?? 'pending_human_review';
  const containsSyntheticTest = Boolean(humanSummary?.contains_synthetic_test_labels);

  type RatioRowSpec = {
    key: string;
    group: string;
    label: string;
    definition: string;
    unit: string;
    aggregation: string;
    supportsDualDenominator: boolean;
    extractCell: (sys: SystemType) => FormattedMetricCell;
  };

  const ratioRows: RatioRowSpec[] = [
    {
      key: 'state_field_value_scope_accuracy',
      group: 'Structured-state metrics (AURA only; N/A for S1–S4)',
      label: 'State field, value & scope accuracy',
      definition: 'Share of eligible turns where effective state matches expected field, value, and scope.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.state_metrics?.state_field_value_scope_accuracy,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'latest_preference_accuracy',
      group: 'Structured-state metrics (AURA only; N/A for S1–S4)',
      label: 'Latest preference accuracy',
      definition: 'Final-turn accuracy of latest active preferences against expected case end state.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.state_metrics?.latest_preference_accuracy,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'case_preference_evolution_accuracy',
      group: 'Structured-state metrics (AURA only; N/A for S1–S4)',
      label: 'Preference evolution accuracy',
      definition: 'Accuracy across multi-step persistent preference evolution checkpoints.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.state_metrics?.case_preference_evolution_accuracy,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'conflict_override_resolution_accuracy',
      group: 'Structured-state metrics (AURA only; N/A for S1–S4)',
      label: 'Conflict & override resolution',
      definition: 'Correct temporary override handling and reversion to underlying persistent state.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.state_metrics?.conflict_override_resolution_accuracy,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'tool_selection_accuracy',
      group: 'Tool & action metrics',
      label: 'Tool selection accuracy',
      definition: 'Turns selecting an acceptable action (direct, calculator, or document RAG).',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: true,
      extractCell: (sys) =>
        formatRatioCell(
          pickDualMetric(perSystem[sys]?.metrics?.tool_selection, denominatorView),
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'calculator_exact_accuracy',
      group: 'Tool & action metrics',
      label: 'Calculator exact accuracy',
      definition: 'Calculator turns matching expected numeric result within tolerance.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: true,
      extractCell: (sys) =>
        formatRatioCell(
          pickDualMetric(perSystem[sys]?.metrics?.calculator_exact, denominatorView),
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'retrieval_recall_over_labeled',
      group: 'Retrieval metrics',
      label: 'Retrieval recall (labeled targets)',
      definition: 'Proportion of labeled relevant memory/document targets retrieved.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.retrieval_recall_over_labeled,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'retrieval_precision_among_returned',
      group: 'Retrieval metrics',
      label: 'Retrieval precision (among returned)',
      definition: 'Relevant targets divided by total returned items across eligible retrieval turns.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.retrieval_precision_among_returned,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'retrieval_fixed_precision_at_k',
      group: 'Retrieval metrics',
      label: 'Retrieval precision@k (fixed k)',
      definition: 'Relevant targets divided by fixed k × eligible retrieval queries.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: false,
      extractCell: (sys) =>
        formatRatioCell(
          perSystem[sys]?.metrics?.retrieval_fixed_precision_at_k,
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'citation_id_provenance_validity',
      group: 'Citation provenance',
      label: 'Citation ID provenance validity',
      definition:
        'Cited source IDs belong to actually retrieved sources (does NOT establish factual support).',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: true,
      extractCell: (sys) =>
        formatRatioCell(
          pickDualMetric(perSystem[sys]?.metrics?.citation_id_validity, denominatorView),
          Boolean(perSystem[sys]),
        ),
    },
    {
      key: 'explicit_constraint_pass_rate',
      group: 'Explicit response constraints',
      label: 'Explicit constraint pass rate',
      definition: 'Deterministic checks for required/forbidden properties and abstention constraints.',
      unit: 'ratio (%)',
      aggregation: 'micro_turn_average',
      supportsDualDenominator: true,
      extractCell: (sys) =>
        formatRatioCell(
          pickDualMetric(perSystem[sys]?.metrics?.explicit_constraints, denominatorView),
          Boolean(perSystem[sys]),
        ),
    },
  ];

  const groups = Array.from(new Set(ratioRows.map((r) => r.group)));

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>System Comparison Matrix</CardTitle>
            <CardDescription className="mt-1">
              Server-authoritative aggregates (scorer{' '}
              <span className="font-mono text-foreground">{scorerVersion}</span>). No composite
              overall score is computed; baselines report <span className="font-mono">N/A</span>{' '}
              for internal state metrics.
            </CardDescription>
          </div>

          <div
            role="group"
            aria-label="Denominator view for dual-denominator metrics"
            className="flex flex-wrap items-center gap-1 rounded-xl border border-border bg-surface-subtle p-1 text-xs"
          >
            <button
              type="button"
              onClick={() => onDenominatorViewChange('all_eligible_attempted')}
              className={`rounded-lg px-2.5 py-1 font-medium aura-transition ${
                denominatorView === 'all_eligible_attempted'
                  ? 'bg-card text-foreground shadow-sm'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              All eligible attempted
            </button>
            <button
              type="button"
              onClick={() => onDenominatorViewChange('conditional_completed_only')}
              className={`rounded-lg px-2.5 py-1 font-medium aura-transition ${
                denominatorView === 'conditional_completed_only'
                  ? 'bg-card text-foreground shadow-sm'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              Completed only
            </button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
          <span>
            The denominator toggle applies only to dual-denominator metrics (tool selection,
            calculator, citation provenance, and explicit constraints). Execution coverage counts
            remain visible in the first section regardless of toggle.
          </span>
        </p>

        <div
          tabIndex={0}
          role="region"
          aria-label="System comparison matrix table"
          className="w-full overflow-x-auto rounded-xl border border-border focus:outline-none focus:ring-2 focus:ring-primary"
        >
          <table className="w-full min-w-[760px] border-collapse text-left text-xs">
            <caption className="sr-only">
              Comparison of AURA and baseline systems across coverage, state, tool, retrieval,
              citation, constraint, human-review, and efficiency metrics.
            </caption>
            <thead>
              <tr className="border-b border-border bg-surface-subtle text-muted-foreground">
                <th scope="col" className="px-3 py-2.5 font-semibold">
                  Metric &amp; definition
                </th>
                <th scope="col" className="px-3 py-2.5 font-semibold">
                  Unit / agg.
                </th>
                {displayCols.map((sys) => (
                  <th key={sys} scope="col" className="px-3 py-2.5 font-semibold">
                    <Badge variant={sys === 'aura' ? 'default' : 'secondary'}>
                      {SYSTEM_LABELS[sys]}
                    </Badge>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border bg-card">
              {/* Group 1: Execution coverage and completion */}
              <tr className="bg-surface-subtle/70">
                <th
                  colSpan={2 + displayCols.length}
                  scope="colgroup"
                  className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                >
                  Execution coverage and completion
                </th>
              </tr>
              <tr>
                <th scope="row" className="px-3 py-2.5 font-medium text-foreground">
                  Completed / scheduled turns
                  <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">
                    Completed, failed, blocked, and cancelled turn counts per system.
                  </p>
                </th>
                <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                  turns (count)
                </td>
                {displayCols.map((sys) => {
                  const cov = perSystem[sys]?.coverage;
                  if (!cov) {
                    return (
                      <td key={sys} className="px-3 py-2.5 text-[11px] italic text-muted-foreground">
                        Not run
                      </td>
                    );
                  }
                  const comp = cov.completed_turns ?? 0;
                  const sched = cov.scheduled_turns ?? 0;
                  const fail = cov.failed_turns ?? 0;
                  const blk = cov.blocked_turns ?? 0;
                  const canc = cov.cancelled_turns ?? 0;
                  return (
                    <td key={sys} className="px-3 py-2.5">
                      <span className="font-mono font-semibold text-foreground">
                        {comp}/{sched}
                      </span>
                      <p className="font-mono text-[11px] text-muted-foreground">
                        F:{fail} · B:{blk} · C:{canc}
                      </p>
                    </td>
                  );
                })}
              </tr>

              {/* Grouped Ratio Metrics */}
              {groups.map((grp) => (
                <>
                  <tr key={`grp-${grp}`} className="bg-surface-subtle/70">
                    <th
                      colSpan={2 + displayCols.length}
                      scope="colgroup"
                      className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                    >
                      {grp}
                    </th>
                  </tr>
                  {ratioRows
                    .filter((r) => r.group === grp)
                    .map((row) => (
                      <tr key={row.key} className="hover:bg-surface-subtle/40">
                        <th scope="row" className="px-3 py-2.5 font-medium text-foreground">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span>{row.label}</span>
                            {row.supportsDualDenominator && (
                              <Badge variant="outline" className="text-[10px]">
                                {denominatorView === 'conditional_completed_only'
                                  ? 'completed-only'
                                  : 'all-attempted'}
                              </Badge>
                            )}
                          </div>
                          <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">
                            {row.definition}
                          </p>
                        </th>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                          <div>{row.unit}</div>
                          <div className="text-[10px]">{row.aggregation}</div>
                        </td>
                        {displayCols.map((sys) => (
                          <td key={sys} className="px-3 py-2.5 align-top">
                            <MetricCellDisplay cell={row.extractCell(sys)} />
                          </td>
                        ))}
                      </tr>
                    ))}
                </>
              ))}

              {/* Human-reviewed answer quality */}
              <tr className="bg-surface-subtle/70">
                <th
                  colSpan={2 + displayCols.length}
                  scope="colgroup"
                  className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                >
                  Human-reviewed answer quality
                </th>
              </tr>
              <tr>
                <th scope="row" className="px-3 py-2.5 font-medium text-foreground">
                  Answer-quality &amp; factual-support rubric
                  <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">
                    Evaluates generated answers from this experiment via independent blinded human
                    rubric scoring (0–2 scale); sealing a dataset release never populates this
                    metric or marks generated answers reviewed. Unreviewed responses remain pending.
                  </p>
                </th>
                <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                  rubric 0–2 (reviewed only)
                </td>
                {displayCols.map((sys) => {
                  const rubric = perSystem[sys]?.metrics?.rubric_summary;
                  const hrSys = humanSummary?.per_system?.[sys];
                  if (!perSystem[sys]) {
                    return (
                      <td key={sys} className="px-3 py-2.5 text-[11px] italic text-muted-foreground">
                        Not run
                      </td>
                    );
                  }
                  const adjCount = hrSys?.adjudicated_count ?? rubric?.total_judgments ?? 0;
                  const eligCount = hrSys?.eligible_responses ?? rubric?.eligible_responses_denominator ?? 0;
                  const pendCount = hrSys?.pending_count ?? Math.max(0, eligCount - adjCount);
                  if (!rubric || adjCount === 0 || rubric.mean_score === undefined || rubric.mean_score === null) {
                    return (
                      <td key={sys} className="px-3 py-2.5">
                        <Badge variant="warning">Pending review</Badge>
                        {eligCount > 0 && (
                          <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                            0/{eligCount} reviewed
                          </p>
                        )}
                      </td>
                    );
                  }
                  const strictPct =
                    rubric.strict_correct_rate_scorable !== null &&
                    rubric.strict_correct_rate_scorable !== undefined
                      ? `${(rubric.strict_correct_rate_scorable * 100).toFixed(1)}%`
                      : 'N/A';
                  return (
                    <td key={sys} className="px-3 py-2.5">
                      <span className="font-mono font-semibold text-foreground">
                        {rubric.mean_score.toFixed(2)} / 2
                      </span>
                      <p className="font-mono text-[11px] text-muted-foreground">
                        strict {strictPct} · {adjCount}/{eligCount} adj ({pendCount} pending)
                      </p>
                      {containsSyntheticTest && (
                        <Badge variant="destructive" className="mt-0.5">
                          {reviewStatus === 'reviewed_adjudicated' ? 'TEST SYNTHETIC' : 'TEST PARTIAL'}
                        </Badge>
                      )}
                    </td>
                  );
                })}
              </tr>

              {/* Efficiency */}
              <tr className="bg-surface-subtle/70">
                <th
                  colSpan={2 + displayCols.length}
                  scope="colgroup"
                  className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                >
                  Efficiency (warm-up excluded)
                </th>
              </tr>
              <tr>
                <th scope="row" className="px-3 py-2.5 font-medium text-foreground">
                  Total tokens across runs
                  <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">
                    All LLM calls (extraction, planning, retries, tool loops, answer). Reports
                    subtotal if any run had incomplete telemetry.
                  </p>
                </th>
                <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                  tokens (sum)
                </td>
                {displayCols.map((sys) => {
                  const eff = perSystem[sys]?.metrics?.efficiency;
                  if (!eff) {
                    return (
                      <td key={sys} className="px-3 py-2.5 text-[11px] italic text-muted-foreground">
                        Not run
                      </td>
                    );
                  }
                  if (eff.total_tokens_exact !== null && eff.total_tokens_exact !== undefined) {
                    return (
                      <td key={sys} className="px-3 py-2.5">
                        <span className="font-mono font-semibold text-foreground">
                          {eff.total_tokens_exact.toLocaleString()}
                        </span>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          {eff.total_model_calls ?? 0} calls (repairs: {eff.repair_and_retry_calls ?? 0})
                        </p>
                      </td>
                    );
                  }
                  return (
                    <td key={sys} className="px-3 py-2.5">
                      <Badge variant="warning">Unknown</Badge>
                      <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                        Subtotal: {(eff.known_total_tokens_subtotal ?? 0).toLocaleString()} (
                        {eff.incomplete_telemetry_runs ?? 0} incomplete)
                      </p>
                    </td>
                  );
                })}
              </tr>
              <tr>
                <th scope="row" className="px-3 py-2.5 font-medium text-foreground">
                  Mean wall-clock latency
                  <p className="mt-0.5 text-[11px] font-normal text-muted-foreground">
                    Arithmetic mean of recorded monotonic turn durations (sample count shown).
                  </p>
                </th>
                <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground">
                  ms (mean)
                </td>
                {displayCols.map((sys) => {
                  const eff = perSystem[sys]?.metrics?.efficiency;
                  if (!eff) {
                    return (
                      <td key={sys} className="px-3 py-2.5 text-[11px] italic text-muted-foreground">
                        Not run
                      </td>
                    );
                  }
                  if (eff.wall_clock_ms_mean_known !== null && eff.wall_clock_ms_mean_known !== undefined) {
                    return (
                      <td key={sys} className="px-3 py-2.5">
                        <span className="font-mono font-semibold text-foreground">
                          {eff.wall_clock_ms_mean_known.toLocaleString()} ms
                        </span>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          n = {eff.total_runs ?? 0} runs
                        </p>
                      </td>
                    );
                  }
                  return (
                    <td key={sys} className="px-3 py-2.5">
                      <Badge variant="warning">Unknown</Badge>
                    </td>
                  );
                })}
              </tr>
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}
