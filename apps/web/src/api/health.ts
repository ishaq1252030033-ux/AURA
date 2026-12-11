export interface HealthChecks {
  api: 'running';
  database: 'not_checked';
  ollama: 'not_checked';
}

export interface HealthRuntimeConfig {
  default_model: string;
  experiment_model: string;
  active_model: string;
  ollama_base_url: string;
}

export interface HealthResponse {
  status: 'ok';
  liveness_only: true;
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  checks: HealthChecks;
  config: HealthRuntimeConfig;
}

export interface DatabaseReadinessCheck {
  status: 'ok' | 'degraded' | 'unavailable';
  required: boolean;
  connectivity: 'ok' | 'unavailable';
  pgvector: 'ok' | 'missing' | 'not_checked';
  migrations: 'up_to_date' | 'pending' | 'uninitialized' | 'not_checked';
  current_revision: string | null;
  head_revision: string | null;
  detail: string;
}

export interface OllamaReadinessCheck {
  status: 'not_checked' | 'not_configured' | 'ok' | 'degraded' | 'unavailable';
  required: boolean;
  reachable: boolean;
  active_model: string;
  model_installed: boolean;
  detail: string;
}

export interface EmbeddingReadinessCheck {
  status: 'not_checked' | 'not_configured' | 'ok' | 'degraded' | 'unavailable';
  required: boolean;
  model_name: string;
  dimension: number;
  detail?: string;
}

export interface WorkerReadinessCheck {
  status: 'not_checked' | 'ok' | 'degraded' | 'unavailable';
  required: boolean;
  active_workers: number;
  queued_jobs: number;
  stale_queued_jobs: number;
  oldest_queued_seconds: number | null;
  detail: string;
}

export interface ReadinessResponse {
  status: 'ready' | 'not_ready';
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  chat_ready: boolean;
  chat_availability_detail: string;
  checks: {
    api: { status: 'ok'; required: boolean };
    database: DatabaseReadinessCheck;
    ollama: OllamaReadinessCheck;
    embeddings: EmbeddingReadinessCheck;
    worker?: WorkerReadinessCheck;
  };
}

export async function fetchApiHealth(): Promise<HealthResponse> {
  const response = await fetch('/api/health', {
    headers: {
      Accept: 'application/json',
    },
  });

  if (!response.ok) {
    const bodyText = await response.text().catch(() => '');
    throw new Error(
      `Health request failed with HTTP ${response.status}${bodyText ? `: ${bodyText}` : ''}`,
    );
  }

  return (await response.json()) as HealthResponse;
}

export async function fetchApiReadiness(): Promise<{
  httpStatus: number;
  data: ReadinessResponse;
}> {
  const response = await fetch('/api/health/ready', {
    headers: {
      Accept: 'application/json',
    },
  });

  if (response.status === 200 || response.status === 503) {
    const contentType = response.headers.get('content-type') ?? '';
    if (contentType.includes('application/json')) {
      const payload = (await response.json()) as ReadinessResponse;
      return { httpStatus: response.status, data: payload };
    }
  }

  const bodyText = await response.text().catch(() => '');
  throw new Error(
    `Readiness request failed with HTTP ${response.status}${bodyText ? `: ${bodyText}` : ''}`,
  );
}
