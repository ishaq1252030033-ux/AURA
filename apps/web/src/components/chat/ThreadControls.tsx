import { AlertCircle, ArrowDown, RotateCcw, Square } from 'lucide-react';

import { Button } from '@/components/ui/button';

export function RetryStopControls({
  isGenerating = false,
  hasError = false,
  onRetry,
  onStop,
  disabled = false,
}: {
  isGenerating?: boolean;
  hasError?: boolean;
  onRetry?: () => void;
  onStop?: () => void;
  disabled?: boolean;
}) {
  if (!isGenerating && !hasError) return null;

  return (
    <div className="flex flex-wrap items-center gap-2">
      {isGenerating && (
        <Button
          variant="outline"
          size="sm"
          onClick={onStop}
          disabled={disabled}
          aria-label="Stop response generation"
        >
          <Square className="h-3 w-3 fill-current" aria-hidden="true" />
          <span>Stop</span>
        </Button>
      )}
      {hasError && (
        <Button
          variant="outline"
          size="sm"
          onClick={onRetry}
          disabled={disabled}
          aria-label="Retry failed response"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Retry</span>
        </Button>
      )}
    </div>
  );
}

export function JumpToLatestButton({
  visible,
  onClick,
}: {
  visible: boolean;
  onClick: () => void;
}) {
  if (!visible) return null;

  return (
    <div className="pointer-events-none sticky bottom-3 z-10 flex justify-center">
      <Button
        variant="secondary"
        size="sm"
        onClick={onClick}
        className="pointer-events-auto rounded-full border border-border bg-card shadow-[var(--shadow-elevated)] hover:bg-surface-subtle"
        aria-label="Jump to latest message"
      >
        <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
        <span>Jump to latest</span>
      </Button>
    </div>
  );
}

export function ThreadLoadingState() {
  return (
    <div className="space-y-3" aria-label="Loading conversation" role="status">
      <div className="h-16 w-3/4 animate-pulse rounded-2xl border border-border bg-surface-subtle" />
      <div className="ml-auto h-12 w-1/2 animate-pulse rounded-2xl border border-border bg-surface-subtle" />
      <div className="h-24 w-4/5 animate-pulse rounded-2xl border border-border bg-surface-subtle" />
    </div>
  );
}

export function ThreadErrorState({
  message,
  onRetry,
  retryDisabled = false,
}: {
  message: string;
  onRetry?: () => void;
  retryDisabled?: boolean;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-destructive-border bg-destructive-soft p-4 text-sm text-destructive"
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <p className="leading-relaxed">{message}</p>
      </div>
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry} disabled={retryDisabled}>
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Retry</span>
        </Button>
      )}
    </div>
  );
}
