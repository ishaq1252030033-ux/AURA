import { apiDownloadFile, apiFetchJson, setCsrfToken } from '@/api/client';

export interface SettingsControlsPayload {
  user_id: string;
  username: string;
  state_capture_enabled: boolean;
  memory_retention_enabled: boolean;
  memory_generation: number;
  preferences_cleared_at: string | null;
  s4_profile_json: Record<string, unknown> | null;
}

export interface SettingsControlsUpdatePayload {
  state_capture_enabled?: boolean;
  memory_retention_enabled?: boolean;
  s4_profile_json?: Record<string, unknown> | null;
}

export interface ClearPreferencesResponse {
  state_items_deleted: number;
  state_events_deleted: number;
  memory_embeddings_deleted: number;
  messages_marked_ineligible: number;
  run_snapshots_cleared: number;
  memory_generation: number;
  preferences_cleared_at: string;
}

export interface DeleteAccountResponse {
  deleted: boolean;
  deleted_user_id: string;
  deleted_username: string;
  csrf_token: string;
}

export async function fetchSettingsControls(): Promise<SettingsControlsPayload> {
  return apiFetchJson<SettingsControlsPayload>('/api/settings/controls', {
    method: 'GET',
  });
}

export async function updateSettingsControls(
  patch: SettingsControlsUpdatePayload,
): Promise<SettingsControlsPayload> {
  return apiFetchJson<SettingsControlsPayload>('/api/settings/controls', {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export async function downloadAccountExport(): Promise<{ filename: string; bytes: number }> {
  const { blob, filename } = await apiDownloadFile('/api/settings/export');
  const url = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = 'noopener';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
  return { filename, bytes: blob.size };
}

export async function clearSavedPreferences(): Promise<ClearPreferencesResponse> {
  return apiFetchJson<ClearPreferencesResponse>('/api/settings/state', {
    method: 'DELETE',
  });
}

export async function deleteAccountPermanently(
  password: string,
): Promise<DeleteAccountResponse> {
  const payload = await apiFetchJson<DeleteAccountResponse>('/api/settings/account', {
    method: 'DELETE',
    skipUnauthorizedHandler: true,
    body: JSON.stringify({ password }),
  });
  setCsrfToken(payload.csrf_token);
  return payload;
}
