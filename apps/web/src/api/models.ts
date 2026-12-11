import { apiFetchJson, ApiRequestError, ensureCsrfToken } from '@/api/client';

export interface InstalledModelMetadata {
  name: string;
  digest: string | null;
  size_bytes: number | null;
  family: string | null;
  families: string[];
  parameter_size: string | null;
  quantization_level: string | null;
  format: string | null;
  context_length: number | null;
  capabilities: string[];
  modified_at: string | null;
}

export interface DiagnosticAttemptSummary {
  id: string;
  purpose: string;
  attempt_number: number;
  is_retry: boolean;
  model_name: string;
  model_digest: string | null;
  schema_or_prompt_version: string | null;
  status: 'completed' | 'failed' | 'timed_out' | 'cancelled';
  started_at: string | null;
  finished_at: string | null;
  queue_wait_ms: number | null;
  latency_ms: number | null;
  ttft_ms: number | null;
  ollama_total_duration_ms: number | null;
  ollama_load_duration_ms: number | null;
  ollama_prompt_eval_duration_ms: number | null;
  ollama_eval_duration_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  accounting_complete: boolean;
  token_source: 'measured' | 'unknown';
  partial_output_chars: number;
  error_code: string | null;
  error_message: string | null;
}

export interface DiagnosticRunSummary {
  run_id: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  model_name: string;
  model_digest: string | null;
  generation_config: Record<string, unknown>;
  queue_wait_ms: number | null;
  latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  accounting_complete: boolean;
  error_code: string | null;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
  reply_preview: string | null;
  attempts: DiagnosticAttemptSummary[];
}

export interface ModelStatusResponse {
  service_reachable: boolean;
  ollama_base_url: string;
  active_model: string;
  dev_model: string;
  experiment_model: string;
  model_installed: boolean;
  dev_model_installed: boolean;
  experiment_model_installed: boolean;
  generation_verified: boolean;
  last_probe_at: string;
  detail: string;
  model_metadata: InstalledModelMetadata | null;
  installed_models: string[];
  last_diagnostic_run: DiagnosticRunSummary | null;
  chat_ready: boolean;
  chat_availability_detail: string;
}

export interface ModelConnectionTestResponse {
  label: 'Model connection test';
  reply: string;
  run: DiagnosticRunSummary;
}

export async function fetchModelStatus(): Promise<ModelStatusResponse> {
  return apiFetchJson<ModelStatusResponse>('/api/models/status', {
    method: 'GET',
  });
}

export async function runModelConnectionTest(): Promise<ModelConnectionTestResponse> {
  return apiFetchJson<ModelConnectionTestResponse>('/api/models/test', {
    method: 'POST',
    body: JSON.stringify({ mode: 'complete' }),
  });
}

export interface StreamDiagnosticHandlers {
  signal: AbortSignal;
  onStarted?: (meta: { model_name: string; generation_config: Record<string, unknown> }) => void;
  onDelta?: (delta: string, accumulated: string) => void;
  onFinished: (payload: ModelConnectionTestResponse) => void;
}

export async function streamModelConnectionTest(
  handlers: StreamDiagnosticHandlers,
): Promise<void> {
  const csrfToken = await ensureCsrfToken();

  let response: Response;
  try {
    response = await fetch('/api/models/test/stream', {
      method: 'POST',
      credentials: 'include',
      signal: handlers.signal,
      headers: {
        Accept: 'text/event-stream',
        'X-CSRF-Token': csrfToken,
      },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new ApiRequestError(
      'Unable to reach AURA backend for model connection test.',
      { status: 0, code: 'NETWORK_ERROR' },
    );
  }

  if (!response.ok) {
    let message = `Model connection test failed with HTTP ${response.status}.`;
    let code = `HTTP_${response.status}`;
    try {
      const jsonErr = (await response.json()) as {
        error?: { code?: string; message?: string };
      };
      if (jsonErr?.error?.message) {
        message = jsonErr.error.message;
        code = jsonErr.error.code ?? code;
      }
    } catch {
      // Ignore parse fallback
    }
    throw new ApiRequestError(message, { status: response.status, code });
  }

  if (!response.body) {
    throw new ApiRequestError('Backend returned an empty response stream.', {
      status: 502,
      code: 'EMPTY_STREAM',
    });
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  const dispatchEventBlock = (block: string) => {
    const lines = block.split('\n');
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const rawLine of lines) {
      const line = rawLine.replace(/\r$/, '');
      if (line.startsWith('event:')) {
        eventName = line.slice('event:'.length).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice('data:'.length).trimStart());
      }
    }
    if (dataLines.length === 0) return;
    const rawData = dataLines.join('\n');
    const parsed = JSON.parse(rawData) as Record<string, unknown>;

    if (eventName === 'started') {
      handlers.onStarted?.(
        parsed as { model_name: string; generation_config: Record<string, unknown> },
      );
    } else if (eventName === 'delta') {
      handlers.onDelta?.(
        String(parsed.delta ?? ''),
        String(parsed.accumulated ?? ''),
      );
    } else if (eventName === 'completed' || eventName === 'failed' || eventName === 'cancelled') {
      handlers.onFinished(parsed as unknown as ModelConnectionTestResponse);
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sepIndex = buffer.indexOf('\n\n');
      while (sepIndex !== -1) {
        const block = buffer.slice(0, sepIndex);
        buffer = buffer.slice(sepIndex + 2);
        if (block.trim()) {
          dispatchEventBlock(block);
        }
        sepIndex = buffer.indexOf('\n\n');
      }
    }
    const tail = buffer + decoder.decode();
    if (tail.trim()) {
      dispatchEventBlock(tail);
    }
  } finally {
    reader.releaseLock();
  }
}
