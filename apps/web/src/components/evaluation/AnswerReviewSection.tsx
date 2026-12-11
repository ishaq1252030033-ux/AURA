import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileCheck2,
  Loader2,
  Scale,
  Upload,
} from 'lucide-react';
import { useState } from 'react';

import { ApiRequestError } from '@/api/client';
import {
  downloadAnswerReviewPacket,
  fetchAnswerReviewSummary,
  importAnswerReviewsJson,
  uploadAnswerReviewsFile,
  type AnswerReviewJudgmentSchema,
  type ExperimentDetailResponse,
} from '@/api/evaluation';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AccessibleDialog } from '@/components/ui/dialog';

interface AnswerReviewSectionProps {
  experiment: ExperimentDetailResponse;
  onReviewed: () => void;
}

interface DisagreementItem {
  opaque_response_id: string;
  response_content_sha256: string;
  case_id: string;
  turn_number: number;
  repetition: number;
  system_type: string;
  reviewer_1: {
    reviewer_id: string;
    verdict: string;
    notes?: string;
    preference_adhered?: boolean | null;
    factually_grounded?: boolean | null;
    correct_abstention?: boolean | null;
  };
  reviewer_2: {
    reviewer_id: string;
    verdict: string;
    notes?: string;
    preference_adhered?: boolean | null;
    factually_grounded?: boolean | null;
    correct_abstention?: boolean | null;
  };
}

interface JudgmentHistoryRow {
  id: string;
  opaque_response_id: string;
  case_id: string;
  turn_number: number;
  repetition: number;
  system_type: string;
  role: 'reviewer' | 'adjudicator';
  reviewer_id: string;
  revision: number;
  reviewed_at: string | null;
  verdict: string;
  notes: string;
  is_synthetic_test?: boolean;
}

function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function optionalBoolFromSelect(val: string): boolean | null {
  if (val === 'true') return true;
  if (val === 'false') return false;
  return null;
}

export function AnswerReviewSection({ experiment, onReviewed }: AnswerReviewSectionProps) {
  const queryClient = useQueryClient();
  const [downloading, setDownloading] = useState<'json' | 'csv' | 'mapping' | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [allowSyntheticImport, setAllowSyntheticImport] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const [adjudicating, setAdjudicating] = useState<DisagreementItem | null>(null);
  const [adjReviewerId, setAdjReviewerId] = useState('adjudicator-lead');
  const [adjVerdict, setAdjVerdict] = useState<
    'correct' | 'partially_correct' | 'incorrect' | 'unscorable'
  >('partially_correct');
  const [adjPrefAdhered, setAdjPrefAdhered] = useState<string>('na');
  const [adjFactGrounded, setAdjFactGrounded] = useState<string>('na');
  const [adjAbstention, setAdjAbstention] = useState<string>('na');
  const [adjNotes, setAdjNotes] = useState('');
  const [adjSynthetic, setAdjSynthetic] = useState(false);
  const [adjSubmitting, setAdjSubmitting] = useState(false);
  const [adjError, setAdjError] = useState<string | null>(null);

  const reviewQuery = useQuery({
    queryKey: ['eval-answer-reviews', experiment.id],
    queryFn: ({ signal }) => fetchAnswerReviewSummary(experiment.id, signal),
    enabled: Boolean(experiment.id),
    retry: false,
  });

  const summary = reviewQuery.data;
  const disagreements = (summary?.disagreements ?? []) as unknown as DisagreementItem[];
  const historyRows = (summary?.judgments_history ?? []) as unknown as JudgmentHistoryRow[];
  const manifestHash =
    typeof experiment.manifest?.config_hash === 'string'
      ? experiment.manifest.config_hash
      : experiment.config_hash;

  async function handleDownloadPacket(kind: 'json' | 'csv' | 'mapping') {
    setDownloading(kind);
    setActionError(null);
    setActionMessage(null);
    try {
      const { blob, filename } = await downloadAnswerReviewPacket(experiment.id, {
        format: kind === 'csv' ? 'csv' : 'json',
        includeOwnerMapping: kind === 'mapping',
      });
      triggerDownload(blob, filename);
      setActionMessage(`Downloaded ${filename}.`);
    } catch (err) {
      setActionError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Failed to export answer-review artifact.',
      );
    } finally {
      setDownloading(null);
    }
  }

  async function handleUploadFile() {
    if (!selectedFile || uploading) return;
    setUploading(true);
    setUploadProgress(0);
    setActionError(null);
    setActionMessage(null);
    try {
      const res = await uploadAnswerReviewsFile(
        experiment.id,
        selectedFile,
        allowSyntheticImport,
        setUploadProgress,
      );
      setActionMessage(
        `Imported ${res.imported_count} review entries (${res.skipped_duplicates} skipped duplicates). Status: ${res.rubric_review_status}.`,
      );
      setSelectedFile(null);
      await queryClient.invalidateQueries({ queryKey: ['eval-answer-reviews', experiment.id] });
      onReviewed();
    } catch (err) {
      setActionError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Answer-review import failed.',
      );
    } finally {
      setUploading(false);
    }
  }

  async function handleSubmitAdjudication(e: React.FormEvent) {
    e.preventDefault();
    if (!adjudicating || adjSubmitting) return;
    setAdjSubmitting(true);
    setAdjError(null);
    try {
      const item: AnswerReviewJudgmentSchema = {
        opaque_response_id: adjudicating.opaque_response_id,
        response_content_sha256: adjudicating.response_content_sha256,
        manifest_config_hash: manifestHash,
        rubric_version: summary?.rubric_version ?? 'answer-rubric-v1.0.0',
        role: 'adjudicator',
        reviewer_id: adjReviewerId.trim(),
        reviewed_at: new Date().toISOString(),
        revision: 1,
        verdict: adjVerdict,
        preference_adhered: optionalBoolFromSelect(adjPrefAdhered),
        factually_grounded: optionalBoolFromSelect(adjFactGrounded),
        correct_abstention: optionalBoolFromSelect(adjAbstention),
        notes: adjNotes.trim(),
        is_synthetic_test: adjSynthetic,
      };
      const res = await importAnswerReviewsJson(experiment.id, {
        judgments: [item],
        allow_synthetic_test: adjSynthetic,
      });
      setAdjudicating(null);
      setAdjNotes('');
      setActionMessage(
        `Recorded adjudication for ${adjudicating.opaque_response_id} (adjudicated ${res.adjudicated_count}, remaining disagreements ${res.disagreements_pending_adjudication_count}).`,
      );
      await queryClient.invalidateQueries({ queryKey: ['eval-answer-reviews', experiment.id] });
      onReviewed();
    } catch (err) {
      setAdjError(
        err instanceof ApiRequestError
          ? `${err.code}: ${err.message}`
          : 'Failed to submit adjudication.',
      );
    } finally {
      setAdjSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Scale className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Generated-Answer Human Review &amp; Adjudication</span>
            </CardTitle>
            <CardDescription className="mt-1">
              Experiment-level blinded human scoring of generated answers (distinct from candidate
              dataset release review). Unreviewed responses remain pending and are never coerced to
              0.
            </CardDescription>
          </div>
          {summary && (
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge
                variant={
                  summary.rubric_review_status === 'reviewed_adjudicated'
                    ? 'success'
                    : summary.rubric_review_status === 'disagreements_pending'
                      ? 'warning'
                      : 'outline'
                }
              >
                {summary.rubric_review_status}
              </Badge>
              {summary.contains_synthetic_test_labels && (
                <Badge variant="destructive">SYNTHETIC TEST JUDGMENTS</Badge>
              )}
            </div>
          )}
        </div>
      </CardHeader>

      <CardContent className="space-y-4 text-xs">
        <div className="rounded-xl border border-border bg-surface-subtle/60 px-3 py-2 text-[11px] text-muted-foreground">
          <strong className="text-foreground">System-label blinding:</strong> Exported packets omit{' '}
          <code>system_type</code> and shuffle response order per experiment, using{' '}
          <code>opaque_response_id</code> and <code>response_content_sha256</code> to detect stale
          judgments. Answer phrasing itself may still hint at system behavior.
        </div>

        {summary?.contains_synthetic_test_labels && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/10 p-3 text-foreground"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <div>
              <p className="font-semibold">Synthetic test judgments detected</p>
              <p className="text-[11px] text-muted-foreground">
                This experiment includes judgments flagged <code>is_synthetic_test=true</code> for
                verification. Do not cite these scores as human research results.
              </p>
            </div>
          </div>
        )}

        {reviewQuery.isLoading ? (
          <div className="flex items-center gap-2 py-3 text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
            <span>Loading answer-review coverage…</span>
          </div>
        ) : reviewQuery.error ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>
              {reviewQuery.error instanceof Error
                ? reviewQuery.error.message
                : 'Unable to load answer review status.'}
            </span>
          </div>
        ) : (
          summary && (
            <>
              {/* Coverage Metrics */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Eligible responses</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.eligible_responses}
                  </p>
                </div>
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Dual reviewed</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.dual_reviewed_count}
                  </p>
                </div>
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Agreements</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.agreement_count}
                  </p>
                </div>
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Disagreements</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.disagreement_count} ({summary.disagreements_pending_adjudication_count}{' '}
                    open)
                  </p>
                </div>
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Adjudicated</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.adjudicated_count}
                  </p>
                </div>
                <div className="rounded-xl border border-border bg-surface-subtle/50 p-2.5">
                  <p className="text-[11px] text-muted-foreground">Pending</p>
                  <p className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {summary.pending_count}
                  </p>
                </div>
              </div>

              {/* Export & Import Controls */}
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-2 rounded-xl border border-border bg-surface-subtle/40 p-3">
                  <p className="font-medium text-foreground">Export blinded packet &amp; template</p>
                  <p className="text-[11px] text-muted-foreground">
                    Provide blinded packet + blank CSV to two independent reviewers; keep owner
                    system mapping separate.
                  </p>
                  <div className="flex flex-wrap gap-2 pt-1">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() => void handleDownloadPacket('json')}
                      disabled={Boolean(downloading)}
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Blinded packet (JSON)</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() => void handleDownloadPacket('csv')}
                      disabled={Boolean(downloading)}
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Blank template (CSV)</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void handleDownloadPacket('mapping')}
                      disabled={Boolean(downloading)}
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Owner mapping (JSON)</span>
                    </Button>
                  </div>
                </div>

                <div className="space-y-2 rounded-xl border border-border bg-surface-subtle/40 p-3">
                  <label htmlFor="answer-review-file" className="block font-medium text-foreground">
                    Import completed judgments (.csv, .json, .jsonl)
                  </label>
                  <input
                    id="answer-review-file"
                    type="file"
                    accept=".csv,.json,.jsonl"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                    className="block w-full text-xs text-muted-foreground file:mr-2 file:rounded-lg file:border file:border-border file:bg-card file:px-2.5 file:py-1 file:text-xs file:font-medium file:text-foreground"
                  />
                  <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={allowSyntheticImport}
                      onChange={(e) => setAllowSyntheticImport(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-border"
                    />
                    <span>Allow synthetic test judgments (automated QA verification only)</span>
                  </label>
                  <div className="flex items-center gap-2 pt-1">
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => void handleUploadFile()}
                      disabled={!selectedFile || uploading}
                    >
                      {uploading ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      <span>
                        {uploading ? `Uploading (${uploadProgress}%)` : 'Import judgments'}
                      </span>
                    </Button>
                  </div>
                </div>
              </div>

              {actionError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-foreground"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
                  <span>{actionError}</span>
                </div>
              )}

              {actionMessage && (
                <div
                  role="status"
                  className="flex items-start gap-2 rounded-xl border border-primary/30 bg-primary/5 p-3 text-foreground"
                >
                  <CheckCircle2
                    className="mt-0.5 h-4 w-4 shrink-0 text-primary"
                    aria-hidden="true"
                  />
                  <span>{actionMessage}</span>
                </div>
              )}

              {/* Open Disagreements Queue */}
              {disagreements.length > 0 && (
                <div className="space-y-2">
                  <h3 className="font-semibold text-foreground">
                    Disagreements requiring independent adjudication ({disagreements.length})
                  </h3>
                  <div className="space-y-2">
                    {disagreements.map((dis) => (
                      <div
                        key={dis.opaque_response_id}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning-border bg-warning-soft/50 p-3"
                      >
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                            <span className="font-semibold text-foreground">
                              {dis.opaque_response_id}
                            </span>
                            <span className="text-muted-foreground">
                              {dis.case_id} · turn {dis.turn_number} · rep {dis.repetition}
                            </span>
                          </div>
                          <div className="flex flex-wrap gap-3 text-[11px] text-muted-foreground">
                            <span>
                              Reviewer 1 (<span className="text-foreground">{dis.reviewer_1.reviewer_id}</span>
                              ): <strong className="text-foreground">{dis.reviewer_1.verdict}</strong>
                            </span>
                            <span>
                              Reviewer 2 (<span className="text-foreground">{dis.reviewer_2.reviewer_id}</span>
                              ): <strong className="text-foreground">{dis.reviewer_2.verdict}</strong>
                            </span>
                          </div>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setAdjudicating(dis);
                            setAdjError(null);
                            setAdjSynthetic(allowSyntheticImport);
                          }}
                        >
                          <FileCheck2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Adjudicate</span>
                        </Button>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Revision History */}
              {historyRows.length > 0 && (
                <details className="rounded-xl border border-border bg-surface-subtle/30 px-3 py-2">
                  <summary className="cursor-pointer font-medium text-foreground">
                    Individual reviewer &amp; adjudicator revisions ({historyRows.length})
                  </summary>
                  <div className="mt-2 max-h-64 overflow-y-auto overflow-x-auto">
                    <table className="w-full border-collapse text-left text-[11px]">
                      <thead>
                        <tr className="border-b border-border text-muted-foreground">
                          <th className="px-2 py-1">Opaque ID</th>
                          <th className="px-2 py-1">Role</th>
                          <th className="px-2 py-1">Reviewer ID</th>
                          <th className="px-2 py-1">Rev</th>
                          <th className="px-2 py-1">Verdict</th>
                          <th className="px-2 py-1">Notes (plain text)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {historyRows.map((row) => (
                          <tr key={row.id}>
                            <td className="px-2 py-1 font-mono">{row.opaque_response_id}</td>
                            <td className="px-2 py-1">{row.role}</td>
                            <td className="px-2 py-1 font-mono">{row.reviewer_id}</td>
                            <td className="px-2 py-1 font-mono">{row.revision}</td>
                            <td className="px-2 py-1 font-semibold">
                              {row.verdict}
                              {row.is_synthetic_test ? ' [SYNTHETIC TEST]' : ''}
                            </td>
                            <td className="max-w-xs break-words px-2 py-1 text-muted-foreground">
                              {row.notes}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              )}
            </>
          )
        )}
      </CardContent>

      {/* Adjudication Dialog */}
      <AccessibleDialog
        open={Boolean(adjudicating)}
        onClose={() => setAdjudicating(null)}
        title="Adjudicate Answer-Review Disagreement"
        description={
          adjudicating
            ? `Record an independent adjudication decision for ${adjudicating.opaque_response_id} (${adjudicating.case_id} turn ${adjudicating.turn_number}).`
            : undefined
        }
      >
        {adjudicating && (
          <form onSubmit={(e) => void handleSubmitAdjudication(e)} className="space-y-3 text-xs">
            <div className="rounded-xl border border-border bg-surface-subtle p-2.5 text-[11px]">
              <p>
                <strong>Reviewer 1 ({adjudicating.reviewer_1.reviewer_id}):</strong>{' '}
                {adjudicating.reviewer_1.verdict}
                {adjudicating.reviewer_1.notes ? ` — ${adjudicating.reviewer_1.notes}` : ''}
              </p>
              <p className="mt-1">
                <strong>Reviewer 2 ({adjudicating.reviewer_2.reviewer_id}):</strong>{' '}
                {adjudicating.reviewer_2.verdict}
                {adjudicating.reviewer_2.notes ? ` — ${adjudicating.reviewer_2.notes}` : ''}
              </p>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor="adj-reviewer-id" className="font-medium text-foreground">
                  Independent adjudicator ID
                </label>
                <input
                  id="adj-reviewer-id"
                  type="text"
                  required
                  value={adjReviewerId}
                  onChange={(e) => setAdjReviewerId(e.target.value)}
                  className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs text-foreground"
                />
              </div>

              <div className="space-y-1">
                <label htmlFor="adj-verdict" className="font-medium text-foreground">
                  Adjudicated verdict
                </label>
                <select
                  id="adj-verdict"
                  value={adjVerdict}
                  onChange={(e) =>
                    setAdjVerdict(
                      e.target.value as
                        | 'correct'
                        | 'partially_correct'
                        | 'incorrect'
                        | 'unscorable',
                    )
                  }
                  className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-3 text-xs text-foreground"
                >
                  <option value="correct">correct (2)</option>
                  <option value="partially_correct">partially_correct (1)</option>
                  <option value="incorrect">incorrect (0)</option>
                  <option value="unscorable">unscorable</option>
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="space-y-1">
                <label htmlFor="adj-pref" className="font-medium text-foreground">
                  Preference adhered
                </label>
                <select
                  id="adj-pref"
                  value={adjPrefAdhered}
                  onChange={(e) => setAdjPrefAdhered(e.target.value)}
                  className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-2 text-xs text-foreground"
                >
                  <option value="na">N/A</option>
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              </div>
              <div className="space-y-1">
                <label htmlFor="adj-fact" className="font-medium text-foreground">
                  Factually grounded
                </label>
                <select
                  id="adj-fact"
                  value={adjFactGrounded}
                  onChange={(e) => setAdjFactGrounded(e.target.value)}
                  className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-2 text-xs text-foreground"
                >
                  <option value="na">N/A</option>
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              </div>
              <div className="space-y-1">
                <label htmlFor="adj-abst" className="font-medium text-foreground">
                  Correct abstention
                </label>
                <select
                  id="adj-abst"
                  value={adjAbstention}
                  onChange={(e) => setAdjAbstention(e.target.value)}
                  className="h-9 w-full rounded-xl border border-border bg-surface-subtle px-2 text-xs text-foreground"
                >
                  <option value="na">N/A</option>
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              </div>
            </div>

            <div className="space-y-1">
              <label htmlFor="adj-notes" className="font-medium text-foreground">
                Adjudication rationale (plain text)
              </label>
              <textarea
                id="adj-notes"
                rows={3}
                value={adjNotes}
                onChange={(e) => setAdjNotes(e.target.value)}
                placeholder="Explain resolution relative to grading rubric..."
                className="w-full rounded-xl border border-border bg-surface-subtle p-2.5 text-xs text-foreground"
              />
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                checked={adjSynthetic}
                onChange={(e) => setAdjSynthetic(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-border"
              />
              <span>Flag as synthetic test adjudication (QA verification only)</span>
            </label>

            {adjError && (
              <div
                role="alert"
                className="rounded-xl border border-danger/30 bg-danger/10 p-2.5 text-foreground"
              >
                {adjError}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="outline" onClick={() => setAdjudicating(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={adjSubmitting}>
                {adjSubmitting && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
                <span>Submit adjudication</span>
              </Button>
            </div>
          </form>
        )}
      </AccessibleDialog>
    </Card>
  );
}
