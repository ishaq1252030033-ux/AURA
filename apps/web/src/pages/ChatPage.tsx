import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, SlidersHorizontal } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import {
  cancelRun,
  deleteConversation,
  extractToolResultsAndCitations,
  fetchConversationDetail,
  fetchRunSnapshot,
  getInitialStagesForSystem,
  mapConversationToMessages,
  retryRun,
  STAGE_KEYS_SET,
  streamRunEvents,
  submitAuraTurn,
  type ApiMessageItem,
  type ApiRunSummary,
  type RunEventStreamPacket,
} from '@/api/chat';
import { Button } from '@/components/ui/button';
import { ApiRequestError } from '@/api/client';
import { fetchDocuments } from '@/api/documents';
import { fetchApiReadiness } from '@/api/health';
import { fetchSettingsControls } from '@/api/settings';
import {
  createConversation,
  createManualPreference,
  endConversationTask,
  fetchStateEvents,
  fetchStateOverview,
  forgetPreferenceItem,
  mapApiStateEventToViewModel,
  mapApiStateItemToViewModel,
  mapApiTaskToViewModel,
  startConversationTask,
  updateManualPreference,
} from '@/api/state';
import { useAuth } from '@/components/auth/AuthContext';
import { ChatWorkspace } from '@/components/chat/ChatWorkspace';
import { AuraInspector, type InspectorTabKey } from '@/components/inspector/AuraInspector';
import {
  AddOrEditPreferenceDialog,
  ForgetPreferenceDialog,
  StartTaskDialog,
  type PreferenceDialogSubmitPayload,
} from '@/components/inspector/StateControlDialogs';
import { broadcastAuraSync } from '@/lib/crossTabSync';
import { SYSTEM_CONFIGS } from '@/lib/systems';
import type {
  ChatMessageViewModel,
  PipelineStageKey,
  PipelineStageState,
  StateItemViewModel,
  SystemId,
} from '@/types/aura';

export interface ChatPageProps {
  systemId: SystemId;
  draft: string;
  onDraftChange: (next: string) => void;
  selectedMessageId: string | null;
  onSelectMessage: (messageId: string | null) => void;
}

interface ActiveRunUiState {
  runId: string;
  conversationId: string;
  runStatus: 'pending' | 'running';
  queuedSinceMs: number | null;
  stages: PipelineStageState[];
  streamText: string;
  streamCitations: ChatMessageViewModel['citations'];
  streamToolResults: ChatMessageViewModel['toolResults'];
  isTruncated: boolean;
}

function makeFreshStages(systemId: SystemId): PipelineStageState[] {
  return getInitialStagesForSystem(systemId);
}

export function ChatPage({
  systemId,
  draft,
  onDraftChange,
  selectedMessageId,
  onSelectMessage,
}: ChatPageProps) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const system = SYSTEM_CONFIGS[systemId];
  const isAura = systemId === 'aura';
  const isS4 = systemId === 's4';

  const urlConvId = searchParams.get('c');
  const activeConversationId = urlConvId;

  const [desktopInspectorOpen, setDesktopInspectorOpen] = useState(true);
  const [mobileInspectorOpen, setMobileInspectorOpen] = useState(false);
  const [isDesktop, setIsDesktop] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 1024 : true,
  );
  const [inspectorTab, setInspectorTab] = useState<InspectorTabKey>('preferences');
  const inspectorToggleRef = useRef<HTMLButtonElement>(null);

  const [eventsLimit, setEventsLimit] = useState(25);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [documentSelectionNotice, setDocumentSelectionNotice] = useState<string | null>(null);
  const [olderMessages, setOlderMessages] = useState<ApiMessageItem[]>([]);
  const [olderRuns, setOlderRuns] = useState<ApiRunSummary[]>([]);
  const [hasOlderOverride, setHasOlderOverride] = useState<boolean | null>(null);
  const [loadingOlderMessages, setLoadingOlderMessages] = useState(false);
  const [queuedTickMs, setQueuedTickMs] = useState<number>(() => Date.now());
  const [threadError, setThreadError] = useState<string | null>(null);
  const [activeRunUi, setActiveRunUi] = useState<ActiveRunUiState | null>(null);
  const [optimisticUserMsg, setOptimisticUserMsg] = useState<ChatMessageViewModel | null>(null);

  const streamAbortRef = useRef<AbortController | null>(null);
  const streamingRunIdRef = useRef<string | null>(null);
  const seenSeqRef = useRef<Set<number>>(new Set());
  const pendingCancelRequestedRef = useRef(false);
  const draftRef = useRef(draft);
  draftRef.current = draft;

  const handleDraftChange = useCallback(
    (next: string) => {
      draftRef.current = next;
      onDraftChange(next);
    },
    [onDraftChange],
  );

  const [prefDialogMode, setPrefDialogMode] = useState<'create' | 'edit' | null>(null);
  const [editingItem, setEditingItem] = useState<StateItemViewModel | null>(null);
  const [latestConflictItem, setLatestConflictItem] = useState<StateItemViewModel | null>(null);
  const [prefDialogError, setPrefDialogError] = useState<string | null>(null);
  const [isRevisionConflict, setIsRevisionConflict] = useState(false);

  const [forgetTarget, setForgetTarget] = useState<StateItemViewModel | null>(null);
  const [forgetError, setForgetError] = useState<string | null>(null);

  const [startTaskOpen, setStartTaskOpen] = useState(false);
  const [startTaskError, setStartTaskError] = useState<string | null>(null);

  useEffect(() => {
    function handleResize() {
      setIsDesktop(window.innerWidth >= 1024);
    }
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // Reset selected docs, older-page buffer, and transient run state cleanly on conversation or account change
  useEffect(() => {
    setThreadError(null);
    setOptimisticUserMsg(null);
    setDocumentSelectionNotice(null);
    setOlderMessages([]);
    setOlderRuns([]);
    setHasOlderOverride(null);
    setLoadingOlderMessages(false);
    pendingCancelRequestedRef.current = false;
    if (activeRunUi && activeRunUi.conversationId !== activeConversationId) {
      streamAbortRef.current?.abort();
      streamingRunIdRef.current = null;
      seenSeqRef.current.clear();
      setActiveRunUi(null);
    }
  }, [activeConversationId, systemId, user?.id]);

  // Keep queued-watchdog timer accurate while a run is waiting on a background worker
  useEffect(() => {
    if (!activeRunUi || activeRunUi.runStatus !== 'pending') return;
    setQueuedTickMs(Date.now());
    const id = window.setInterval(() => setQueuedTickMs(Date.now()), 2000);
    return () => window.clearInterval(id);
  }, [activeRunUi?.runId, activeRunUi?.runStatus]);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
      streamingRunIdRef.current = null;
    };
  }, []);

  const readinessQuery = useQuery({
    queryKey: ['api-readiness'],
    queryFn: fetchApiReadiness,
    retry: false,
    refetchInterval: 30000,
  });

  const documentsQuery = useQuery({
    queryKey: ['documents', user?.id],
    queryFn: fetchDocuments,
    enabled: Boolean(user),
    retry: false,
    refetchInterval: (query) => {
      const list = query.state.data?.documents ?? [];
      return list.some((d) => d.status === 'uploading' || d.status === 'processing')
        ? 1500
        : false;
    },
  });

  // Automatically prune deleted or unready attachments from composer selection cleanly
  useEffect(() => {
    const docs = documentsQuery.data?.documents;
    if (!docs) return;
    const readyIds = new Set(docs.filter((d) => d.status === 'ready').map((d) => d.id));
    setSelectedDocumentIds((prev) => {
      const next = prev.filter((id) => readyIds.has(id));
      if (next.length !== prev.length) {
        setDocumentSelectionNotice(
          'Removed deleted or unavailable document attachment(s) from this turn.',
        );
        return next;
      }
      return prev;
    });
  }, [documentsQuery.data?.documents]);

  const conversationDetailQuery = useQuery({
    queryKey: ['conversation-detail', user?.id, systemId, activeConversationId],
    queryFn: ({ signal }) => fetchConversationDetail(activeConversationId!, signal, { limit: 50 }),
    enabled: Boolean(activeConversationId) && Boolean(user),
    retry: false,
  });

  const s4ControlsQuery = useQuery({
    queryKey: ['settings-controls', user?.id],
    queryFn: fetchSettingsControls,
    enabled: isS4 && Boolean(user),
    retry: false,
  });

  const stateOverviewQuery = useQuery({
    queryKey: ['state-overview', user?.id, activeConversationId],
    queryFn: ({ signal }) =>
      fetchStateOverview({ conversationId: activeConversationId, signal }),
    enabled: isAura && Boolean(user),
    retry: false,
  });

  const stateEventsQuery = useQuery({
    queryKey: ['state-events', user?.id, eventsLimit],
    queryFn: ({ signal }) =>
      fetchStateEvents({ limit: eventsLimit, offset: 0, signal }),
    enabled: isAura && Boolean(user),
    retry: false,
  });

  const invalidateAllWorkspaceQueries = useCallback(
    async (convId: string | null) => {
      await Promise.all([
        isAura
          ? queryClient.invalidateQueries({ queryKey: ['state-overview', user?.id] })
          : Promise.resolve(),
        isAura
          ? queryClient.invalidateQueries({ queryKey: ['state-events', user?.id] })
          : Promise.resolve(),
        queryClient.invalidateQueries({ queryKey: ['aura-conversations', user?.id] }),
        convId
          ? queryClient.invalidateQueries({
              queryKey: ['conversation-detail', user?.id, systemId, convId],
            })
          : Promise.resolve(),
      ]);
    },
    [isAura, queryClient, systemId, user?.id],
  );

  const attachToRunStream = useCallback(
    (
      runId: string,
      convId: string,
      startAfterSeq: number,
      initialAttempt = 1,
      initialStatus: 'pending' | 'running' = 'pending',
    ) => {
      if (streamingRunIdRef.current === runId) {
        return;
      }
      streamAbortRef.current?.abort();
      const ctrl = new AbortController();
      streamAbortRef.current = ctrl;
      streamingRunIdRef.current = runId;
      seenSeqRef.current = new Set();

      setActiveRunUi({
        runId,
        conversationId: convId,
        runStatus: initialStatus,
        queuedSinceMs: initialStatus === 'pending' ? Date.now() : null,
        stages: makeFreshStages(systemId),
        streamText: '',
        streamCitations: undefined,
        streamToolResults: undefined,
        isTruncated: false,
      });

      let currentAttemptSeen = initialAttempt;

      void streamRunEvents({
        runId,
        afterSeq: startAfterSeq,
        signal: ctrl.signal,
        onEvent: (packet: RunEventStreamPacket) => {
          if (seenSeqRef.current.has(packet.seq)) return;
          seenSeqRef.current.add(packet.seq);

          if (packet.attempt_number > currentAttemptSeen) {
            currentAttemptSeen = packet.attempt_number;
            setActiveRunUi((prev) =>
              prev && prev.runId === runId
                ? {
                    ...prev,
                    stages: makeFreshStages(systemId),
                    streamText: '',
                    streamCitations: undefined,
                    streamToolResults: undefined,
                  }
                : prev,
            );
          }

          if (packet.event_type === 'retry_started') {
            setThreadError(null);
            setActiveRunUi((prev) =>
              prev && prev.runId === runId
                ? {
                    ...prev,
                    runStatus: 'pending',
                    queuedSinceMs: Date.now(),
                    stages: makeFreshStages(systemId),
                    streamText: '',
                  }
                : prev,
            );
            return;
          }

          if (packet.event_type === 'stage_started' && packet.stage) {
            const stageKey = packet.stage as PipelineStageKey;
            if (STAGE_KEYS_SET.has(stageKey)) {
              setActiveRunUi((prev) =>
                prev && prev.runId === runId
                  ? {
                      ...prev,
                      runStatus: 'running',
                      queuedSinceMs: null,
                      stages: prev.stages.map((s) =>
                        s.key === stageKey
                          ? { ...s, status: 'active' }
                          : s.status === 'active'
                            ? { ...s, status: 'completed' }
                            : s,
                      ),
                    }
                  : prev,
              );
            }
            return;
          }

          if (packet.event_type === 'stage_completed' && packet.stage) {
            const stageKey = packet.stage as PipelineStageKey;
            const dur =
              typeof packet.payload?.duration_ms === 'number'
                ? packet.payload.duration_ms
                : undefined;
            if (STAGE_KEYS_SET.has(stageKey)) {
              setActiveRunUi((prev) =>
                prev && prev.runId === runId
                  ? {
                      ...prev,
                      stages: prev.stages.map((s) =>
                        s.key === stageKey
                          ? { ...s, status: 'completed', durationMs: dur }
                          : s,
                      ),
                    }
                  : prev,
              );
            }
            return;
          }

          if (packet.event_type === 'state_updated') {
            void Promise.all([
              queryClient.invalidateQueries({ queryKey: ['state-overview', user?.id, convId] }),
              queryClient.invalidateQueries({ queryKey: ['state-events', user?.id] }),
            ]);
            return;
          }

          if (packet.event_type === 'tool_result') {
            const extracted = extractToolResultsAndCitations([packet.payload], null);
            setActiveRunUi((prev) =>
              prev && prev.runId === runId
                ? {
                    ...prev,
                    streamToolResults:
                      extracted.toolResults.length > 0
                        ? [...(prev.streamToolResults ?? []), ...extracted.toolResults]
                        : prev.streamToolResults,
                    streamCitations:
                      extracted.citations.length > 0
                        ? extracted.citations
                        : prev.streamCitations,
                  }
                : prev,
            );
            return;
          }

          if (packet.event_type === 'text_delta') {
            const delta = String(packet.payload?.delta ?? '');
            if (delta) {
              setActiveRunUi((prev) =>
                prev && prev.runId === runId
                  ? { ...prev, runStatus: 'running', queuedSinceMs: null, streamText: prev.streamText + delta }
                  : prev,
              );
            }
            return;
          }

          if (
            packet.event_type === 'completed' ||
            packet.event_type === 'failed' ||
            packet.event_type === 'cancelled'
          ) {
            streamingRunIdRef.current = null;
            const asstId = packet.payload?.assistant_message_id
              ? String(packet.payload.assistant_message_id)
              : null;
            if (packet.event_type === 'failed') {
              setThreadError(
                String(packet.payload?.error_message || 'Turn execution failed.'),
              );
            }
            void (async () => {
              await invalidateAllWorkspaceQueries(convId);
              setOptimisticUserMsg(null);
              setActiveRunUi(null);
              if (asstId) {
                onSelectMessage(asstId);
              }
            })();
          }
        },
        onControlError: (_code, msg) => {
          streamingRunIdRef.current = null;
          setThreadError(msg);
          setActiveRunUi(null);
          void invalidateAllWorkspaceQueries(convId);
        },
      }).catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        streamingRunIdRef.current = null;
        setThreadError(err instanceof Error ? err.message : 'Run stream interrupted.');
        setActiveRunUi(null);
      });
    },
    [invalidateAllWorkspaceQueries, onSelectMessage, queryClient, systemId, user?.id],
  );

  const loadedConvSystem = conversationDetailQuery.data?.conversation.system_type;
  const conversationMatchesSystem =
    !activeConversationId || !loadedConvSystem || loadedConvSystem === systemId;
  const systemMismatchError =
    activeConversationId && loadedConvSystem && loadedConvSystem !== systemId
      ? `This conversation belongs to ${loadedConvSystem.toUpperCase()} and cannot be opened inside ${system.name}. Start a new chat or open /${loadedConvSystem}.`
      : null;

  // Reconnect automatically if loaded conversation has an active pending/running Run
  useEffect(() => {
    if (!activeConversationId || !conversationDetailQuery.data || !conversationMatchesSystem) return;
    const latestRun = [...conversationDetailQuery.data.runs]
      .reverse()
      .find((r) => r.status === 'pending' || r.status === 'running');
    if (latestRun && streamingRunIdRef.current !== latestRun.run_id) {
      void (async () => {
        try {
          const snap = await fetchRunSnapshot(latestRun.run_id);
          if (snap.status === 'pending' || snap.status === 'running') {
            attachToRunStream(snap.run_id, activeConversationId, 0, snap.attempt_count, snap.status);
          } else {
            await invalidateAllWorkspaceQueries(activeConversationId);
          }
        } catch {
          // ignore transient reconnect probe failure
        }
      })();
    }
  }, [
    activeConversationId,
    conversationDetailQuery.data,
    conversationMatchesSystem,
    attachToRunStream,
    invalidateAllWorkspaceQueries,
  ]);

  const submitTurnMutation = useMutation({
    mutationFn: async (textToSend: string) => {
      const idemKey =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      return submitAuraTurn({
        conversationId: activeConversationId,
        systemType: systemId,
        content: textToSend,
        selectedDocumentIds,
        taskId: isAura ? (stateOverviewQuery.data?.active_task?.id ?? null) : null,
        idempotencyKey: idemKey,
      });
    },
    onMutate: (textToSend) => {
      pendingCancelRequestedRef.current = false;
      setThreadError(null);
      setOptimisticUserMsg({
        id: `optimistic-user-${Date.now()}`,
        role: 'user',
        content: textToSend,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      });
      onDraftChange('');
    },
    onSuccess: (accepted) => {
      const targetConvId = accepted.conversation.id;
      if (activeConversationId !== targetConvId) {
        setSearchParams({ c: targetConvId }, { replace: true });
      }
      void queryClient.invalidateQueries({ queryKey: ['aura-conversations', user?.id] });
      void queryClient.invalidateQueries({
        queryKey: ['conversation-detail', user?.id, systemId, targetConvId],
      });
      if (pendingCancelRequestedRef.current) {
        pendingCancelRequestedRef.current = false;
        stopMutation.mutate(accepted.run_id);
        return;
      }
      attachToRunStream(
        accepted.run_id,
        targetConvId,
        accepted.idempotent_replay ? 0 : Math.max(0, accepted.last_event_seq - 1),
        accepted.attempt_count,
      );
    },
    onError: (err, originalDraft) => {
      pendingCancelRequestedRef.current = false;
      setOptimisticUserMsg(null);
      onDraftChange(originalDraft);
      setThreadError(
        err instanceof ApiRequestError ? err.message : 'Unable to send message.',
      );
    },
  });

  const stopMutation = useMutation({
    mutationFn: (runId: string) => cancelRun(runId),
    onSuccess: (res) => {
      const convId = activeRunUi?.conversationId ?? searchParams.get('c') ?? activeConversationId;
      if (res.status === 'cancelled') {
        streamAbortRef.current?.abort();
        streamingRunIdRef.current = null;
        if (convId) {
          void invalidateAllWorkspaceQueries(convId);
        } else {
          void queryClient.invalidateQueries({ queryKey: ['conversation-detail', user?.id] });
          void queryClient.invalidateQueries({ queryKey: ['aura-conversations', user?.id] });
        }
        setActiveRunUi(null);
        setOptimisticUserMsg(null);
      }
    },
    onError: (err) => {
      setThreadError(err instanceof ApiRequestError ? err.message : 'Unable to stop generation.');
    },
  });

  const retryMutation = useMutation({
    mutationFn: (runId: string) => retryRun(runId),
    onSuccess: (snap) => {
      setThreadError(null);
      const convId = snap.conversation_id ?? activeConversationId ?? '';
      if (convId) {
        void queryClient.invalidateQueries({
          queryKey: ['conversation-detail', user?.id, systemId, convId],
        });
        attachToRunStream(snap.run_id, convId, Math.max(0, snap.last_event_seq - 1), snap.attempt_count);
      }
    },
    onError: (err) => {
      setThreadError(err instanceof ApiRequestError ? err.message : 'Retry failed.');
    },
  });

  const deleteConvMutation = useMutation({
    mutationFn: (convId: string) => deleteConversation(convId),
    onSuccess: async (_, deletedId) => {
      streamAbortRef.current?.abort();
      streamingRunIdRef.current = null;
      setActiveRunUi(null);
      setOptimisticUserMsg(null);
      onSelectMessage(null);
      setThreadError(null);
      queryClient.removeQueries({ queryKey: ['conversation-detail', user?.id, systemId, deletedId] });
      if (user?.id) {
        broadcastAuraSync({ type: 'conversation_deleted', userId: user.id, conversationId: deletedId });
      }
      await invalidateAllWorkspaceQueries(null);
      setSearchParams({}, { replace: true });
    },
  });

  const savePreferenceMutation = useMutation({
    mutationFn: async (payload: PreferenceDialogSubmitPayload) => {
      if (payload.mode === 'edit' && payload.itemId) {
        return updateManualPreference(payload.itemId, {
          expected_revision: payload.expectedRevision ?? 1,
          value: payload.value,
          scope: payload.scope,
          conversation_id: payload.scope === 'task' ? activeConversationId : undefined,
          task_id: payload.scope === 'task' ? payload.taskId : undefined,
          change_reason: payload.changeReason,
        });
      }
      return createManualPreference({
        field_key: payload.fieldKey,
        value: payload.value,
        scope: payload.scope,
        conversation_id: activeConversationId,
        task_id: payload.scope === 'task' ? payload.taskId : null,
        change_reason: payload.changeReason,
      });
    },
    onSuccess: async () => {
      setPrefDialogMode(null);
      setEditingItem(null);
      setLatestConflictItem(null);
      setPrefDialogError(null);
      setIsRevisionConflict(false);
      await invalidateAllWorkspaceQueries(activeConversationId);
      if (user?.id) {
        broadcastAuraSync({ type: 'state_changed', userId: user.id, conversationId: activeConversationId });
      }
    },
    onError: (err) => {
      if (err instanceof ApiRequestError) {
        setPrefDialogError(err.message);
        setIsRevisionConflict(err.status === 409 && err.code === 'REVISION_CONFLICT');
      } else {
        setPrefDialogError('Failed to save preference.');
        setIsRevisionConflict(false);
      }
    },
  });

  const forgetMutation = useMutation({
    mutationFn: (item: StateItemViewModel) => forgetPreferenceItem(item.id, item.revision),
    onSuccess: async () => {
      setForgetTarget(null);
      setForgetError(null);
      await invalidateAllWorkspaceQueries(activeConversationId);
      if (user?.id) {
        broadcastAuraSync({ type: 'state_changed', userId: user.id, conversationId: activeConversationId });
      }
    },
    onError: (err) => {
      setForgetError(
        err instanceof ApiRequestError ? err.message : 'Unable to forget preference.',
      );
    },
  });

  const startTaskMutation = useMutation({
    mutationFn: async (goal: string) => {
      let targetConvId = activeConversationId;
      if (!targetConvId) {
        const created = await createConversation({
          system_type: 'aura',
          title: goal.slice(0, 80),
        });
        targetConvId = created.id;
        setSearchParams({ c: created.id }, { replace: true });
      }
      return startConversationTask(targetConvId, goal);
    },
    onSuccess: async () => {
      setStartTaskOpen(false);
      setStartTaskError(null);
      await invalidateAllWorkspaceQueries(activeConversationId);
      if (user?.id) {
        broadcastAuraSync({ type: 'state_changed', userId: user.id, conversationId: activeConversationId });
      }
    },
    onError: (err) => {
      setStartTaskError(err instanceof ApiRequestError ? err.message : 'Unable to start task.');
    },
  });

  const endTaskMutation = useMutation({
    mutationFn: (taskId: string) => endConversationTask(taskId),
    onSuccess: async () => {
      await invalidateAllWorkspaceQueries(activeConversationId);
      if (user?.id) {
        broadcastAuraSync({ type: 'state_changed', userId: user.id, conversationId: activeConversationId });
      }
    },
  });

  async function handleReloadLatestConflict() {
    const refreshed = await fetchStateOverview({ conversationId: activeConversationId });
    queryClient.setQueryData(['state-overview', user?.id, activeConversationId], refreshed);
    if (editingItem) {
      const updatedRaw = refreshed.items.find((it) => it.id === editingItem.id);
      if (updatedRaw) {
        const mapped = mapApiStateItemToViewModel(updatedRaw);
        setEditingItem(mapped);
        setLatestConflictItem(mapped);
        setPrefDialogError(null);
        setIsRevisionConflict(false);
      } else {
        setPrefDialogError('This preference was forgotten or superseded. Reopen to add a new one.');
        setIsRevisionConflict(false);
      }
    }
  }

  const mergedDetail = useMemo(() => {
    const base = conversationDetailQuery.data;
    if (!base) return null;
    if (olderMessages.length === 0 && olderRuns.length === 0) return base;

    const msgMap = new Map<string, ApiMessageItem>();
    for (const m of olderMessages) msgMap.set(m.id, m);
    for (const m of base.messages) msgMap.set(m.id, m);
    const messages = Array.from(msgMap.values()).sort((a, b) => a.sequence_num - b.sequence_num);

    const runMap = new Map<string, ApiRunSummary>();
    for (const r of olderRuns) runMap.set(r.run_id, r);
    for (const r of base.runs) runMap.set(r.run_id, r);
    const runs = Array.from(runMap.values()).sort((a, b) =>
      a.created_at.localeCompare(b.created_at),
    );

    return {
      ...base,
      messages,
      runs,
      oldest_loaded_seq: messages[0]?.sequence_num ?? base.oldest_loaded_seq ?? null,
    };
  }, [conversationDetailQuery.data, olderMessages, olderRuns]);

  const hasOlderMessages = Boolean(
    conversationMatchesSystem &&
      (hasOlderOverride !== null ? hasOlderOverride : mergedDetail?.has_older_messages),
  );

  async function handleLoadOlderMessages() {
    if (!activeConversationId || loadingOlderMessages || !mergedDetail) return;
    const oldestSeq = mergedDetail.oldest_loaded_seq ?? mergedDetail.messages[0]?.sequence_num ?? null;
    if (!oldestSeq || oldestSeq <= 1) {
      setHasOlderOverride(false);
      return;
    }
    setLoadingOlderMessages(true);
    try {
      const olderPage = await fetchConversationDetail(activeConversationId, undefined, {
        limit: 50,
        beforeSeq: oldestSeq,
      });
      setOlderMessages((prev) => [...olderPage.messages, ...prev]);
      setOlderRuns((prev) => [...olderPage.runs, ...prev]);
      setHasOlderOverride(Boolean(olderPage.has_older_messages));
    } catch (err) {
      setThreadError(err instanceof ApiRequestError ? err.message : 'Failed to load older messages.');
    } finally {
      setLoadingOlderMessages(false);
    }
  }

  const mappedThread = useMemo(() => {
    if (!mergedDetail || !conversationMatchesSystem) {
      return {
        messages: [] as ChatMessageViewModel[],
        turnOptions: [] as Array<{ messageId: string; label: string }>,
      };
    }
    return mapConversationToMessages(mergedDetail);
  }, [mergedDetail, conversationMatchesSystem]);

  const visibleMessages = useMemo(() => {
    const list = [...mappedThread.messages];
    if (
      optimisticUserMsg &&
      !list.some((m) => m.role === 'user' && m.content === optimisticUserMsg.content)
    ) {
      list.push(optimisticUserMsg);
    }
    if (activeRunUi && activeRunUi.conversationId === activeConversationId) {
      const filtered = list.filter(
        (m) => !(m.role === 'assistant' && m.runId === activeRunUi.runId),
      );
      if (activeRunUi.streamText) {
        filtered.push({
          id: `streaming-${activeRunUi.runId}`,
          role: 'assistant',
          content: activeRunUi.streamText,
          timestamp: 'Streaming',
          toolResults: activeRunUi.streamToolResults,
          citations: activeRunUi.streamCitations,
          isTruncated: activeRunUi.isTruncated,
        });
      }
      return filtered;
    }
    return list;
  }, [mappedThread.messages, optimisticUserMsg, activeRunUi, activeConversationId]);

  const decisionMessages = useMemo(
    () => mappedThread.messages.filter((m) => m.role === 'assistant' && m.decisionRecord),
    [mappedThread.messages],
  );
  const latestDecisionMessageId =
    decisionMessages.length > 0 ? decisionMessages[decisionMessages.length - 1].id : null;

  const activeDecisionRecord = useMemo(() => {
    if (decisionMessages.length === 0) return null;
    if (selectedMessageId) {
      const found = decisionMessages.find((m) => m.id === selectedMessageId);
      if (found?.decisionRecord) return found.decisionRecord;
    }
    return decisionMessages[decisionMessages.length - 1]?.decisionRecord ?? null;
  }, [decisionMessages, selectedMessageId]);

  const isLatestTurn =
    !activeDecisionRecord ||
    !latestDecisionMessageId ||
    activeDecisionRecord.messageId === latestDecisionMessageId;

  const stateItems = useMemo(
    () => (stateOverviewQuery.data?.items ?? []).map(mapApiStateItemToViewModel),
    [stateOverviewQuery.data],
  );
  const changeEvents = useMemo(
    () => (stateEventsQuery.data?.items ?? []).map(mapApiStateEventToViewModel),
    [stateEventsQuery.data],
  );
  const activeTask = useMemo(
    () => mapApiTaskToViewModel(stateOverviewQuery.data?.active_task ?? null),
    [stateOverviewQuery.data],
  );

  const conversationAccessError =
    activeConversationId &&
    conversationDetailQuery.error instanceof ApiRequestError &&
    (conversationDetailQuery.error.status === 404 || conversationDetailQuery.error.status === 403)
      ? conversationDetailQuery.error
      : null;

  const systemReady = Boolean(
    readinessQuery.data?.data.status === 'ready' &&
      readinessQuery.data.data.chat_ready &&
      conversationMatchesSystem &&
      !conversationAccessError,
  );
  const availabilityNotice = conversationAccessError
    ? 'This conversation was deleted or is inaccessible. Start a new chat to continue.'
    : systemMismatchError
      ? systemMismatchError
      : readinessQuery.isLoading
        ? 'Checking runtime readiness (/api/health/ready)...'
        : readinessQuery.isError
          ? 'Unable to verify backend readiness.'
          : readinessQuery.data?.data.chat_availability_detail ||
            `${system.name} chat is unavailable until database, Ollama, and embeddings are ready.`;

  const isGenerating = Boolean(
    submitTurnMutation.isPending ||
      retryMutation.isPending ||
      (activeRunUi && activeRunUi.conversationId === activeConversationId),
  );

  const workerCheck = readinessQuery.data?.data.checks.worker;
  const elapsedQueuedMs =
    activeRunUi && activeRunUi.runStatus === 'pending' && activeRunUi.queuedSinceMs
      ? Math.max(0, queuedTickMs - activeRunUi.queuedSinceMs)
      : 0;
  const runStatusLabel = activeRunUi
    ? activeRunUi.runStatus === 'pending'
      ? 'Queued (waiting for background worker)...'
      : `Processing ${system.name} pipeline...`
    : retryMutation.isPending
      ? 'Starting retry...'
      : submitTurnMutation.isPending
        ? 'Submitting turn...'
        : null;
  const workerWarning =
    activeRunUi &&
    activeRunUi.conversationId === activeConversationId &&
    activeRunUi.runStatus === 'pending' &&
    (workerCheck?.status === 'unavailable' ||
      (workerCheck?.active_workers === 0 && elapsedQueuedMs >= 8000) ||
      elapsedQueuedMs >= 15000)
      ? 'Run has been queued waiting for an idle background worker. Start the worker process (`python -m app.worker`), refresh readiness, or click Stop.'
      : null;

  function handleRetryThread(messageId?: string) {
    if (messageId) {
      const msg = mappedThread.messages.find((m) => m.id === messageId);
      if (msg?.runId) {
        retryMutation.mutate(msg.runId);
        return;
      }
    }
    const failedRun = [...(mergedDetail?.runs ?? [])]
      .reverse()
      .find((r) => r.status === 'failed' || r.status === 'cancelled');
    if (failedRun) {
      retryMutation.mutate(failedRun.run_id);
    }
  }

  function handleToggleDocument(docId: string) {
    setDocumentSelectionNotice(null);
    setSelectedDocumentIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId],
    );
  }

  const stateErrorMessage =
    stateOverviewQuery.error instanceof ApiRequestError ? stateOverviewQuery.error.message : null;
  const inspectorOpen = isDesktop ? desktopInspectorOpen : mobileInspectorOpen;

  function handleToggleInspector() {
    if (isDesktop) {
      setDesktopInspectorOpen((prev) => !prev);
    } else {
      setMobileInspectorOpen((prev) => !prev);
    }
  }

  const s4ProfileData = useMemo(() => {
    if (!isS4) return null;
    const conv = conversationMatchesSystem ? conversationDetailQuery.data?.conversation : undefined;
    const frozen = conv?.s4_profile_snapshot;
    if (frozen && typeof frozen === 'object') {
      return {
        mode: 'frozen' as const,
        hash: conv.s4_profile_version_hash ?? null,
        snapshot: frozen as Record<string, unknown>,
      };
    }
    const accountProf = s4ControlsQuery.data?.s4_profile_json;
    if (accountProf && typeof accountProf === 'object') {
      return {
        mode: 'preview' as const,
        hash: null,
        snapshot: accountProf as Record<string, unknown>,
      };
    }
    return null;
  }, [isS4, conversationMatchesSystem, conversationDetailQuery.data?.conversation, s4ControlsQuery.data]);

  const s4Banner = s4ProfileData ? (
    <div
      data-testid="s4-fixed-profile-banner"
      className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 bg-surface-subtle/70 px-4 py-2 text-xs sm:px-6"
    >
      <div className="flex flex-wrap items-center gap-2 min-w-0">
        <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
        <span className="font-semibold text-foreground">
          {s4ProfileData.mode === 'frozen'
            ? 'Frozen S4 Profile Snapshot:'
            : 'Next S4 Conversation Profile:'}
        </span>
        <span className="rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-[11px] text-foreground">
          length={String(s4ProfileData.snapshot.answer_length ?? 'balanced')} · level=
          {String(s4ProfileData.snapshot.knowledge_level ?? 'intermediate')} · lang=
          {String(s4ProfileData.snapshot.language ?? 'en')} · style=
          {String(s4ProfileData.snapshot.example_style ?? 'code_first')}
        </span>
        {s4ProfileData.hash && (
          <span
            data-testid="s4-profile-hash"
            className="font-mono text-[11px] text-muted-foreground"
            title={s4ProfileData.hash}
          >
            v:{s4ProfileData.hash.slice(0, 12)}
          </span>
        )}
      </div>
      <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
        <span>Settings edits apply to new S4 threads only.</span>
        <Link to="/settings" className="font-medium text-primary hover:underline">
          Edit in Settings
        </Link>
      </div>
    </div>
  ) : null;

  const unavailableThreadBanner = conversationAccessError ? (
    <div
      role="alert"
      data-testid="conversation-unavailable-banner"
      className="flex flex-wrap items-center justify-between gap-2 border-b border-destructive-border bg-destructive-soft px-4 py-2.5 text-xs text-destructive sm:px-6"
    >
      <span className="flex items-center gap-2 font-medium">
        <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span>
          This conversation was deleted or is not accessible with your current account.
        </span>
      </span>
      <Button
        type="button"
        size="sm"
        variant="outline"
        onClick={() => setSearchParams({}, { replace: true })}
        className="h-7 rounded-lg px-2.5 text-[11px]"
      >
        Start new chat
      </Button>
    </div>
  ) : null;

  return (
    <div className="flex min-h-0 min-w-0 flex-1">
      <ChatWorkspace
        system={system}
        draft={draft}
        onDraftChange={handleDraftChange}
        messages={visibleMessages}
        selectedMessageId={activeDecisionRecord?.messageId ?? selectedMessageId}
        onSelectMessage={(id) => {
          onSelectMessage(id);
          if (isAura) setInspectorTab('this-response');
        }}
        showInspectorToggle={isAura}
        inspectorOpen={isAura && inspectorOpen}
        onToggleInspector={handleToggleInspector}
        inspectorToggleRef={inspectorToggleRef}
        processingStages={
          activeRunUi && activeRunUi.conversationId === activeConversationId
            ? activeRunUi.stages
            : []
        }
        isLoading={Boolean(activeConversationId) && conversationDetailQuery.isLoading}
        isGenerating={isGenerating}
        runStatusLabel={runStatusLabel}
        workerWarning={workerWarning}
        onRefreshReadiness={() => void readinessQuery.refetch()}
        hasOlderMessages={hasOlderMessages}
        loadingOlderMessages={loadingOlderMessages}
        onLoadOlderMessages={() => void handleLoadOlderMessages()}
        documentSelectionNotice={documentSelectionNotice}
        onDismissDocumentNotice={() => setDocumentSelectionNotice(null)}
        threadError={
          systemMismatchError ??
          threadError ??
          (!conversationAccessError && conversationDetailQuery.error instanceof ApiRequestError
            ? conversationDetailQuery.error.message
            : null)
        }
        topBanner={
          unavailableThreadBanner || s4Banner ? (
            <>
              {unavailableThreadBanner}
              {s4Banner}
            </>
          ) : null
        }
        onRetryThread={handleRetryThread}
        onStopGenerating={() => {
          if (activeRunUi) {
            stopMutation.mutate(activeRunUi.runId);
          } else if (submitTurnMutation.isPending) {
            pendingCancelRequestedRef.current = true;
          }
        }}
        submissionDisabled={!systemReady}
        availabilityNotice={availabilityNotice}
        availableDocuments={documentsQuery.data?.documents ?? []}
        selectedDocumentIds={selectedDocumentIds}
        onToggleDocument={handleToggleDocument}
        conversationTitle={
          conversationMatchesSystem ? (conversationDetailQuery.data?.conversation.title ?? null) : null
        }
        onDeleteConversation={
          activeConversationId && conversationMatchesSystem
            ? () => deleteConvMutation.mutate(activeConversationId)
            : undefined
        }
        deletingConversation={deleteConvMutation.isPending}
        onSendMessage={(explicitText) => {
          if (!systemReady || isGenerating) return;
          const textToSend = explicitText ?? draftRef.current;
          if (!textToSend.trim()) return;
          submitTurnMutation.mutate(textToSend);
        }}
      />

      {isAura && (
        <>
          <AuraInspector
            open={inspectorOpen}
            onCloseMobile={() => setMobileInspectorOpen(false)}
            toggleTriggerRef={inspectorToggleRef}
            activeTab={inspectorTab}
            onTabChange={setInspectorTab}
            stateItems={stateItems}
            decisionRecord={activeDecisionRecord}
            turnOptions={mappedThread.turnOptions}
            onSelectTurn={(msgId) => onSelectMessage(msgId)}
            isLatestTurn={isLatestTurn}
            onReturnToLatest={() => onSelectMessage(latestDecisionMessageId)}
            changeEvents={changeEvents}
            eventsTotal={stateEventsQuery.data?.total ?? 0}
            hasActiveTask={Boolean(activeTask)}
            activeTaskGoal={activeTask?.goal ?? null}
            stateCaptureEnabled={stateOverviewQuery.data?.state_capture_enabled ?? true}
            loadingState={stateOverviewQuery.isLoading}
            stateErrorMessage={stateErrorMessage}
            controlsDisabled={false}
            endingTask={endTaskMutation.isPending}
            onAddPreference={() => {
              setEditingItem(null);
              setLatestConflictItem(null);
              setPrefDialogError(null);
              setIsRevisionConflict(false);
              setPrefDialogMode('create');
            }}
            onEditItem={(item) => {
              setEditingItem(item);
              setLatestConflictItem(null);
              setPrefDialogError(null);
              setIsRevisionConflict(false);
              setPrefDialogMode('edit');
            }}
            onForgetItem={(item) => {
              setForgetError(null);
              setForgetTarget(item);
            }}
            onStartTask={() => {
              setStartTaskError(null);
              setStartTaskOpen(true);
            }}
            onEndTask={() => {
              if (activeTask) {
                endTaskMutation.mutate(activeTask.id);
              }
            }}
            onLoadMoreEvents={() => setEventsLimit((prev) => prev + 25)}
          />

          <AddOrEditPreferenceDialog
            open={prefDialogMode !== null}
            mode={prefDialogMode ?? 'create'}
            initialItem={editingItem}
            activeTask={activeTask}
            submitting={savePreferenceMutation.isPending}
            errorMessage={prefDialogError}
            isRevisionConflict={isRevisionConflict}
            latestConflictItem={latestConflictItem}
            onReloadLatest={handleReloadLatestConflict}
            onClose={() => {
              setPrefDialogMode(null);
              setEditingItem(null);
              setLatestConflictItem(null);
              setPrefDialogError(null);
              setIsRevisionConflict(false);
            }}
            onSubmit={(payload) => savePreferenceMutation.mutate(payload)}
          />

          <ForgetPreferenceDialog
            item={forgetTarget}
            submitting={forgetMutation.isPending}
            errorMessage={forgetError}
            onClose={() => {
              setForgetTarget(null);
              setForgetError(null);
            }}
            onConfirm={(item) => forgetMutation.mutate(item)}
          />

          <StartTaskDialog
            open={startTaskOpen}
            submitting={startTaskMutation.isPending}
            errorMessage={startTaskError}
            onClose={() => {
              setStartTaskOpen(false);
              setStartTaskError(null);
            }}
            onSubmit={(goal) => startTaskMutation.mutate(goal)}
          />
        </>
      )}
    </div>
  );
}
