import { useMutation } from '@tanstack/react-query';
import { AlertCircle, Calculator, Loader2, Play } from 'lucide-react';
import { useState } from 'react';

import { runCalculatorDiagnostic, type CalculatorDiagnosticPayload } from '@/api/documents';
import { ToolResultSummary } from '@/components/chat/ToolResultSummary';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export function CalculatorDiagnosticCard() {
  const [expression, setExpression] = useState('(18 * 42) + 75');
  const [result, setResult] = useState<CalculatorDiagnosticPayload | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => {
      setErrorMsg(null);
      return runCalculatorDiagnostic(expression);
    },
    onSuccess: (data) => {
      setResult(data);
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : 'Calculator diagnostic failed.');
    },
  });

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Calculator className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Calculator tool diagnostic</span>
            </CardTitle>
            <CardDescription>
              Test the allowlisted-AST deterministic <code>calculator</code> tool before Module 8
              agent tool selection.
            </CardDescription>
          </div>
          <Badge variant="outline">Module 7 diagnostic</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        {errorMsg && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/10 p-3 text-foreground"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{errorMsg}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="calculator-diagnostic-input" className="block font-medium text-foreground">
            Arithmetic expression
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              id="calculator-diagnostic-input"
              type="text"
              maxLength={200}
              value={expression}
              onChange={(e) => setExpression(e.target.value)}
              disabled={mutation.isPending}
              placeholder="e.g., (18 * 42) + 75"
              className="flex-1 rounded-xl border border-input bg-card px-3 py-2 font-mono text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
            />
            <Button
              type="button"
              size="sm"
              disabled={!expression.trim() || mutation.isPending}
              onClick={() => mutation.mutate()}
            >
              {mutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>Evaluate</span>
            </Button>
          </div>
        </div>

        {result && (
          <ToolResultSummary
            toolResults={[
              {
                id: 'calc-diag',
                toolName: 'calculator',
                status: result.tool_record.status,
                inputSummary: result.calculator.expression,
                outputSummary:
                  result.calculator.formatted_value !== null
                    ? result.calculator.formatted_value
                    : `${result.calculator.error_code ?? 'ERROR'}: ${result.calculator.error_message ?? ''}`,
                latencyMs: result.tool_record.duration_ms,
              },
            ]}
          />
        )}
      </CardContent>
    </Card>
  );
}
