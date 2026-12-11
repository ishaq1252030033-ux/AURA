import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileText,
  Loader2,
  Search,
} from 'lucide-react';
import { useState } from 'react';

import {
  fetchCaseRunDetail,
  fetchEvaluationSource,
  fetchExperimentResults,
  type CaseRunItem,
  type ExperimentDetailResponse,
  type ExperimentResultsFilter,
  type SystemType,
} from '@/api/evaluation';
import { SYSTEM_ORDER } from '@/components/evaluation/evaluationUtils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AccessibleDialog } from '@/components/ui/dialog';

function EvaluationSourceViewerDialog({
  userId,
  experimentId,
  caseRunId,
  sourceId,
  onClose,
}: {
  userId: string;
  experimentId: string;
  caseRunId: string | null;
  sourceId: string | null;
  onClose: () => void;
}) {
  const open = Boolean(caseRunId && sourceId);
  const sourceQuery = useQuery({
    queryKey: ['eval-source', userId, experimentId, caseRunId, sourceId],
    queryFn: ({ signal }) => fetchEvaluationSource(experimentId, caseRunId!, sourceId!, signal),
    enabled: open,
    retry: false,
  });

  const data = sourceQuery.data;

  return (
    <AccessibleDialog
      open={open}
      onClose={onClose}
      title={data ? data.document_title : 'Evaluation Source Passage'}
      description={
        sourceId
          ? `Authorized inspection for experiment source ${sourceId}`
          : 'Inspect evaluation-scoped retrieved passage.'
      }
      className="max-w-2xl"
    >
      {sourceQuery.isLoading && (
        <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
          <span>Loading isolated evaluation source passage…</span>
        </div>
      )}

      {sourceQuery.error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-semibold">Source no longer available.</p>
            <p className="text-muted-foreground">
              {sourceQuery.error instanceof Error
                ? sourceQuery.error.message
                : 'The source passage was removed or is not authorized for this case run.'}
            </p>
          </div>
        </div>
      )}

      {data && (
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="primarySoft" className="font-mono">
              {data.source_id}
            </Badge>
            {data.page_number !== null && data.page_number !== undefined && (
              <Badge variant="outline">
                Physical page {data.page_number}
                {data.printed_page_label && data.printed_page_label !== String(data.page_number)
                  ? ` (printed: ${data.printed_page_label})`
                  : ''}
              </Badge>
            )}
            {data.section_title && <Badge variant="secondary">{data.section_title}</Badge>}
            {data.line_start !== null &&
              data.line_start !== undefined &&
              data.line_end !== null &&
              data.line_end !== undefined && (
                <Badge variant="outline" className="font-mono">
                  lines {data.line_start}–{data.line_end}
                </Badge>
              )}
            {data.token_count !== null && data.token_count !== undefined && (
              <Badge variant="outline" className="font-mono">
                {data.token_count} tokens
              </Badge>
            )}
          </div>
          <p className="rounded-lg border border-border bg-surface-subtle/60 px-3 py-2 text-[11px] text-muted-foreground">
            {data.page_numbering_note}
          </p>
          <div className="space-y-1">
            <p className="font-semibold text-foreground flex items-center gap-1.5">
              <FileText className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>Retrieved passage</span>
            </p>
            <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-xl border border-border bg-surface-subtle p-3 font-sans text-xs leading-relaxed text-foreground">
              {data.chunk_text}
            </pre>
          </div>
        </div>
      )}
    </AccessibleDialog>
  );
}

interface CaseTurnInspectorSectionProps {
  userId: string;
  experiment: ExperimentDetailResponse;
  systemFilter: SystemType | 'all';
  onSystemFilterChange: (sys: SystemType | 'all') => void;
}

export function CaseTurnInspectorSection({
  userId,
  experiment,
  systemFilter,
  onSystemFilterChange,
}: CaseTurnInspectorSectionProps) {
  const [categoryFilter, setCategoryFilter] = useState('');
  const [caseIdFilter, setCaseIdFilter] = useState('');
  const [repFilter, setRepFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [metricFailureFilter, setMetricFailureFilter] = useState<string>('all');
  const [offset, setOffset] = useState(0);
  const limit = 15;

  const [selectedCaseRunId, setSelectedCaseRunId] = useState<string | null>(null);
  const [sourceTarget, setSourceTarget] = useState<{ caseRunId: string; sourceId: string } | null>(
    null,
  );

  const apiFilters: ExperimentResultsFilter = {
    system_type: systemFilter === 'all' ? undefined : systemFilter,
    category: categoryFilter.trim() || undefined,
    case_id: caseIdFilter.trim() || undefined,
    repetition: repFilter === 'all' ? undefined : Number(repFilter),
    status:
      statusFilter === 'all'
        ? undefined
        : (statusFilter as ExperimentResultsFilter['status']),
    metric_failure:
      metricFailureFilter === 'all'
        ? undefined
        : (metricFailureFilter as ExperimentResultsFilter['metric_failure']),
    offset,
    limit,
  };

  const resultsQuery = useQuery({
    queryKey: ['eval-results', userId, experiment.id, apiFilters],
    queryFn: ({ signal }) => fetchExperimentResults(experiment.id, apiFilters, signal),
    enabled: Boolean(userId && experiment.id),
  });

  const detailQuery = useQuery({
    queryKey: ['eval-caserun-detail', userId, experiment.id, selectedCaseRunId],
    queryFn: ({ signal }) => fetchCaseRunDetail(experiment.id, selectedCaseRunId!, signal),
    enabled: Boolean(userId && experiment.id && selectedCaseRunId),
    retry: false,
  });

  const items = resultsQuery.data?.items ?? [];
  const total = resultsQuery.data?.total ?? 0;

  const detail = detailQuery.data;
  const crResults = (detail?.case_run.results ?? {}) as Record<string, unknown>;
  const obs = (crResults.observed_turn_run ?? {}) as Record<string, unknown>;
  const plan = (crResults.plan_record ?? {}) as Record<string, unknown>;
  const snap = (crResults.effective_state_snapshot ?? {}) as Record<string, unknown>;
  const turnMetrics = (crResults.turn_metrics ?? {}) as Record<string, unknown>;
  const annotations = (detail?.evaluation_annotations ?? null) as Record<string, unknown> | null;

  const retrievedIds = Array.isArray(obs.retrieved_source_ids)
    ? (obs.retrieved_source_ids as string[])
    : [];
  const citedIds = Array.isArray(obs.cited_source_ids) ? (obs.cited_source_ids as string[]) : [];

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2">
          <Search className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Case &amp; Turn Inspector</span>
        </CardTitle>
        <CardDescription>
          Filter and inspect persisted turn executions, historical state snapshots, tool outcomes,
          cited sources, and evaluator annotations.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4 text-xs">
        {/* Filters */}
        <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <select
            aria-label="Filter by system"
            value={systemFilter}
            onChange={(e) => {
              onSystemFilterChange(e.target.value as SystemType | 'all');
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2 text-xs text-foreground"
          >
            <option value="all">All systems</option>
            {SYSTEM_ORDER.map((s) => (
              <option key={s} value={s}>
                {s.toUpperCase()}
              </option>
            ))}
          </select>

          <input
            type="text"
            aria-label="Filter by category"
            placeholder="Category (exact)"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2.5 text-xs text-foreground"
          />

          <input
            type="text"
            aria-label="Filter by case ID"
            placeholder="Case ID (exact)"
            value={caseIdFilter}
            onChange={(e) => {
              setCaseIdFilter(e.target.value);
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2.5 text-xs text-foreground"
          />

          <select
            aria-label="Filter by repetition"
            value={repFilter}
            onChange={(e) => {
              setRepFilter(e.target.value);
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2 text-xs text-foreground"
          >
            <option value="all">All reps</option>
            {Array.from({ length: experiment.repetitions }, (_, i) => i + 1).map((r) => (
              <option key={r} value={String(r)}>
                Rep {r}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by execution outcome"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2 text-xs text-foreground"
          >
            <option value="all">All outcomes</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
            <option value="blocked">Blocked</option>
            <option value="cancelled">Cancelled</option>
            <option value="pending">Pending</option>
          </select>

          <select
            aria-label="Filter by metric failure"
            value={metricFailureFilter}
            onChange={(e) => {
              setMetricFailureFilter(e.target.value);
              setOffset(0);
            }}
            className="h-8 rounded-lg border border-border bg-surface-subtle px-2 text-xs text-foreground"
          >
            <option value="all">All metric outcomes</option>
            <option value="any_failure">Any metric failure</option>
            <option value="state_mismatch">State mismatch</option>
            <option value="tool_mismatch">Tool mismatch</option>
            <option value="calculator_mismatch">Calculator mismatch</option>
            <option value="citation_invalid">Citation invalid</option>
            <option value="explicit_constraint_failed">Constraint failed</option>
          </select>
        </div>

        {/* Turn Table */}
        {resultsQuery.isLoading ? (
          <div className="flex items-center justify-center gap-2 py-8 text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
            <span>Loading turn results…</span>
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-xl border border-border bg-surface-subtle/50 p-6 text-center text-muted-foreground">
            No case turns match the selected filters.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full min-w-[680px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-border bg-surface-subtle text-muted-foreground">
                  <th scope="col" className="px-3 py-2 font-semibold">
                    System
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Case &amp; turn
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Category
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Outcome
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Action / RAG
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    Inspect
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border bg-card">
                {items.map((row: CaseRunItem) => {
                  const rowObs = ((row.results ?? {}).observed_turn_run ?? {}) as Record<
                    string,
                    unknown
                  >;
                  return (
                    <tr key={row.id} className="hover:bg-surface-subtle/40">
                      <td className="px-3 py-2">
                        <Badge variant={row.system_type === 'aura' ? 'default' : 'secondary'}>
                          {row.system_type.toUpperCase()}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 font-mono">
                        {row.case_id} · r{row.repetition} · t{row.turn_number}
                      </td>
                      <td className="px-3 py-2 text-muted-foreground">
                        {row.primary_category ?? '—'}
                      </td>
                      <td className="px-3 py-2">
                        <Badge
                          variant={
                            row.status === 'completed'
                              ? 'success'
                              : row.status === 'failed'
                                ? 'destructive'
                                : row.status === 'blocked'
                                  ? 'warning'
                                  : 'outline'
                          }
                        >
                          {row.status}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-muted-foreground">
                        {String(rowObs.selected_action ?? '—')}
                        {rowObs.rag_outcome ? ` (${String(rowObs.rag_outcome)})` : ''}
                      </td>
                      <td className="px-3 py-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => setSelectedCaseRunId(row.id)}
                        >
                          Inspect turn
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>
            Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + limit, total)} of {total} turns
          </span>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={offset === 0}
              onClick={() => setOffset((o) => Math.max(0, o - limit))}
            >
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Previous</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={offset + limit >= total}
              onClick={() => setOffset((o) => o + limit)}
            >
              <span>Next</span>
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        </div>
      </CardContent>

      {/* Rich CaseRun Turn Inspection Dialog */}
      <AccessibleDialog
        open={Boolean(selectedCaseRunId)}
        onClose={() => setSelectedCaseRunId(null)}
        title={
          detail
            ? `${detail.case_run.system_type.toUpperCase()} · ${detail.case_run.case_id} · Turn ${detail.case_run.turn_number}`
            : 'Turn Inspection'
        }
        description="Historical run snapshot, expected evaluation annotations, decision record, and cited sources."
        className="max-w-4xl"
      >
        {detailQuery.isLoading && (
          <div className="flex items-center justify-center gap-2 py-10 text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
            <span>Loading turn inspection details…</span>
          </div>
        )}

        {detailQuery.error && (
          <div
            role="alert"
            className="rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
          >
            {detailQuery.error instanceof Error
              ? detailQuery.error.message
              : 'Unable to load turn details.'}
          </div>
        )}

        {detail && (
          <div className="space-y-4 text-xs">
            {/* Messages & Truncation */}
            <div className="grid gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-border bg-surface-subtle/50 p-3 space-y-1">
                <p className="font-semibold text-foreground">User message</p>
                <p className="whitespace-pre-wrap text-foreground leading-relaxed">
                  {detail.user_message_text ?? '(Unavailable)'}
                </p>
              </div>
              <div className="rounded-xl border border-border bg-surface-subtle/50 p-3 space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <p className="font-semibold text-foreground">Actual assistant response</p>
                  <div className="flex items-center gap-1">
                    <Badge
                      variant={
                        detail.case_run.status === 'completed'
                          ? 'success'
                          : detail.case_run.status === 'failed'
                            ? 'destructive'
                            : 'warning'
                      }
                    >
                      {detail.case_run.status}
                    </Badge>
                    {detail.is_truncated && (
                      <Badge variant="warning">
                        Truncated ({detail.truncation_reason ?? 'output_limit'})
                      </Badge>
                    )}
                  </div>
                </div>
                <p className="whitespace-pre-wrap text-foreground leading-relaxed">
                  {detail.assistant_message_text ??
                    (detail.case_run.error_message
                      ? `Error: ${detail.case_run.error_message}`
                      : '(No assistant response persisted)')}
                </p>
              </div>
            </div>

            {/* Side-by-side Expected Annotations vs Observed Snapshot */}
            <div className="grid gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-border bg-surface-subtle/40 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <p className="font-semibold text-foreground">Evaluation Annotations</p>
                  <Badge variant="outline">Evaluator-only · never sent to model</Badge>
                </div>
                {annotations ? (
                  <div className="space-y-1.5 text-[11px]">
                    <p>
                      <span className="text-muted-foreground">Setup actions:</span>{' '}
                      <span className="font-mono text-foreground">
                        {JSON.stringify(annotations.setup_actions ?? [])}
                      </span>
                    </p>
                    <p>
                      <span className="text-muted-foreground">Expected outcome / tools:</span>{' '}
                      <span className="font-mono text-foreground">
                        {String(annotations.expected_state_outcome ?? '—')} ·{' '}
                        {Array.isArray(annotations.allowed_tools)
                          ? annotations.allowed_tools.join(', ')
                          : '—'}
                      </span>
                    </p>
                    <p>
                      <span className="text-muted-foreground">Answerability:</span>{' '}
                      <span className="font-mono text-foreground">
                        {String(annotations.answerability ?? '—')}
                      </span>
                    </p>
                    <pre className="max-h-32 overflow-auto rounded-lg border border-border bg-card p-2 font-mono text-[11px]">
                      {JSON.stringify(annotations.expected_effective_state ?? {}, null, 2)}
                    </pre>
                  </div>
                ) : (
                  <p className="text-muted-foreground">Annotations unavailable for this split.</p>
                )}
              </div>

              <div className="rounded-xl border border-border bg-surface-subtle/40 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <p className="font-semibold text-foreground">
                    Historical Effective State Snapshot
                  </p>
                  <Badge variant="outline">Captured at run time (immutable)</Badge>
                </div>
                {detail.case_run.system_type === 'aura' ? (
                  <pre className="max-h-40 overflow-auto rounded-lg border border-border bg-card p-2 font-mono text-[11px]">
                    {JSON.stringify(snap.fields ?? obs.effective_state ?? {}, null, 2)}
                  </pre>
                ) : (
                  <p className="text-muted-foreground">
                    N/A: {detail.case_run.system_type.toUpperCase()} has no structured user state.
                  </p>
                )}
              </div>
            </div>

            {/* Application Decision Record & Tool Result */}
            <div className="grid gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-border bg-surface-subtle/40 p-3 space-y-1.5">
                <p className="font-semibold text-foreground">
                  Application Decision Record (stored validated plan)
                </p>
                <div className="space-y-1 text-[11px]">
                  <p>
                    <span className="text-muted-foreground">Selected action:</span>{' '}
                    <span className="font-mono font-semibold text-foreground">
                      {String(obs.selected_action ?? plan.selected_action ?? '—')}
                    </span>
                  </p>
                  <p className="min-w-0">
                    <span className="text-muted-foreground">Response style:</span>{' '}
                    <span className="break-all font-mono text-foreground">
                      {typeof plan.response_style === 'object' && plan.response_style !== null
                        ? JSON.stringify(plan.response_style)
                        : String(plan.response_style ?? '—')}
                    </span>
                  </p>
                  {obs.calculator_value !== null && obs.calculator_value !== undefined && (
                    <p>
                      <span className="text-muted-foreground">Calculator value:</span>{' '}
                      <span className="font-mono font-semibold text-foreground">
                        {String(obs.calculator_value)}
                      </span>
                    </p>
                  )}
                  {Array.isArray(plan.decision_reasons) && plan.decision_reasons.length > 0 && (
                    <ul className="list-disc pl-4 text-muted-foreground">
                      {(plan.decision_reasons as string[]).map((r, idx) => (
                        <li key={idx}>{r}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {/* Cited Sources & Unanswerable Distinction */}
              <div className="rounded-xl border border-border bg-surface-subtle/40 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <p className="font-semibold text-foreground">
                    Cited sources &amp; retrieved evidence
                  </p>
                  <Badge variant="outline">ID provenance only — check support</Badge>
                </div>

                {annotations?.answerability === 'unanswerable' && (
                  <div className="rounded-lg border border-warning-border bg-warning-soft p-2 text-[11px] space-y-1">
                    <p className="font-semibold text-foreground">
                      Unanswerable question — separate checks:
                    </p>
                    <p>
                      RAG outcome: <span className="font-mono">{String(obs.rag_outcome ?? '—')}</span>{' '}
                      · Model sufficient_evidence:{' '}
                      <span className="font-mono">
                        {String(obs.sufficient_evidence ?? 'not_reported')}
                      </span>
                    </p>
                    <p>
                      Factual-support judgment:{' '}
                      <Badge variant="warning">Pending human factual-support judgment</Badge>
                    </p>
                  </div>
                )}

                {citedIds.length === 0 && retrievedIds.length === 0 ? (
                  <p className="text-muted-foreground">No document sources retrieved or cited.</p>
                ) : (
                  <div className="space-y-1.5">
                    {citedIds.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] text-muted-foreground">Cited:</span>
                        {citedIds.map((sid) => (
                          <button
                            key={sid}
                            type="button"
                            onClick={() =>
                              setSourceTarget({ caseRunId: detail.case_run.id, sourceId: sid })
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-primary/40 bg-primary/10 px-2 py-0.5 font-mono text-[11px] text-foreground hover:bg-primary/20"
                          >
                            <span>{sid}</span>
                            <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          </button>
                        ))}
                      </div>
                    )}
                    {retrievedIds.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] text-muted-foreground">Retrieved:</span>
                        {retrievedIds.map((sid) => (
                          <button
                            key={sid}
                            type="button"
                            onClick={() =>
                              setSourceTarget({ caseRunId: detail.case_run.id, sourceId: sid })
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2 py-0.5 font-mono text-[11px] text-muted-foreground hover:text-foreground"
                          >
                            <span>{sid}</span>
                            <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* Turn Metrics & ModelCalls Telemetry */}
            <div className="space-y-2">
              <p className="font-semibold text-foreground">Per-stage ModelCall telemetry</p>
              {(detail.model_calls ?? []).length === 0 ? (
                <p className="text-muted-foreground">No ModelCall records for this turn.</p>
              ) : (
                <div className="overflow-x-auto rounded-xl border border-border">
                  <table className="w-full min-w-[540px] border-collapse text-left text-[11px]">
                    <thead>
                      <tr className="border-b border-border bg-surface-subtle text-muted-foreground">
                        <th className="px-2.5 py-1.5">Purpose</th>
                        <th className="px-2.5 py-1.5">Attempt</th>
                        <th className="px-2.5 py-1.5">Status</th>
                        <th className="px-2.5 py-1.5">Done reason</th>
                        <th className="px-2.5 py-1.5">Tokens (P/C/T)</th>
                        <th className="px-2.5 py-1.5">Duration</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border bg-card font-mono">
                      {(detail.model_calls ?? []).map((mc) => (
                        <tr key={mc.id}>
                          <td className="px-2.5 py-1.5">{mc.purpose}</td>
                          <td className="px-2.5 py-1.5">{mc.attempt_number}</td>
                          <td className="px-2.5 py-1.5">{mc.status}</td>
                          <td className="px-2.5 py-1.5">{mc.done_reason ?? '—'}</td>
                          <td className="px-2.5 py-1.5">
                            {mc.accounting_complete
                              ? `${mc.prompt_tokens ?? '?'}/${mc.completion_tokens ?? '?'}/${mc.total_tokens ?? '?'}`
                              : `Incomplete (${mc.total_tokens ?? '?'})`}
                          </td>
                          <td className="px-2.5 py-1.5">
                            {mc.duration_ms !== null && mc.duration_ms !== undefined
                              ? `${mc.duration_ms} ms`
                              : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <details className="rounded-xl border border-border bg-surface-subtle/30 p-2.5">
              <summary className="cursor-pointer font-semibold text-foreground">
                Turn metric breakdown (numerator / denominator / reason)
              </summary>
              <pre className="mt-2 max-h-48 overflow-auto rounded-lg border border-border bg-card p-2 font-mono text-[11px]">
                {JSON.stringify(turnMetrics, null, 2)}
              </pre>
            </details>
          </div>
        )}
      </AccessibleDialog>

      <EvaluationSourceViewerDialog
        userId={userId}
        experimentId={experiment.id}
        caseRunId={sourceTarget?.caseRunId ?? null}
        sourceId={sourceTarget?.sourceId ?? null}
        onClose={() => setSourceTarget(null)}
      />
    </Card>
  );
}
