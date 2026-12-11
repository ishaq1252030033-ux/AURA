import { apiFetchJson, clearCsrfToken, ensureCsrfToken, setCsrfToken } from '@/api/client';

export interface AuthUser {
  id: string;
  username: string;
  state_capture_enabled: boolean;
  memory_retention_enabled: boolean;
  memory_generation: number;
  preferences_cleared_at: string | null;
  s4_profile_json: Record<string, unknown> | null;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AuthSessionPayload {
  user: AuthUser;
  csrf_token: string;
  session_expires_at: string;
  session_idle_expires_at: string;
}

export interface LogoutPayload {
  ok: boolean;
  csrf_token: string;
}

export async function fetchCsrfToken(forceRefresh = false): Promise<string> {
  return ensureCsrfToken(forceRefresh);
}

export async function fetchCurrentSession(): Promise<AuthSessionPayload> {
  const payload = await apiFetchJson<AuthSessionPayload>('/api/auth/me', {
    method: 'GET',
    skipUnauthorizedHandler: true,
  });
  setCsrfToken(payload.csrf_token);
  return payload;
}

export async function registerAccount(input: {
  username: string;
  password: string;
}): Promise<AuthSessionPayload> {
  const payload = await apiFetchJson<AuthSessionPayload>('/api/auth/register', {
    method: 'POST',
    skipUnauthorizedHandler: true,
    body: JSON.stringify(input),
  });
  setCsrfToken(payload.csrf_token);
  return payload;
}

export async function loginAccount(input: {
  username: string;
  password: string;
}): Promise<AuthSessionPayload> {
  const payload = await apiFetchJson<AuthSessionPayload>('/api/auth/login', {
    method: 'POST',
    skipUnauthorizedHandler: true,
    body: JSON.stringify(input),
  });
  setCsrfToken(payload.csrf_token);
  return payload;
}

export async function logoutAccount(): Promise<LogoutPayload> {
  try {
    const payload = await apiFetchJson<LogoutPayload>('/api/auth/logout', {
      method: 'POST',
      skipUnauthorizedHandler: true,
    });
    setCsrfToken(payload.csrf_token);
    return payload;
  } catch (error) {
    clearCsrfToken();
    throw error;
  }
}
