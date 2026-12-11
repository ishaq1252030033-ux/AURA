import { Calculator, CheckCircle2, FileSearch, XCircle } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import type { ToolResultViewModel } from '@/types/aura';

export function ToolResultSummary({ toolResults }: { toolResults: ToolResultViewModel[] }) {
  if (toolResults.length === 0) return null;

  return (
    <div className="mt-3 space-y-2">
      {toolResults.map((tool) => {
        const ToolIcon = tool.toolName === 'calculator' ? Calculator : FileSearch;
        const isOk = tool.status === 'success';
        return (
          <div
            key={tool.id}
            className="rounded-xl border border-border bg-surface-subtle/70 p-3 text-xs space-y-1.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-medium text-foreground">
                <ToolIcon className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span className="font-mono">{tool.toolName}</span>
              </span>
              <div className="flex items-center gap-2">
                <span className="font-mono text-[11px] text-muted-foreground">
                  {tool.latencyMs} ms
                </span>
                <Badge variant={isOk ? 'success' : 'destructive'}>
                  {isOk ? (
                    <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                  ) : (
                    <XCircle className="h-3 w-3" aria-hidden="true" />
                  )}
                  <span>{tool.status}</span>
                </Badge>
              </div>
            </div>
            <div className="grid gap-1 text-[11px] sm:grid-cols-2">
              <p className="text-muted-foreground break-words">
                <span className="font-medium text-foreground">Input:</span> {tool.inputSummary}
              </p>
              <p className="text-muted-foreground break-words">
                <span className="font-medium text-foreground">Output:</span> {tool.outputSummary}
              </p>
            </div>
          </div>
        );
      })}
    </div>
  );
}
