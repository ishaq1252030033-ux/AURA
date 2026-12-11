import { useQueryClient } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import {
  fetchCurrentSession,
  loginAccount,
  logoutAccount,
  registerAccount,
  type AuthSessionPayload,
  type AuthUser,
} from '@/api/auth';
import {
  ApiRequestError,
  clearCsrfToken,
  registerUnauthorizedHandler,
  setCsrfToken,
} from '@/api/client';
import { broadcastAuraSync, subscribeAuraSync } from '@/lib/crossTabSync';

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated' | 'error';

export interface AuthContextValue {
  status: AuthStatus;
  user: AuthUser | null;
  sessionExpiresAt: string | null;
  sessionIdleExpiresAt: string | null;
  bootstrapError: string | null;
  noticeMessage: string | null;
  clearNotice: () => void;
  refreshSession: () => Promise<void>;
  signIn: (username: string, password: string) => Promise<AuthUser>;
  signUp: (username: string, password: string) => Promise<AuthUser>;
  signOut: () => Promise<void>;
  applyAuthenticatedUser: (user: AuthUser) => void;
  completeAccountDeleted: (csrfToken: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function isHealthQueryKey(queryKey: readonly unknown[]): boolean {
  return queryKey[0] === 'api-health' || queryKey[0] === 'api-readiness';
}

export interface AuthProviderProps {
  children: ReactNode;
  onSessionCleared?: () => void;
}

export function AuthProvider({ children, onSessionCleared }: AuthProviderProps) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<AuthUser | null>(null);
  const [sessionExpiresAt, setSessionExpiresAt] = useState<string | null>(null);
  const [sessionIdleExpiresAt, setSessionIdleExpiresAt] = useState<string | null>(null);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [noticeMessage, setNoticeMessage] = useState<string | null>(null);

  const currentUserIdRef = useRef<string | null>(null);
  const onSessionClearedRef = useRef(onSessionCleared);
  onSessionClearedRef.current = onSessionCleared;

  const purgePrivateCache = useCallback(() => {
    queryClient.removeQueries({
      predicate: (query) => !isHealthQueryKey(query.queryKey),
    });
    onSessionClearedRef.current?.();
  }, [queryClient]);

  const applySessionPayload = useCallback(
    (payload: AuthSessionPayload) => {
      const prevUserId = currentUserIdRef.current;
      const nextUserId = payload.user.id;
      if (prevUserId !== null && prevUserId !== nextUserId) {
        purgePrivateCache();
      }
      currentUserIdRef.current = nextUserId;
      setUser(payload.user);
      setSessionExpiresAt(payload.session_expires_at);
      setSessionIdleExpiresAt(payload.session_idle_expires_at);
      setBootstrapError(null);
      setNoticeMessage(null);
      setStatus('authenticated');
      setCsrfToken(payload.csrf_token);
    },
    [purgePrivateCache],
  );

  const transitionToSignedOut = useCallback(
    (notice?: string) => {
      currentUserIdRef.current = null;
      setUser(null);
      setSessionExpiresAt(null);
      setSessionIdleExpiresAt(null);
      setBootstrapError(null);
      setNoticeMessage(notice ?? null);
      setStatus('unauthenticated');
      purgePrivateCache();
    },
    [purgePrivateCache],
  );

  const refreshSession = useCallback(async () => {
    setStatus((prev) => (prev === 'authenticated' ? prev : 'loading'));
    setBootstrapError(null);
    try {
      const payload = await fetchCurrentSession();
      applySessionPayload(payload);
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 401) {
        clearCsrfToken();
        transitionToSignedOut();
        return;
      }
      const message =
        error instanceof Error
          ? error.message
          : 'Unable to verify authentication status with the AURA backend.';
      setBootstrapError(message);
      setStatus('error');
    }
  }, [applySessionPayload, transitionToSignedOut]);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      clearCsrfToken();
      transitionToSignedOut('Your session has expired or was signed out. Please sign in again.');
    });
    return () => {
      registerUnauthorizedHandler(null);
    };
  }, [transitionToSignedOut]);

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  // Keep session, preferences, conversations, and documents consistent across open tabs
  useEffect(() => {
    const unsubscribe = subscribeAuraSync((msg) => {
      if (msg.type === 'auth_changed') {
        void refreshSession();
        return;
      }
      const activeId = currentUserIdRef.current;
      if (!activeId || msg.userId !== activeId) return;

      if (msg.type === 'preferences_cleared') {
        void queryClient.invalidateQueries({ queryKey: ['settings-controls', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['state-overview', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['state-events', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['conversation-detail', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['aura-conversations', activeId] });
      } else if (msg.type === 'state_changed') {
        void queryClient.invalidateQueries({ queryKey: ['state-overview', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['state-events', activeId] });
      } else if (msg.type === 's4_updated') {
        void queryClient.invalidateQueries({ queryKey: ['settings-controls', activeId] });
        void queryClient.invalidateQueries({ queryKey: ['conversation-detail', activeId] });
      } else if (msg.type === 'conversation_deleted') {
        void queryClient.invalidateQueries({ queryKey: ['aura-conversations', activeId] });
        queryClient.removeQueries({
          predicate: (q) =>
            Array.isArray(q.queryKey) &&
            q.queryKey[0] === 'conversation-detail' &&
            q.queryKey[1] === activeId &&
            q.queryKey[3] === msg.conversationId,
        });
      } else if (msg.type === 'documents_changed') {
        void queryClient.invalidateQueries({ queryKey: ['documents', activeId] });
      }
    });

    function handleVisibilityChange() {
      if (document.visibilityState === 'visible' && currentUserIdRef.current !== null) {
        void refreshSession();
      }
    }
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      unsubscribe();
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [queryClient, refreshSession]);

  const signIn = useCallback(
    async (username: string, password: string): Promise<AuthUser> => {
      const payload = await loginAccount({ username, password });
      applySessionPayload(payload);
      broadcastAuraSync({ type: 'auth_changed', userId: payload.user.id, reason: 'login' });
      return payload.user;
    },
    [applySessionPayload],
  );

  const signUp = useCallback(
    async (username: string, password: string): Promise<AuthUser> => {
      const payload = await registerAccount({ username, password });
      applySessionPayload(payload);
      broadcastAuraSync({ type: 'auth_changed', userId: payload.user.id, reason: 'login' });
      return payload.user;
    },
    [applySessionPayload],
  );

  const signOut = useCallback(async () => {
    try {
      await logoutAccount();
    } catch {
      clearCsrfToken();
    } finally {
      transitionToSignedOut('You have signed out cleanly.');
      broadcastAuraSync({ type: 'auth_changed', userId: null, reason: 'logout' });
    }
  }, [transitionToSignedOut]);

  const applyAuthenticatedUser = useCallback((updatedUser: AuthUser) => {
    setUser(updatedUser);
  }, []);

  const completeAccountDeleted = useCallback(
    (csrfToken: string) => {
      setCsrfToken(csrfToken);
      transitionToSignedOut('Your account and saved data have been permanently deleted.');
      broadcastAuraSync({ type: 'auth_changed', userId: null, reason: 'deleted' });
    },
    [transitionToSignedOut],
  );

  const clearNotice = useCallback(() => setNoticeMessage(null), []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      sessionExpiresAt,
      sessionIdleExpiresAt,
      bootstrapError,
      noticeMessage,
      clearNotice,
      refreshSession,
      signIn,
      signUp,
      signOut,
      applyAuthenticatedUser,
      completeAccountDeleted,
    }),
    [
      status,
      user,
      sessionExpiresAt,
      sessionIdleExpiresAt,
      bootstrapError,
      noticeMessage,
      clearNotice,
      refreshSession,
      signIn,
      signUp,
      signOut,
      applyAuthenticatedUser,
      completeAccountDeleted,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider.');
  }
  return ctx;
}
