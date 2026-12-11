import { useQuery } from '@tanstack/react-query';
import { CheckCircle2, Loader2, PanelRightClose, PanelRightOpen, RefreshCw, WifiOff } from 'lucide-react';

import { fetchApiHealth } from '@/api/health';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tooltip } from '@/components/ui/tooltip';
import type { SystemMetadata } from '@/lib/systems';

export interface ChatHeaderProps {
  system: SystemMetadata;
  showInspectorToggle: boolean;
  inspectorOpen: boolean;
  onToggleInspector?: () => void;
  inspectorToggleRef?: React.Ref<HTMLButtonElement>;
  previewBanner?: string;
}

export function ChatHeader({
  system,
  showInspectorToggle,
  inspectorOpen,
  onToggleInspector,
  inspectorToggleRef,
  previewBanner,
}: ChatHeaderProps) {
  const { data, error, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['api-health'],
    queryFn: fetchApiHealth,
    retry: false,
  });

  return (
    <header className="border-b border-border bg-card px-4 py-3 sm:px-6">
      {previewBanner && (
        <div className="mb-2.5 flex items-center justify-between gap-2 rounded-xl border border-warning-border bg-warning-soft px-3 py-1.5 text-xs font-medium text-warning">
          <span>{previewBanner}</span>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-base font-semibold tracking-tight text-foreground">
              {system.name}
            </h1>
            <Badge variant={system.id === 'aura' ? 'primarySoft' : 'secondary'}>
              {system.badgeLabel}
            </Badge>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground sm:text-sm">
            {system.shortDescription}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Compact real API health indicator */}
          {isLoading ? (
            <Badge variant="outline" title="Checking /api/health">
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
              <span>Checking API</span>
            </Badge>
          ) : error || !data ? (
            <div className="flex items-center gap-1">
              <Badge
                variant="destructive"
                title={error instanceof Error ? error.message : 'Backend unavailable'}
              >
                <WifiOff className="h-3 w-3" aria-hidden="true" />
                <span>API unavailable</span>
              </Badge>
              <Tooltip label="Retry API health check" side="bottom">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => void refetch()}
                  disabled={isFetching}
                  aria-label="Retry API health check"
                  title="Retry API health check"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin' : ''}`}
                    aria-hidden="true"
                  />
                </Button>
              </Tooltip>
            </div>
          ) : (
            <Badge
              variant="success"
              title={`Connected to ${data.service} v${data.version} (liveness_only: ${String(data.liveness_only)})`}
            >
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              <span>API connected</span>
            </Badge>
          )}

          {showInspectorToggle && onToggleInspector && (
            <Tooltip
              label={inspectorOpen ? 'Hide AURA inspector' : 'Show AURA inspector'}
              side="bottom"
            >
              <Button
                ref={inspectorToggleRef}
                variant="outline"
                size="sm"
                onClick={onToggleInspector}
                aria-expanded={inspectorOpen}
                aria-controls="aura-inspector-panel"
                aria-label={inspectorOpen ? 'Hide AURA inspector' : 'Show AURA inspector'}
              >
                {inspectorOpen ? (
                  <PanelRightClose className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
                )}
                <span>Inspector</span>
              </Button>
            </Tooltip>
          )}
        </div>
      </div>
    </header>
  );
}
