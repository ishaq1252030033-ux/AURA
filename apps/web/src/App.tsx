import { lazy, Suspense, useCallback, useRef, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router';

import { AuthProvider, useAuth } from '@/components/auth/AuthContext';
import { RequireAuth } from '@/components/auth/RequireAuth';
import { AppShell } from '@/components/layout/AppShell';
import { NotFoundView } from '@/components/layout/RouteErrorBoundary';
import { ThemeProvider } from '@/components/layout/ThemeProvider';
import { Button } from '@/components/ui/button';
import { AccessibleDialog } from '@/components/ui/dialog';
import { SYSTEM_CONFIGS } from '@/lib/systems';
import { ChatPage } from '@/pages/ChatPage';
import { LoginPage } from '@/pages/LoginPage';
import { RegisterPage } from '@/pages/RegisterPage';
import type { SystemId } from '@/types/aura';

const LazyEvaluationPage = lazy(() =>
  import('@/pages/EvaluationPage').then((m) => ({ default: m.EvaluationPage })),
);
const LazyDocumentsPage = lazy(() =>
  import('@/pages/DocumentsPage').then((m) => ({ default: m.DocumentsPage })),
);
const LazySettingsPage = lazy(() =>
  import('@/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })),
);

const LazyPreviewPage = import.meta.env.DEV
  ? lazy(() => import('@/dev/PreviewPage'))
  : null;

const INITIAL_DRAFTS: Record<SystemId, string> = {
  aura: '',
  s1: '',
  s2: '',
  s3: '',
  s4: '',
};

function resolveActiveChatSystem(pathname: string): SystemId {
  if (pathname === '/s1') return 's1';
  if (pathname === '/s2') return 's2';
  if (pathname === '/s3') return 's3';
  if (pathname === '/s4') return 's4';
  return 'aura';
}

interface WorkspaceRoutesProps {
  drafts: Record<SystemId, string>;
  onUpdateDraft: (systemId: SystemId, next: string) => void;
  selectedMessageId: string | null;
  onSelectMessage: (id: string | null) => void;
  discardPromptSystem: SystemId | null;
  onDiscardPromptSystemChange: (systemId: SystemId | null) => void;
  onPerformReset: (systemId: SystemId) => void;
  onNewChat: () => void;
  newChatBtnRef: React.RefObject<HTMLButtonElement | null>;
}

function WorkspaceRoutes({
  drafts,
  onUpdateDraft,
  selectedMessageId,
  onSelectMessage,
  discardPromptSystem,
  onDiscardPromptSystemChange,
  onPerformReset,
  onNewChat,
  newChatBtnRef,
}: WorkspaceRoutesProps) {
  return (
    <>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />

        {import.meta.env.DEV && LazyPreviewPage && (
          <Route
            path="/preview"
            element={
              <AppShell onNewChat={onNewChat} newChatTriggerRef={newChatBtnRef}>
                <Suspense
                  fallback={
                    <div className="p-6 text-sm text-muted-foreground">
                      Loading component preview...
                    </div>
                  }
                >
                  <LazyPreviewPage />
                </Suspense>
              </AppShell>
            }
          />
        )}

        <Route
          path="*"
          element={
            <RequireAuth>
              <AppShell onNewChat={onNewChat} newChatTriggerRef={newChatBtnRef}>
                <Routes>
                  <Route path="/" element={<Navigate to="/aura" replace />} />
                  <Route
                    path="/aura"
                    element={
                      <ChatPage
                        systemId="aura"
                        draft={drafts.aura}
                        onDraftChange={(next) => onUpdateDraft('aura', next)}
                        selectedMessageId={selectedMessageId}
                        onSelectMessage={onSelectMessage}
                      />
                    }
                  />
                  <Route
                    path="/s1"
                    element={
                      <ChatPage
                        systemId="s1"
                        draft={drafts.s1}
                        onDraftChange={(next) => onUpdateDraft('s1', next)}
                        selectedMessageId={selectedMessageId}
                        onSelectMessage={onSelectMessage}
                      />
                    }
                  />
                  <Route
                    path="/s2"
                    element={
                      <ChatPage
                        systemId="s2"
                        draft={drafts.s2}
                        onDraftChange={(next) => onUpdateDraft('s2', next)}
                        selectedMessageId={selectedMessageId}
                        onSelectMessage={onSelectMessage}
                      />
                    }
                  />
                  <Route
                    path="/s3"
                    element={
                      <ChatPage
                        systemId="s3"
                        draft={drafts.s3}
                        onDraftChange={(next) => onUpdateDraft('s3', next)}
                        selectedMessageId={selectedMessageId}
                        onSelectMessage={onSelectMessage}
                      />
                    }
                  />
                  <Route
                    path="/s4"
                    element={
                      <ChatPage
                        systemId="s4"
                        draft={drafts.s4}
                        onDraftChange={(next) => onUpdateDraft('s4', next)}
                        selectedMessageId={selectedMessageId}
                        onSelectMessage={onSelectMessage}
                      />
                    }
                  />
                  <Route
                    path="/evaluation"
                    element={
                      <Suspense
                        fallback={
                          <div className="flex flex-1 items-center justify-center p-8 text-xs text-muted-foreground">
                            Loading Evaluation workspace…
                          </div>
                        }
                      >
                        <LazyEvaluationPage />
                      </Suspense>
                    }
                  />
                  <Route
                    path="/documents"
                    element={
                      <Suspense
                        fallback={
                          <div className="flex flex-1 items-center justify-center p-8 text-xs text-muted-foreground">
                            Loading Documents workspace…
                          </div>
                        }
                      >
                        <LazyDocumentsPage />
                      </Suspense>
                    }
                  />
                  <Route
                    path="/settings"
                    element={
                      <Suspense
                        fallback={
                          <div className="flex flex-1 items-center justify-center p-8 text-xs text-muted-foreground">
                            Loading Settings…
                          </div>
                        }
                      >
                        <LazySettingsPage />
                      </Suspense>
                    }
                  />
                  <Route path="*" element={<NotFoundView />} />
                </Routes>
              </AppShell>
            </RequireAuth>
          }
        />
      </Routes>

      <AccessibleDialog
        open={discardPromptSystem !== null}
        onClose={() => onDiscardPromptSystemChange(null)}
        title="Discard unsent draft?"
        description={
          discardPromptSystem
            ? `Starting a new chat clears your unsent local draft for ${SYSTEM_CONFIGS[discardPromptSystem].name}. No backend conversation has been created.`
            : undefined
        }
        returnFocusRef={newChatBtnRef}
      >
        <div className="flex justify-end gap-2">
          <Button
            variant="outline"
            size="sm"
            data-autofocus
            onClick={() => onDiscardPromptSystemChange(null)}
          >
            Keep draft
          </Button>
          <Button
            variant="destructive"
            size="sm"
            onClick={() => {
              if (discardPromptSystem) onPerformReset(discardPromptSystem);
            }}
          >
            Discard draft
          </Button>
        </div>
      </AccessibleDialog>
    </>
  );
}

function WorkspaceRouter() {
  const { user } = useAuth();
  const accountKey = user?.id ?? 'anonymous';
  const location = useLocation();
  const navigate = useNavigate();
  const [draftsByAccount, setDraftsByAccount] = useState<Record<string, Record<SystemId, string>>>({});
  const [selectedMessageId, setSelectedMessageId] = useState<string | null>(null);
  const [discardPromptSystem, setDiscardPromptSystem] = useState<SystemId | null>(null);
  const newChatBtnRef = useRef<HTMLButtonElement>(null);

  const activeSystem = resolveActiveChatSystem(location.pathname);
  const drafts = draftsByAccount[accountKey] ?? INITIAL_DRAFTS;

  function updateDraft(systemId: SystemId, next: string) {
    setDraftsByAccount((prev) => ({
      ...prev,
      [accountKey]: {
        ...(prev[accountKey] ?? INITIAL_DRAFTS),
        [systemId]: next,
      },
    }));
  }

  function performReset(systemId: SystemId) {
    updateDraft(systemId, '');
    setSelectedMessageId(null);
    setDiscardPromptSystem(null);
    navigate(`/${systemId}`, { replace: false });
  }

  function handleNewChat() {
    const currentDraft = drafts[activeSystem];
    if (currentDraft.trim().length > 0) {
      setDiscardPromptSystem(activeSystem);
      return;
    }
    performReset(activeSystem);
  }

  return (
    <WorkspaceRoutes
      drafts={drafts}
      onUpdateDraft={updateDraft}
      selectedMessageId={selectedMessageId}
      onSelectMessage={setSelectedMessageId}
      discardPromptSystem={discardPromptSystem}
      onDiscardPromptSystemChange={setDiscardPromptSystem}
      onPerformReset={performReset}
      onNewChat={handleNewChat}
      newChatBtnRef={newChatBtnRef}
    />
  );
}

function AuthenticatedAppShell() {
  const [authGeneration, setAuthGeneration] = useState(0);

  const handleSessionCleared = useCallback(() => {
    setAuthGeneration((g) => g + 1);
  }, []);

  return (
    <AuthProvider onSessionCleared={handleSessionCleared}>
      <WorkspaceRouter key={authGeneration} />
    </AuthProvider>
  );
}

export function App() {
  return (
    <ThemeProvider>
      <BrowserRouter>
        <AuthenticatedAppShell />
      </BrowserRouter>
    </ThemeProvider>
  );
}

export default App;
