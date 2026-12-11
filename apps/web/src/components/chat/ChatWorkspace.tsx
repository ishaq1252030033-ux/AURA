import { AlertTriangle, RefreshCw, Trash2 } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';

import type { ApiDocumentItem } from '@/api/documents';
import { ChatComposer } from '@/components/chat/ChatComposer';
import { ChatEmptyState } from '@/components/chat/ChatEmptyState';
import { ChatHeader } from '@/components/chat/ChatHeader';
import { MessageBubble } from '@/components/chat/MessageBubble';
import { ProcessingStatus } from '@/components/chat/ProcessingStatus';
import {
  JumpToLatestButton,
  RetryStopControls,
  ThreadErrorState,
  ThreadLoadingState,
} from '@/components/chat/ThreadControls';
import {
  SourceViewerDialog,
  type SourceViewerTarget,
} from '@/components/documents/SourceViewerDialog';
import { Button } from '@/components/ui/button';
import type { SystemMetadata } from '@/lib/systems';
import type {
  ChatMessageViewModel,
  PipelineStageState,
  SourceCitationViewModel,
} from '@/types/aura';

export interface ChatWorkspaceProps {
  system: SystemMetadata;
  draft: string;
  onDraftChange: (next: string) => void;
  messages?: ChatMessageViewModel[];
  selectedMessageId?: string | null;
  onSelectMessage?: (messageId: string) => void;
  showInspectorToggle?: boolean;
  inspectorOpen?: boolean;
  onToggleInspector?: () => void;
  inspectorToggleRef?: React.RefObject<HTMLButtonElement | null>;
  processingStages?: PipelineStageState[];
  isLoading?: boolean;
  isGenerating?: boolean;
  runStatusLabel?: string | null;
  workerWarning?: string | null;
  onRefreshReadiness?: () => void;
  hasOlderMessages?: boolean;
  loadingOlderMessages?: boolean;
  onLoadOlderMessages?: () => void;
  documentSelectionNotice?: string | null;
  onDismissDocumentNotice?: () => void;
  threadError?: string | null;
  onRetryThread?: (messageId?: string) => void;
  onStopGenerating?: () => void;
  submissionDisabled?: boolean;
  availabilityNotice?: string;
  availableDocuments?: ApiDocumentItem[];
  selectedDocumentIds?: string[];
  onToggleDocument?: (documentId: string) => void;
  conversationTitle?: string | null;
  onDeleteConversation?: () => void;
  deletingConversation?: boolean;
  onSendMessage?: (text?: string) => void;
  previewBanner?: string;
  topBanner?: import('react').ReactNode;
}

export function ChatWorkspace({
  system,
  draft,
  onDraftChange,
  messages = [],
  selectedMessageId = null,
  onSelectMessage,
  showInspectorToggle = false,
  inspectorOpen = false,
  onToggleInspector,
  inspectorToggleRef,
  processingStages = [],
  isLoading = false,
  isGenerating = false,
  runStatusLabel = null,
  workerWarning = null,
  onRefreshReadiness,
  hasOlderMessages = false,
  loadingOlderMessages = false,
  onLoadOlderMessages,
  documentSelectionNotice = null,
  onDismissDocumentNotice,
  threadError = null,
  onRetryThread,
  onStopGenerating,
  submissionDisabled = true,
  availabilityNotice,
  availableDocuments = [],
  selectedDocumentIds = [],
  onToggleDocument,
  conversationTitle,
  onDeleteConversation,
  deletingConversation = false,
  onSendMessage,
  previewBanner,
  topBanner,
}: ChatWorkspaceProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const nearBottomRef = useRef(true);
  const prevScrollHeightRef = useRef<number | null>(null);
  const prevFirstMsgIdRef = useRef<string | null>(null);
  const [showJumpButton, setShowJumpButton] = useState(false);
  const [sourceTarget, setSourceTarget] = useState<SourceViewerTarget | null>(null);

  function handleSelectSuggestedPrompt(prompt: string) {
    onDraftChange(prompt);
    window.requestAnimationFrame(() => {
      composerRef.current?.focus();
    });
  }

  function handleScroll() {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    nearBottomRef.current = distanceFromBottom <= 120;
    setShowJumpButton(distanceFromBottom > 120);
  }

  function jumpToLatest() {
    const el = scrollRef.current;
    if (!el) return;
    nearBottomRef.current = true;
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  }

  useEffect(() => {
    nearBottomRef.current = true;
    prevScrollHeightRef.current = null;
    prevFirstMsgIdRef.current = null;
    setShowJumpButton(false);
  }, [system.id]);

  // Preserve scroll offset cleanly when older messages are prepended above the viewport
  const firstMessageId = messages.length > 0 ? messages[0].id : null;
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (
      el &&
      prevScrollHeightRef.current !== null &&
      firstMessageId &&
      firstMessageId !== prevFirstMsgIdRef.current
    ) {
      const delta = el.scrollHeight - prevScrollHeightRef.current;
      if (delta > 0) {
        el.scrollTop += delta;
      }
      prevScrollHeightRef.current = null;
    }
    prevFirstMsgIdRef.current = firstMessageId;
  }, [firstMessageId, messages.length]);

  // Preserve scroll position when user scrolled up; follow stream when near bottom
  const lastContentLen = messages.length > 0 ? messages[messages.length - 1].content.length : 0;
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !nearBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [messages.length, lastContentLen, processingStages.length]);

  function handleTriggerLoadOlder() {
    if (!onLoadOlderMessages || loadingOlderMessages) return;
    prevScrollHeightRef.current = scrollRef.current?.scrollHeight ?? null;
    onLoadOlderMessages();
  }

  function handleInspectSource(citation: SourceCitationViewModel) {
    if (!citation.documentId || !citation.chunkId) return;
    setSourceTarget({
      documentId: citation.documentId,
      chunkId: citation.chunkId,
      fallbackTitle: citation.title,
    });
  }

  return (
    <section
      aria-label={`${system.name} chat workspace`}
      className="flex min-h-0 min-w-0 flex-1 flex-col bg-background"
    >
      <ChatHeader
        system={system}
        showInspectorToggle={showInspectorToggle}
        inspectorOpen={inspectorOpen}
        onToggleInspector={onToggleInspector}
        inspectorToggleRef={inspectorToggleRef}
        previewBanner={previewBanner}
      />

      {conversationTitle && (
        <div className="flex items-center justify-between gap-2 border-b border-border/70 bg-surface-subtle/50 px-4 py-1.5 text-xs sm:px-6">
          <span className="truncate font-medium text-foreground">
            Conversation: {conversationTitle}
          </span>
          {onDeleteConversation && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={deletingConversation}
              onClick={onDeleteConversation}
              className="h-7 gap-1 px-2 text-[11px] text-muted-foreground hover:text-destructive"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{deletingConversation ? 'Deleting...' : 'Delete thread'}</span>
            </Button>
          )}
        </div>
      )}

      {topBanner}

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="relative min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6"
      >
        <div className="mx-auto w-full max-w-[760px] space-y-4">
          {isLoading ? (
            <ThreadLoadingState />
          ) : messages.length === 0 ? (
            <ChatEmptyState system={system} onSelectPrompt={handleSelectSuggestedPrompt} />
          ) : (
            <>
              {hasOlderMessages && onLoadOlderMessages && (
                <div className="flex justify-center pb-1">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={loadingOlderMessages}
                    onClick={handleTriggerLoadOlder}
                    data-testid="load-older-messages"
                    className="h-8 rounded-xl px-3 text-xs"
                  >
                    {loadingOlderMessages ? 'Loading older messages...' : 'Load older messages'}
                  </Button>
                </div>
              )}
              {messages.map((msg) => (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  isSelected={selectedMessageId === msg.id}
                  onSelectDecision={onSelectMessage}
                  onRetryMessage={onRetryThread ? () => onRetryThread(msg.id) : undefined}
                  onInspectSource={handleInspectSource}
                />
              ))}
            </>
          )}

          {processingStages.length > 0 && (
            <ProcessingStatus stages={processingStages} />
          )}

          {isGenerating && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-border bg-card px-4 py-3 text-xs text-muted-foreground">
                <span>{runStatusLabel ?? `Processing ${system.name} pipeline...`}</span>
                <RetryStopControls
                  isGenerating
                  onStop={onStopGenerating}
                />
              </div>
              {workerWarning && (
                <div
                  role="alert"
                  data-testid="queued-worker-warning"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-warning-border bg-warning-soft px-4 py-2.5 text-xs text-warning"
                >
                  <span className="flex items-center gap-2">
                    <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{workerWarning}</span>
                  </span>
                  {onRefreshReadiness && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={onRefreshReadiness}
                      className="h-7 gap-1 px-2.5 text-[11px]"
                    >
                      <RefreshCw className="h-3 w-3" aria-hidden="true" />
                      <span>Check worker</span>
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}

          {threadError && (
            <ThreadErrorState
              message={threadError}
              onRetry={onRetryThread ? () => onRetryThread() : undefined}
            />
          )}
        </div>

        <JumpToLatestButton visible={showJumpButton} onClick={jumpToLatest} />
      </div>

      {documentSelectionNotice && (
        <div
          role="status"
          data-testid="document-selection-notice"
          className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-2 px-4 pt-2 text-xs text-warning sm:px-6"
        >
          <span>{documentSelectionNotice}</span>
          {onDismissDocumentNotice && (
            <button
              type="button"
              onClick={onDismissDocumentNotice}
              className="underline hover:text-foreground cursor-pointer"
            >
              Dismiss
            </button>
          )}
        </div>
      )}

      <ChatComposer
        value={draft}
        onChange={onDraftChange}
        systemName={system.name}
        textareaRef={composerRef}
        isGenerating={isGenerating}
        submissionDisabled={submissionDisabled}
        availabilityNotice={availabilityNotice}
        availableDocuments={availableDocuments}
        selectedDocumentIds={selectedDocumentIds}
        onToggleDocument={onToggleDocument}
        onSend={onSendMessage}
        onStop={onStopGenerating}
      />

      <SourceViewerDialog target={sourceTarget} onClose={() => setSourceTarget(null)} />
    </section>
  );
}
