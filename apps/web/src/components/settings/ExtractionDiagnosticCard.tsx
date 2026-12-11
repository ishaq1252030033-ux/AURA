import { useMutation, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, CheckCircle2, Eye, Play, Sparkles } from 'lucide-react';
import { useState } from 'react';

import { ApiRequestError } from '@/api/client';
import {
  applyExtractionDiagnostic,
  previewExtractionDiagnostic,
  type DiagnosticExtractionResponseApi,
} from '@/api/extraction';
import { STATE_FIELD_LABELS } from '@/api/state';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export function ExtractionDiagnosticCard() {
  const queryClient = useQueryClient();
  const [messageText, setMessageText] = useState('');
  const [hasPriorTurn, setHasPriorTurn] = useState(false);
  const [result, setResult] = useState<DiagnosticExtractionResponseApi | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const previewMutation = useMutation({
    mutationFn: () =>
      previewExtractionDiagnostic({
        message_text: messageText.trim(),
        has_prior_assistant_turn: hasPriorTurn ? true : null,
      }),
    onSuccess: async (data) => {
      setErrorMessage(null);
      setResult(data);
      await queryClient.invalidateQueries({ queryKey: ['models-status'] });
    },
    onError: (err) => {
      setErrorMessage(
        err instanceof ApiRequestError ? err.message : 'Unable to preview extraction.',
      );
    },
  });

  const applyMutation = useMutation({
    mutationFn: () => {
      const idemKey =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? `diag-apply-${crypto.randomUUID()}`
          : `diag-apply-${Date.now()}`;
      return applyExtractionDiagnostic(
        {
          message_text: messageText.trim(),
          has_prior_assistant_turn: hasPriorTurn ? true : null,
        },
        idemKey,
      );
    },
    onSuccess: async (data) => {
      setErrorMessage(null);
      setResult(data);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['state-overview'] }),
        queryClient.invalidateQueries({ queryKey: ['state-events'] }),
        queryClient.invalidateQueries({ queryKey: ['aura-conversations'] }),
        queryClient.invalidateQueries({ queryKey: ['models-status'] }),
      ]);
    },
    onError: (err) => {
      setErrorMessage(
        err instanceof ApiRequestError ? err.message : 'Unable to apply extraction diagnostic.',
      );
    },
  });

  const busy = previewMutation.isPending || applyMutation.isPending;
  const trimmedEmpty = messageText.trim().length === 0;

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <CardTitle className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Extraction diagnostic</span>
            </CardTitle>
            <CardDescription>
              Preview structured preference extraction without changing state, or explicitly apply a
              labeled diagnostic message through the state manager before Module 8 chat wiring.
            </CardDescription>
          </div>
          <Badge variant="outline">Module 6 diagnostic</Badge>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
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
          <label htmlFor="extraction-diagnostic-input" className="text-xs font-medium text-foreground">
            Diagnostic message
          </label>
          <textarea
            id="extraction-diagnostic-input"
            rows={3}
            maxLength={2000}
            disabled={busy}
            value={messageText}
            onChange={(e) => setMessageText(e.target.value)}
            placeholder="e.g., Keep answers short from now on. / For this answer only, explain in detail."
            className="w-full rounded-xl border border-input bg-card px-3 py-2 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          />
        </div>

        <label className="flex items-center gap-2 text-xs text-muted-foreground select-none">
          <input
            type="checkbox"
            checked={hasPriorTurn}
            disabled={busy}
            onChange={(e) => setHasPriorTurn(e.target.checked)}
            className="h-4 w-4 rounded border-border accent-primary"
          />
          <span>Simulate prior assistant turn (needed for feedback corrections like &quot;Too long.&quot;)</span>
        </label>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy || trimmedEmpty}
            onClick={() => previewMutation.mutate()}
          >
            <Eye className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{previewMutation.isPending ? 'Previewing…' : 'Preview extraction'}</span>
          </Button>
          <Button
            type="button"
            variant="default"
            size="sm"
            disabled={busy || trimmedEmpty}
            onClick={() => applyMutation.mutate()}
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{applyMutation.isPending ? 'Applying…' : 'Apply diagnostic'}</span>
          </Button>
        </div>

        {result && (
          <div className="rounded-xl border border-border bg-surface-subtle/50 p-3.5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant="primarySoft">{result.mode === 'preview' ? 'Preview' : 'Applied run'}</Badge>
                <Badge
                  variant={
                    result.outcome === 'proposed'
                      ? 'success'
                      : result.outcome === 'skipped' || result.outcome === 'clarification_needed'
                        ? 'warning'
                        : 'outline'
                  }
                >
                  {result.outcome}
                </Badge>
                <Badge variant="outline">method: {result.method}</Badge>
              </div>
              <span className="font-mono text-[11px] text-muted-foreground">
                {result.prompt_version} · {result.schema_version}
              </span>
            </div>

            {result.skipped_reason && (
              <p className="rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-xs text-warning">
                Skipped state capture ({result.skipped_reason}) — no preference updates or unnecessary
                model calls executed.
              </p>
            )}

            {result.mode === 'preview' && result.would_skip_if_applied && (
              <p className="rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-xs text-warning">
                Automatic state capture is paused in Settings; clicking &quot;Apply diagnostic&quot; will
                skip extraction and state updates.
              </p>
            )}

            {result.clarification_question && (
              <p className="rounded-lg border border-border bg-card px-3 py-2 text-xs text-foreground">
                <strong>Clarification:</strong> {result.clarification_question}
              </p>
            )}

            {result.proposals.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                Proposed updates: none ({result.outcome}).
              </p>
            ) : (
              <div className="space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Proposed updates ({result.proposals.length})
                </p>
                <ul className="space-y-2">
                  {result.proposals.map((p, idx) => (
                    <li
                      key={`${p.field_key}-${idx}`}
                      className="rounded-xl border border-border bg-card p-2.5 text-xs space-y-1"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-foreground">
                          {STATE_FIELD_LABELS[p.field_key] ?? p.field_key}:{' '}
                          <span className="font-mono">{p.value}</span>
                        </span>
                        <div className="flex items-center gap-1.5">
                          <Badge variant="outline">{p.scope}</Badge>
                          <Badge variant="outline">{p.classification}</Badge>
                          <span className="font-mono text-[11px] text-muted-foreground">
                            {Math.round(p.confidence * 100)}%
                          </span>
                        </div>
                      </div>
                      <p className="text-[11px] text-muted-foreground">
                        Span: <code>{p.source_span}</code>
                      </p>
                      <p className="text-[11px] text-muted-foreground">{p.reason}</p>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {result.batch_outcomes.length > 0 && (
              <div className="space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  State manager outcome
                </p>
                <ul className="space-y-1">
                  {result.batch_outcomes.map((out, idx) => (
                    <li
                      key={`${out.field_key}-${idx}`}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs"
                    >
                      <span className="flex items-center gap-1.5 font-medium text-foreground">
                        <CheckCircle2 className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        <span>{out.field_key}: {out.outcome}</span>
                      </span>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {out.reason_code}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {result.run && (
              <dl className="grid gap-2 text-[11px] sm:grid-cols-3">
                <div className="rounded-lg border border-border bg-card px-2.5 py-1.5">
                  <dt className="text-muted-foreground">Model</dt>
                  <dd className="font-mono font-medium">{result.run.model_name}</dd>
                </div>
                <div className="rounded-lg border border-border bg-card px-2.5 py-1.5">
                  <dt className="text-muted-foreground">Duration</dt>
                  <dd className="font-mono font-medium">
                    {result.run.latency_ms !== null ? `${result.run.latency_ms} ms` : '—'}
                  </dd>
                </div>
                <div className="rounded-lg border border-border bg-card px-2.5 py-1.5">
                  <dt className="text-muted-foreground">Tokens (in / out / total)</dt>
                  <dd className="font-mono font-medium">
                    {result.run.accounting_complete
                      ? `${result.run.prompt_tokens ?? 0} / ${result.run.completion_tokens ?? 0} / ${result.run.total_tokens ?? 0}`
                      : 'Unknown (incomplete)'}
                  </dd>
                </div>
              </dl>
            )}

            {result.validation_warnings.length > 0 && (
              <ul className="list-disc pl-4 text-[11px] text-muted-foreground space-y-0.5">
                {result.validation_warnings.map((w, idx) => (
                  <li key={idx}>{w}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
