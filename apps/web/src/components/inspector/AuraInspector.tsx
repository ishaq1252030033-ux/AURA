import { Minus, Plus, RotateCcw, SlidersHorizontal } from 'lucide-react';
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';

import { ChangesTab } from '@/components/inspector/ChangesTab';
import { PreferencesTab } from '@/components/inspector/PreferencesTab';
import { ThisResponseTab } from '@/components/inspector/ThisResponseTab';
import { Button } from '@/components/ui/button';
import { AccessibleDrawer } from '@/components/ui/dialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Tooltip } from '@/components/ui/tooltip';
import {
  clampInspectorWidth,
  DEFAULT_INSPECTOR_WIDTH,
  loadInspectorWidth,
  MAX_INSPECTOR_WIDTH,
  MIN_INSPECTOR_WIDTH,
  saveInspectorWidth,
} from '@/lib/preferences';
import type {
  ResponseDecisionRecordViewModel,
  StateChangeEventViewModel,
  StateItemViewModel,
} from '@/types/aura';

export type InspectorTabKey = 'preferences' | 'this-response' | 'changes';

export interface AuraInspectorProps {
  open: boolean;
  onCloseMobile: () => void;
  toggleTriggerRef?: React.RefObject<HTMLButtonElement | null>;
  activeTab: InspectorTabKey;
  onTabChange: (tab: InspectorTabKey) => void;
  stateItems?: StateItemViewModel[];
  decisionRecord?: ResponseDecisionRecordViewModel | null;
  turnOptions?: Array<{ messageId: string; label: string }>;
  onSelectTurn?: (messageId: string) => void;
  isLatestTurn?: boolean;
  onReturnToLatest?: () => void;
  changeEvents?: StateChangeEventViewModel[];
  eventsTotal?: number;
  hasActiveTask?: boolean;
  activeTaskGoal?: string | null;
  stateCaptureEnabled?: boolean;
  loadingState?: boolean;
  stateErrorMessage?: string | null;
  controlsDisabled?: boolean;
  endingTask?: boolean;
  onAddPreference?: () => void;
  onStartTask?: () => void;
  onEndTask?: () => void;
  onLoadMoreEvents?: () => void;
  onEditItem?: (item: StateItemViewModel) => void;
  onForgetItem?: (item: StateItemViewModel) => void;
}

export function AuraInspector({
  open,
  onCloseMobile,
  toggleTriggerRef,
  activeTab,
  onTabChange,
  stateItems = [],
  decisionRecord = null,
  turnOptions = [],
  onSelectTurn,
  isLatestTurn = true,
  onReturnToLatest,
  changeEvents = [],
  eventsTotal = 0,
  hasActiveTask = false,
  activeTaskGoal,
  stateCaptureEnabled = true,
  loadingState = false,
  stateErrorMessage = null,
  controlsDisabled = true,
  endingTask = false,
  onAddPreference,
  onStartTask,
  onEndTask,
  onLoadMoreEvents,
  onEditItem,
  onForgetItem,
}: AuraInspectorProps) {
  const [width, setWidth] = useState(() => loadInspectorWidth());
  const [viewportWidth, setViewportWidth] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1440,
  );
  const draggingRef = useRef(false);
  const startXRef = useRef(0);
  const startWidthRef = useRef(DEFAULT_INSPECTOR_WIDTH);

  useEffect(() => {
    function handleResize() {
      setViewportWidth(window.innerWidth);
    }
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  useEffect(() => {
    saveInspectorWidth(width);
  }, [width]);

  function startPointerResize(clientX: number) {
    draggingRef.current = true;
    startXRef.current = clientX;
    startWidthRef.current = width;

    function onMove(ev: PointerEvent) {
      if (!draggingRef.current) return;
      const delta = startXRef.current - ev.clientX;
      setWidth(clampInspectorWidth(startWidthRef.current + delta));
    }

    function onUp() {
      draggingRef.current = false;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    }

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  }

  function handleSeparatorKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 32 : 16;
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      setWidth((w) => clampInspectorWidth(w + step));
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      setWidth((w) => clampInspectorWidth(w - step));
    } else if (event.key === 'Home') {
      event.preventDefault();
      setWidth(DEFAULT_INSPECTOR_WIDTH);
    } else if (event.key === 'End') {
      event.preventDefault();
      setWidth(MAX_INSPECTOR_WIDTH);
    }
  }

  // Ensure desktop inspector fits comfortably alongside 232px sidebar and >=380px chat pane
  const maxAllowedForViewport = Math.max(
    MIN_INSPECTOR_WIDTH,
    Math.min(MAX_INSPECTOR_WIDTH, viewportWidth - 232 - 380),
  );
  const effectiveDesktopWidth = Math.min(width, maxAllowedForViewport);
  const isDesktop = viewportWidth >= 1024;

  const inspectorBody = (
    <div className="flex h-full min-h-0 flex-col bg-card text-card-foreground">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div className="flex items-center gap-2 min-w-0">
          <SlidersHorizontal className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <h2 className="truncate text-sm font-semibold">AURA Inspector</h2>
        </div>

        {/* Accessible width controls for desktop */}
        <div className="hidden lg:flex items-center gap-1" aria-label="Inspector width controls">
          <Tooltip label="Narrow inspector panel" side="bottom">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setWidth((w) => clampInspectorWidth(w - 24))}
              disabled={effectiveDesktopWidth <= MIN_INSPECTOR_WIDTH}
              aria-label="Narrow inspector panel"
              title="Narrow inspector panel"
            >
              <Minus className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </Tooltip>
          <Tooltip label="Reset inspector width to 360px" side="bottom">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setWidth(DEFAULT_INSPECTOR_WIDTH)}
              disabled={width === DEFAULT_INSPECTOR_WIDTH}
              aria-label="Reset inspector width to 360 pixels"
              title="Reset inspector width to 360px"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
            </Button>
          </Tooltip>
          <Tooltip label="Widen inspector panel" side="bottom">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setWidth((w) => clampInspectorWidth(w + 24))}
              disabled={effectiveDesktopWidth >= maxAllowedForViewport}
              aria-label="Widen inspector panel"
              title="Widen inspector panel"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </Tooltip>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        <Tabs
          value={activeTab}
          onValueChange={(next) => onTabChange(next as InspectorTabKey)}
          className="space-y-4"
        >
          <TabsList ariaLabel="AURA inspector sections">
            <TabsTrigger value="preferences">Your preferences</TabsTrigger>
            <TabsTrigger value="this-response">This response</TabsTrigger>
            <TabsTrigger value="changes">Changes</TabsTrigger>
          </TabsList>

          <TabsContent value="preferences">
            <PreferencesTab
              items={stateItems}
              controlsDisabled={controlsDisabled}
              stateCaptureEnabled={stateCaptureEnabled}
              loading={loadingState}
              errorMessage={stateErrorMessage}
              onAddPreference={onAddPreference}
              onEditItem={onEditItem}
              onForgetItem={onForgetItem}
            />
          </TabsContent>

          <TabsContent value="this-response">
            <ThisResponseTab
              record={decisionRecord}
              turnOptions={turnOptions}
              onSelectTurn={onSelectTurn}
              isLatestTurn={isLatestTurn}
              onReturnToLatest={onReturnToLatest}
            />
          </TabsContent>

          <TabsContent value="changes">
            <ChangesTab
              events={changeEvents}
              hasActiveTask={hasActiveTask}
              activeTaskGoal={activeTaskGoal}
              taskControlDisabled={controlsDisabled}
              endingTask={endingTask}
              eventsTotal={eventsTotal}
              onStartTask={onStartTask}
              onEndTask={onEndTask}
              onLoadMoreEvents={onLoadMoreEvents}
            />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop Resizable Inspector */}
      {isDesktop && open && (
        <aside
          id="aura-inspector-panel"
          aria-label="AURA state and decision inspector"
          style={{ width: `${effectiveDesktopWidth}px` }}
          className="relative hidden lg:flex lg:shrink-0 lg:border-l lg:border-border"
        >
          <div
            role="separator"
            tabIndex={0}
            aria-orientation="vertical"
            aria-label="Resize AURA inspector panel"
            aria-valuemin={MIN_INSPECTOR_WIDTH}
            aria-valuemax={MAX_INSPECTOR_WIDTH}
            aria-valuenow={effectiveDesktopWidth}
            title="Drag or use Left/Right arrow keys to resize inspector"
            onPointerDown={(e) => startPointerResize(e.clientX)}
            onKeyDown={handleSeparatorKeyDown}
            className="absolute inset-y-0 -left-1 z-20 w-2 cursor-col-resize bg-transparent hover:bg-primary/25 focus-visible:bg-primary/40 focus-visible:outline-none"
          />
          <div className="min-w-0 flex-1">{inspectorBody}</div>
        </aside>
      )}

      {/* Mobile / Narrow Viewport Inspector Drawer */}
      {!isDesktop && (
        <AccessibleDrawer
          open={open}
          onClose={onCloseMobile}
          side="right"
          title="AURA Inspector"
          returnFocusRef={toggleTriggerRef}
        >
          <div id="aura-inspector-panel" className="h-full">
            {inspectorBody}
          </div>
        </AccessibleDrawer>
      )}
    </>
  );
}
