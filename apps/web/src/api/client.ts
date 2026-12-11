export interface ApiErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    details?: unknown;
    request_id?: string;
    timestamp?: string;
  };
}

export class ApiRequestError extends Error {
  status: number;
  code: string;
  details: unknown;
  retryAfterSeconds: number | null;
  requestId: string | null;

  constructor(
    message: string,
    options: {
      status: number;
      code: string;
      details?: unknown;
      retryAfterSeconds?: number | null;
      requestId?: string | null;
    },
  ) {
    super(message);
    this.name = 'ApiRequestError';
    this.status = options.status;
    this.code = options.code;
    this.details = options.details ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.requestId = options.requestId ?? null;
  }
}

let memoryCsrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  memoryCsrfToken = token;
}

export function clearCsrfToken(): void {
  memoryCsrfToken = null;
}

export function registerUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null;
  const cookies = document.cookie ? document.cookie.split(';') : [];
  for (const part of cookies) {
    const trimmed = part.trim();
    if (trimmed.startsWith('aura_csrf=')) {
      const value = trimmed.slice('aura_csrf='.length);
      return decodeURIComponent(value);
    }
  }
  return null;
}

export async function ensureCsrfToken(forceRefresh = false): Promise<string> {
  if (!forceRefresh) {
    if (memoryCsrfToken) return memoryCsrfToken;
    const cookieToken = readCsrfCookie();
    if (cookieToken) {
      memoryCsrfToken = cookieToken;
      return cookieToken;
    }
  }

  let response: Response;
  try {
    response = await fetch('/api/auth/csrf', {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
  } catch {
    throw new ApiRequestError(
      'Unable to reach the AURA backend service. Check that the API server is running.',
      { status: 0, code: 'NETWORK_ERROR' },
    );
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const data = (await response.json()) as { csrf_token: string };
  memoryCsrfToken = data.csrf_token;
  return data.csrf_token;
}

async function parseErrorResponse(response: Response): Promise<ApiRequestError> {
  const retryAfterHeader = response.headers.get('Retry-After');
  const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : null;
  const retryAfterSeconds = Number.isFinite(retryAfter) ? retryAfter : null;

  const contentType = response.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    try {
      const payload = (await response.json()) as ApiErrorEnvelope;
      if (payload?.error?.message) {
        return new ApiRequestError(payload.error.message, {
          status: response.status,
          code: payload.error.code ?? `HTTP_${response.status}`,
          details: payload.error.details,
          retryAfterSeconds,
          requestId: payload.error.request_id ?? null,
        });
      }
    } catch {
      // Fallback to plain status message below
    }
  }

  const fallbackMessage =
    response.status >= 500
      ? `Backend service returned HTTP ${response.status}. Check API and PostgreSQL availability.`
      : `Request failed with HTTP ${response.status}.`;
  return new ApiRequestError(fallbackMessage, {
    status: response.status,
    code: `HTTP_${response.status}`,
    retryAfterSeconds,
  });
}

export interface ApiFetchOptions extends RequestInit {
  skipUnauthorizedHandler?: boolean;
}

export async function apiFetchJson<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { skipUnauthorizedHandler = false, headers: customHeaders, method = 'GET', ...rest } = options;
  const upperMethod = method.toUpperCase();
  const isMutation = !['GET', 'HEAD', 'OPTIONS'].includes(upperMethod);

  const headers = new Headers(customHeaders);
  headers.set('Accept', 'application/json');
  if (rest.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (isMutation) {
    const csrfToken = await ensureCsrfToken();
    headers.set('X-CSRF-Token', csrfToken);
  }

  let response: Response;
  try {
    response = await fetch(path, {
      ...rest,
      method: upperMethod,
      credentials: 'include',
      headers,
    });
  } catch {
    throw new ApiRequestError(
      'Unable to connect to the AURA API server. Verify the backend is running.',
      { status: 0, code: 'NETWORK_ERROR' },
    );
  }

  if (!response.ok) {
    const err = await parseErrorResponse(response);
    if (response.status === 401 && !skipUnauthorizedHandler && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw err;
  }

  return (await response.json()) as T;
}

export async function apiDownloadFile(path: string): Promise<{ blob: Blob; filename: string }> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
  } catch {
    throw new ApiRequestError(
      'Unable to reach the AURA backend service for download.',
      { status: 0, code: 'NETWORK_ERROR' },
    );
  }

  if (!response.ok) {
    const err = await parseErrorResponse(response);
    if (response.status === 401 && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw err;
  }

  const disposition = response.headers.get('Content-Disposition') ?? '';
  const match = /filename="([^"]+)"/i.exec(disposition);
  const filename = match?.[1] ?? 'aura-export.json';
  const blob = await response.blob();
  return { blob, filename };
}

export async function apiUploadWithProgress<T>(
  path: string,
  formData: FormData,
  onProgress?: (percent: number) => void,
): Promise<T> {
  const csrfToken = await ensureCsrfToken();

  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', path, true);
    xhr.withCredentials = true;
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.setRequestHeader('X-CSRF-Token', csrfToken);

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress?.(pct);
      }
    };

    xhr.onerror = () => {
      reject(
        new ApiRequestError(
          'Unable to connect to the AURA API server while uploading.',
          { status: 0, code: 'NETWORK_ERROR' },
        ),
      );
    };

    xhr.onload = () => {
      const statusCode = xhr.status;
      let parsed: unknown = null;
      try {
        parsed = xhr.responseText ? (JSON.parse(xhr.responseText) as unknown) : null;
      } catch {
        parsed = null;
      }

      if (statusCode >= 200 && statusCode < 300) {
        onProgress?.(100);
        resolve(parsed as T);
        return;
      }

      if (statusCode === 401 && unauthorizedHandler) {
        unauthorizedHandler();
      }

      const env = parsed as ApiErrorEnvelope | null;
      const msg =
        env?.error?.message ??
        (statusCode >= 500
          ? `Upload failed with HTTP ${statusCode}. Check API and PostgreSQL availability.`
          : `Upload failed with HTTP ${statusCode}.`);
      const code = env?.error?.code ?? `HTTP_${statusCode}`;
      reject(
        new ApiRequestError(msg, {
          status: statusCode,
          code,
          details: env?.error?.details,
        }),
      );
    };

    xhr.send(formData);
  });
}
