import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Cpu,
  Database,
  Download,
  Eraser,
  Info,
  LogOut,
  Moon,
  Play,
  RefreshCw,
  Save,
  Server,
  Shield,
  Square,
  Sun,
  Trash2,
  UserCog,
} from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';

import { fetchApiHealth, fetchApiReadiness } from '@/api/health';
import {
  fetchModelStatus,
  streamModelConnectionTest,
  type DiagnosticRunSummary,
} from '@/api/models';
import {
  clearSavedPreferences,
  deleteAccountPermanently,
  downloadAccountExport,
  fetchSettingsControls,
  updateSettingsControls,
  type ClearPreferencesResponse,
} from '@/api/settings';
import { useAuth } from '@/components/auth/AuthContext';
import { useTheme } from '@/components/layout/ThemeProvider';
import { CalculatorDiagnosticCard } from '@/components/settings/CalculatorDiagnosticCard';
import { ExtractionDiagnosticCard } from '@/components/settings/ExtractionDiagnosticCard';
import { broadcastAuraSync } from '@/lib/crossTabSync';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AccessibleDialog } from '@/components/ui/dialog';

export function SettingsPage() {
  const { theme, setTheme } = useTheme();
  const { user, signOut, refreshSession, completeAccountDeleted } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const clearBtnRef = useRef<HTMLButtonElement>(null);
  const deleteAccountBtnRef = useRef<HTMLButtonElement>(null);

  const [s4AnswerLength, setS4AnswerLength] = useState('balanced');
  const [s4Language, setS4Language] = useState('English');
  const [s4ExampleStyle, setS4ExampleStyle] = useState('practical');
  const [s4KnowledgeLevel, setS4KnowledgeLevel] = useState('intermediate');
  const [s4Notes, setS4Notes] = useState('');

  const [controlsNotice, setControlsNotice] = useState<string | null>(null);
  const [controlsError, setControlsError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [clearSummary, setClearSummary] = useState<ClearPreferencesResponse | null>(null);

  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deletePassword, setDeletePassword] = useState('');
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [diagRunning, setDiagRunning] = useState(false);
  const [diagLiveText, setDiagLiveText] = useState('');
  const [diagResultRun, setDiagResultRun] = useState<DiagnosticRunSummary | null>(null);
  const [diagError, setDiagError] = useState<string | null>(null);
  const diagAbortRef = useRef<AbortController | null>(null);

  const { data, error, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['api-health'],
    queryFn: fetchApiHealth,
    retry: false,
  });

  const readinessQuery = useQuery({
    queryKey: ['api-readiness'],
    queryFn: fetchApiReadiness,
    retry: false,
  });

  const controlsQuery = useQuery({
    queryKey: ['settings-controls', user?.id],
    queryFn: fetchSettingsControls,
    enabled: Boolean(user),
    retry: false,
  });

  const modelStatusQuery = useQuery({
    queryKey: ['models-status', user?.id],
    queryFn: fetchModelStatus,
    enabled: Boolean(user),
    retry: false,
  });

  useEffect(() => {
    return () => {
      diagAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    const profile = controlsQuery.data?.s4_profile_json;
    if (!profile) {
      setS4AnswerLength('balanced');
      setS4Language('English');
      setS4ExampleStyle('practical');
      setS4KnowledgeLevel('intermediate');
      setS4Notes('');
      return;
    }
    setS4AnswerLength(typeof profile.answer_length === 'string' ? profile.answer_length : 'balanced');
    setS4Language(typeof profile.language === 'string' ? profile.language : 'English');
    setS4ExampleStyle(typeof profile.example_style === 'string' ? profile.example_style : 'practical');
    setS4KnowledgeLevel(typeof profile.knowledge_level === 'string' ? profile.knowledge_level : 'intermediate');
    setS4Notes(typeof profile.notes === 'string' ? profile.notes : '');
  }, [controlsQuery.data?.s4_profile_json]);

  const updateControlsMutation = useMutation({
    mutationFn: updateSettingsControls,
    onSuccess: async (updated) => {
      queryClient.setQueryData(['settings-controls', user?.id], updated);
      setControlsError(null);
      setControlsNotice('Settings saved to your PostgreSQL account.');
      if (user?.id) {
        broadcastAuraSync({ type: 's4_updated', userId: user.id });
      }
      await refreshSession();
    },
    onError: (err) => {
      setControlsNotice(null);
      setControlsError(err instanceof Error ? err.message : 'Unable to save settings.');
    },
  });

  const clearPrefsMutation = useMutation({
    mutationFn: clearSavedPreferences,
    onSuccess: async (summary) => {
      setClearSummary(summary);
      setClearDialogOpen(false);
      setControlsError(null);
      setControlsNotice(
        `Saved preferences cleared (generation ${summary.memory_generation}). Future turns start fresh.`,
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['settings-controls', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['state-overview', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['state-events', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['conversation-detail', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['aura-conversations', user?.id] }),
      ]);
      if (user?.id) {
        broadcastAuraSync({ type: 'preferences_cleared', userId: user.id });
      }
      await refreshSession();
    },
    onError: (err) => {
      setControlsError(
        err instanceof Error ? err.message : 'Unable to clear saved preferences.',
      );
      setClearDialogOpen(false);
    },
  });

  const deleteAccountMutation = useMutation({
    mutationFn: deleteAccountPermanently,
    onSuccess: (res) => {
      setDeleteDialogOpen(false);
      setDeletePassword('');
      setDeleteError(null);
      completeAccountDeleted(res.csrf_token);
      navigate('/login', { replace: true });
    },
    onError: (err) => {
      setDeleteError(err instanceof Error ? err.message : 'Account deletion failed.');
    },
  });

  async function handleExport() {
    setControlsError(null);
    setControlsNotice(null);
    setExporting(true);
    try {
      const result = await downloadAccountExport();
      setControlsNotice(`Downloaded account export "${result.filename}" (${result.bytes} bytes).`);
    } catch (err) {
      setControlsError(err instanceof Error ? err.message : 'Unable to export account data.');
    } finally {
      setExporting(false);
    }
  }

  function handleSaveS4Profile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    updateControlsMutation.mutate({
      s4_profile_json: {
        answer_length: s4AnswerLength,
        language: s4Language.trim() || 'English',
        example_style: s4ExampleStyle.trim() || 'practical',
        knowledge_level: s4KnowledgeLevel,
        notes: s4Notes.trim(),
      },
    });
  }

  async function handleSignOut() {
    diagAbortRef.current?.abort();
    await signOut();
    navigate('/login', { replace: true });
  }

  async function handleRunModelTest() {
    diagAbortRef.current?.abort();
    const controller = new AbortController();
    diagAbortRef.current = controller;

    setDiagRunning(true);
    setDiagError(null);
    setDiagLiveText('');

    try {
      await streamModelConnectionTest({
        signal: controller.signal,
        onDelta: (_delta, accumulated) => {
          setDiagLiveText(accumulated);
        },
        onFinished: (payload) => {
          setDiagResultRun(payload.run);
          setDiagLiveText(payload.reply || payload.run.reply_preview || '');
          if (payload.run.status === 'failed') {
            setDiagError(payload.run.error_message ?? 'Model connection test failed.');
          }
        },
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setDiagError('Model connection test was stopped by user.');
      } else {
        setDiagError(
          err instanceof Error ? err.message : 'Unable to execute model connection test.',
        );
      }
    } finally {
      if (diagAbortRef.current === controller) {
        diagAbortRef.current = null;
      }
      setDiagRunning(false);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['models-status', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['api-readiness'] }),
      ]);
    }
  }

  function handleStopModelTest() {
    diagAbortRef.current?.abort();
  }

  const displayedDiagRun = diagResultRun ?? modelStatusQuery.data?.last_diagnostic_run ?? null;
  const displayedDiagReply = diagRunning
    ? diagLiveText
    : diagResultRun?.reply_preview || diagLiveText || modelStatusQuery.data?.last_diagnostic_run?.reply_preview || '';

  return (
    <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8">
      <div className="mx-auto max-w-4xl space-y-6">
        <header>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">Settings</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Manage workspace appearance, live backend readiness, your S4 static profile, and
            account privacy controls.
          </p>
        </header>

        {/* Appearance (Functional & Persistent) */}
        <Card>
          <CardHeader>
            <CardTitle>Appearance</CardTitle>
            <CardDescription>
              Choose your preferred workspace theme. Persisted locally in your browser.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-4">
            <div className="text-sm">
              <p className="font-medium text-foreground">Color theme</p>
              <p className="text-xs text-muted-foreground">
                Active theme: <span className="font-mono font-medium">{theme}</span>
              </p>
            </div>
            <div role="group" aria-label="Theme selection" className="flex items-center gap-2">
              <Button
                variant={theme === 'light' ? 'default' : 'outline'}
                size="sm"
                onClick={() => setTheme('light')}
                aria-pressed={theme === 'light'}
              >
                <Sun className="h-4 w-4" aria-hidden="true" />
                <span>Light</span>
              </Button>
              <Button
                variant={theme === 'dark' ? 'default' : 'outline'}
                size="sm"
                onClick={() => setTheme('dark')}
                aria-pressed={theme === 'dark'}
              >
                <Moon className="h-4 w-4" aria-hidden="true" />
                <span>Dark</span>
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Backend API Liveness & Configured Model Metadata */}
        <Card>
          <CardHeader className="flex flex-row items-start justify-between gap-4">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Backend API Liveness</span>
              </CardTitle>
              <CardDescription className="mt-1">
                Queries <code>GET /api/health</code> via the frontend proxy. Confirms API process
                liveness only.
              </CardDescription>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void refetch()}
              disabled={isFetching}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>{isFetching ? 'Checking...' : 'Re-check'}</span>
            </Button>
          </CardHeader>
          <CardContent className="space-y-4">
            {isLoading && (
              <p className="rounded-xl border border-border bg-surface-subtle p-4 text-xs text-muted-foreground">
                Checking <code>/api/health</code>...
              </p>
            )}

            {error && !isLoading && (
              <div
                role="alert"
                className="space-y-3 rounded-xl border border-destructive-border bg-destructive-soft p-4 text-xs text-destructive"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-2 font-semibold">
                    <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>Backend API is unavailable</span>
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void refetch()}
                    disabled={isFetching}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Retry</span>
                  </Button>
                </div>
                <p>{error instanceof Error ? error.message : 'Unable to reach /api/health.'}</p>
                <pre className="overflow-x-auto rounded-lg border border-destructive-border bg-card p-3 font-mono text-[11px] text-foreground">
                  {`cd d:\\AURA\\apps\\api\npython -m uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload`}
                </pre>
              </div>
            )}

            {data && !error && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-success-border bg-success-soft p-4">
                  <div className="flex items-center gap-2.5">
                    <CheckCircle2 className="h-5 w-5 text-success" aria-hidden="true" />
                    <div>
                      <p className="text-sm font-medium text-foreground">
                        Connected to {data.service} (v{data.version})
                      </p>
                      <p className="text-xs text-muted-foreground">
                        Environment: {data.environment} · Liveness only:{' '}
                        {String(data.liveness_only)} · Checked{' '}
                        {new Date(data.timestamp).toLocaleString()}
                      </p>
                    </div>
                  </div>
                  <Badge variant="success">OK</Badge>
                </div>

                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="flex items-center justify-between rounded-xl border border-border p-3 text-xs">
                    <span className="flex items-center gap-1.5 text-muted-foreground">
                      <Server className="h-3.5 w-3.5" aria-hidden="true" /> API Process
                    </span>
                    <Badge variant="success">{data.checks.api}</Badge>
                  </div>
                  <div className="flex items-center justify-between rounded-xl border border-border p-3 text-xs">
                    <span className="flex items-center gap-1.5 text-muted-foreground">
                      <Database className="h-3.5 w-3.5" aria-hidden="true" /> PostgreSQL
                    </span>
                    <Badge variant="secondary">{data.checks.database}</Badge>
                  </div>
                  <div className="flex items-center justify-between rounded-xl border border-border p-3 text-xs">
                    <span className="flex items-center gap-1.5 text-muted-foreground">
                      <Cpu className="h-3.5 w-3.5" aria-hidden="true" /> Ollama
                    </span>
                    <Badge variant="secondary">{data.checks.ollama}</Badge>
                  </div>
                </div>

                <div className="rounded-xl border border-border bg-surface-subtle/60 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                      Server Model Configuration
                    </p>
                    <Badge variant="secondary">Configured defaults</Badge>
                  </div>
                  <dl className="grid gap-2 text-xs sm:grid-cols-2">
                    <div className="flex justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2">
                      <dt className="text-muted-foreground">Development model (config)</dt>
                      <dd className="font-mono font-medium">{data.config.default_model}</dd>
                    </div>
                    <div className="flex justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2">
                      <dt className="text-muted-foreground">Experiment model (config)</dt>
                      <dd className="font-mono font-medium">{data.config.experiment_model}</dd>
                    </div>
                    <div className="flex justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2">
                      <dt className="text-muted-foreground">Active model (config)</dt>
                      <dd className="font-mono font-medium">{data.config.active_model}</dd>
                    </div>
                    <div className="flex justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2">
                      <dt className="text-muted-foreground">Ollama URL (config)</dt>
                      <dd className="font-mono font-medium">{data.config.ollama_base_url}</dd>
                    </div>
                  </dl>
                  <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
                    <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                    <span>
                      These server-configured defaults are inspected live in{' '}
                      <strong>Database &amp; Service Readiness</strong> and{' '}
                      <strong>Ollama Model Runtime</strong> below.
                    </span>
                  </p>
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Database & Service Readiness (Separate from API Liveness) */}
        <Card>
          <CardHeader className="flex flex-row items-start justify-between gap-4">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Database className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Database &amp; Service Readiness</span>
              </CardTitle>
              <CardDescription className="mt-1">
                Queries <code>GET /api/health/ready</code> to verify PostgreSQL connectivity,
                <code>pgvector</code> extension, and Alembic migration revision.
              </CardDescription>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void readinessQuery.refetch()}
              disabled={readinessQuery.isFetching}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${readinessQuery.isFetching ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>{readinessQuery.isFetching ? 'Checking...' : 'Re-check readiness'}</span>
            </Button>
          </CardHeader>
          <CardContent className="space-y-4">
            {readinessQuery.isLoading && (
              <p className="rounded-xl border border-border bg-surface-subtle p-4 text-xs text-muted-foreground">
                Checking <code>/api/health/ready</code>...
              </p>
            )}

            {readinessQuery.error && !readinessQuery.isLoading && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive-border bg-destructive-soft p-4 text-xs text-destructive"
              >
                <span className="flex items-center gap-2 font-medium">
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    {readinessQuery.error instanceof Error
                      ? readinessQuery.error.message
                      : 'Unable to reach /api/health/ready.'}
                  </span>
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void readinessQuery.refetch()}
                  disabled={readinessQuery.isFetching}
                >
                  Retry
                </Button>
              </div>
            )}

            {readinessQuery.data && !readinessQuery.error && (
              <div className="space-y-3">
                <div
                  className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 ${
                    readinessQuery.data.data.status === 'ready'
                      ? 'border-success-border bg-success-soft'
                      : 'border-warning-border bg-warning-soft'
                  }`}
                >
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-foreground">
                      {readinessQuery.data.data.status === 'ready'
                        ? 'PostgreSQL, pgvector, and migrations are ready'
                        : 'Database prerequisites are not ready'}
                    </p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      HTTP {readinessQuery.data.httpStatus} ·{' '}
                      {readinessQuery.data.data.checks.database.detail}
                    </p>
                  </div>
                  <Badge
                    variant={
                      readinessQuery.data.data.status === 'ready' ? 'success' : 'warning'
                    }
                  >
                    {readinessQuery.data.data.status === 'ready' ? 'Ready' : 'Not ready'}
                  </Badge>
                </div>

                <dl className="grid gap-2 text-xs sm:grid-cols-2">
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">PostgreSQL connectivity</dt>
                    <dd>
                      <Badge
                        variant={
                          readinessQuery.data.data.checks.database.connectivity === 'ok'
                            ? 'success'
                            : 'destructive'
                        }
                      >
                        {readinessQuery.data.data.checks.database.connectivity}
                      </Badge>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">pgvector extension</dt>
                    <dd>
                      <Badge
                        variant={
                          readinessQuery.data.data.checks.database.pgvector === 'ok'
                            ? 'success'
                            : 'secondary'
                        }
                      >
                        {readinessQuery.data.data.checks.database.pgvector}
                      </Badge>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Migrations</dt>
                    <dd className="flex items-center gap-1.5">
                      <Badge
                        variant={
                          readinessQuery.data.data.checks.database.migrations === 'up_to_date'
                            ? 'success'
                            : 'secondary'
                        }
                      >
                        {readinessQuery.data.data.checks.database.migrations}
                      </Badge>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {readinessQuery.data.data.checks.database.current_revision ?? 'none'} /{' '}
                        {readinessQuery.data.data.checks.database.head_revision ?? 'none'}
                      </span>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Ollama runtime</dt>
                    <dd className="flex items-center gap-1.5">
                      <Badge
                        variant={
                          readinessQuery.data.data.checks.ollama.status === 'ok'
                            ? 'success'
                            : readinessQuery.data.data.checks.ollama.status === 'degraded'
                              ? 'warning'
                              : 'destructive'
                        }
                      >
                        {readinessQuery.data.data.checks.ollama.status}
                      </Badge>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {readinessQuery.data.data.checks.ollama.active_model}
                      </span>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Embeddings (config)</dt>
                    <dd className="flex items-center gap-1.5">
                      <Badge variant="secondary">
                        {readinessQuery.data.data.checks.embeddings.status}
                      </Badge>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {readinessQuery.data.data.checks.embeddings.dimension}d
                      </span>
                    </dd>
                  </div>
                  {readinessQuery.data.data.checks.worker && (
                    <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2 sm:col-span-2">
                      <dt className="text-muted-foreground">Background worker</dt>
                      <dd className="flex flex-wrap items-center gap-1.5">
                        <Badge
                          data-testid="readiness-worker-badge"
                          variant={
                            readinessQuery.data.data.checks.worker.status === 'ok'
                              ? 'success'
                              : readinessQuery.data.data.checks.worker.status === 'degraded'
                                ? 'warning'
                                : 'destructive'
                          }
                        >
                          {readinessQuery.data.data.checks.worker.status}
                        </Badge>
                        <span className="font-mono text-[11px] text-muted-foreground">
                          active={readinessQuery.data.data.checks.worker.active_workers} · queued=
                          {readinessQuery.data.data.checks.worker.queued_jobs}
                          {readinessQuery.data.data.checks.worker.stale_queued_jobs > 0
                            ? ` (stalled=${readinessQuery.data.data.checks.worker.stale_queued_jobs})`
                            : ''}
                        </span>
                      </dd>
                    </div>
                  )}
                </dl>

                <p className="text-xs text-muted-foreground">
                  <strong>Chat availability:</strong>{' '}
                  {readinessQuery.data.data.chat_availability_detail}
                </p>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Ollama Model Runtime & Connection Diagnostics (Module 4 Live) */}
        <Card>
          <CardHeader className="flex flex-wrap flex-row items-start justify-between gap-4">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Ollama Model Runtime &amp; Diagnostics</span>
              </CardTitle>
              <CardDescription className="mt-1">
                Live model availability, inspected metadata, and bounded{' '}
                <strong>Model connection test</strong> via <code>/api/models/status</code>.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  void modelStatusQuery.refetch();
                  void readinessQuery.refetch();
                }}
                disabled={modelStatusQuery.isFetching || diagRunning}
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${modelStatusQuery.isFetching ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                <span>
                  {modelStatusQuery.isFetching ? 'Probing...' : 'Re-check models'}
                </span>
              </Button>
              {!diagRunning ? (
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void handleRunModelTest()}
                  disabled={modelStatusQuery.isLoading}
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Test model</span>
                </Button>
              ) : (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={handleStopModelTest}
                >
                  <Square className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Stop</span>
                </Button>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            {modelStatusQuery.isLoading && (
              <p className="rounded-xl border border-border bg-surface-subtle p-4 text-muted-foreground">
                Probing Ollama server availability...
              </p>
            )}

            {modelStatusQuery.error && !modelStatusQuery.isLoading && (
              <div
                role="alert"
                className="rounded-xl border border-destructive-border bg-destructive-soft p-3 text-foreground"
              >
                {modelStatusQuery.error instanceof Error
                  ? modelStatusQuery.error.message
                  : 'Unable to probe Ollama status.'}
              </div>
            )}

            {modelStatusQuery.data && (
              <div className="space-y-4">
                <div
                  className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3.5 ${
                    modelStatusQuery.data.service_reachable && modelStatusQuery.data.model_installed
                      ? 'border-success-border bg-success-soft'
                      : 'border-warning-border bg-warning-soft'
                  }`}
                >
                  <div className="min-w-0 space-y-0.5">
                    <p className="text-sm font-medium text-foreground">
                      {modelStatusQuery.data.detail}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      Last probed:{' '}
                      {new Date(modelStatusQuery.data.last_probe_at).toLocaleString()} · Endpoint:{' '}
                      <code>{modelStatusQuery.data.ollama_base_url}</code>
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge
                      variant={modelStatusQuery.data.service_reachable ? 'success' : 'destructive'}
                    >
                      {modelStatusQuery.data.service_reachable ? 'Reachable' : 'Unreachable'}
                    </Badge>
                    <Badge
                      variant={modelStatusQuery.data.model_installed ? 'success' : 'warning'}
                    >
                      {modelStatusQuery.data.model_installed ? 'Installed' : 'Missing'}
                    </Badge>
                  </div>
                </div>

                <dl className="grid gap-2 sm:grid-cols-3">
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Active model</dt>
                    <dd className="flex items-center gap-1.5">
                      <span className="font-mono font-medium">
                        {modelStatusQuery.data.active_model}
                      </span>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Dev (1.5B)</dt>
                    <dd className="flex items-center gap-1.5">
                      <span className="font-mono">{modelStatusQuery.data.dev_model}</span>
                      <Badge
                        variant={modelStatusQuery.data.dev_model_installed ? 'success' : 'warning'}
                      >
                        {modelStatusQuery.data.dev_model_installed ? 'Installed' : 'Missing'}
                      </Badge>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-border px-3 py-2">
                    <dt className="text-muted-foreground">Experiment (3B)</dt>
                    <dd className="flex items-center gap-1.5">
                      <span className="font-mono">{modelStatusQuery.data.experiment_model}</span>
                      <Badge
                        variant={
                          modelStatusQuery.data.experiment_model_installed ? 'success' : 'secondary'
                        }
                      >
                        {modelStatusQuery.data.experiment_model_installed
                          ? 'Installed'
                          : 'Not installed'}
                      </Badge>
                    </dd>
                  </div>
                </dl>

                {modelStatusQuery.data.model_metadata && (
                  <div className="rounded-xl border border-border bg-surface-subtle/50 p-3 space-y-2">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                      Active Model Metadata
                    </p>
                    <dl className="grid gap-2 sm:grid-cols-2">
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted-foreground">Digest</dt>
                        <dd
                          className="truncate font-mono text-[11px] max-w-[220px]"
                          title={modelStatusQuery.data.model_metadata.digest ?? ''}
                        >
                          {modelStatusQuery.data.model_metadata.digest ?? '—'}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted-foreground">Quantization / Params</dt>
                        <dd className="font-mono">
                          {modelStatusQuery.data.model_metadata.quantization_level ?? '—'} ·{' '}
                          {modelStatusQuery.data.model_metadata.parameter_size ?? '—'}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted-foreground">Context length</dt>
                        <dd className="font-mono">
                          {modelStatusQuery.data.model_metadata.context_length ?? '—'}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted-foreground">Capabilities</dt>
                        <dd className="font-mono">
                          {modelStatusQuery.data.model_metadata.capabilities.length > 0
                            ? modelStatusQuery.data.model_metadata.capabilities.join(', ')
                            : 'completion'}
                        </dd>
                      </div>
                    </dl>
                  </div>
                )}
              </div>
            )}

            {diagError && (
              <div
                role="alert"
                className="rounded-xl border border-destructive-border bg-destructive-soft p-3 text-foreground"
              >
                {diagError}
              </div>
            )}

            {(diagRunning || displayedDiagRun || displayedDiagReply) && (
              <div className="rounded-xl border border-border bg-card p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-foreground">Model connection test</span>
                  <div className="flex items-center gap-1.5">
                    {diagRunning ? (
                      <Badge variant="primarySoft">Streaming…</Badge>
                    ) : displayedDiagRun ? (
                      <Badge
                        variant={
                          displayedDiagRun.status === 'completed'
                            ? 'success'
                            : displayedDiagRun.status === 'cancelled'
                              ? 'warning'
                              : 'destructive'
                        }
                      >
                        {displayedDiagRun.status}
                      </Badge>
                    ) : null}
                  </div>
                </div>

                {displayedDiagReply && (
                  <p className="rounded-lg border border-border bg-surface-subtle/60 px-3 py-2 text-sm text-foreground whitespace-pre-wrap">
                    {displayedDiagReply}
                  </p>
                )}

                {displayedDiagRun && (
                  <dl className="grid gap-2 text-[11px] sm:grid-cols-4">
                    <div className="rounded-lg border border-border px-2.5 py-1.5">
                      <dt className="text-muted-foreground">Duration</dt>
                      <dd className="font-mono font-medium">
                        {displayedDiagRun.latency_ms !== null
                          ? `${displayedDiagRun.latency_ms} ms`
                          : '—'}
                      </dd>
                    </div>
                    <div className="rounded-lg border border-border px-2.5 py-1.5">
                      <dt className="text-muted-foreground">Queue wait</dt>
                      <dd className="font-mono font-medium">
                        {displayedDiagRun.queue_wait_ms !== null
                          ? `${displayedDiagRun.queue_wait_ms} ms`
                          : '—'}
                      </dd>
                    </div>
                    <div className="rounded-lg border border-border px-2.5 py-1.5">
                      <dt className="text-muted-foreground">Tokens (in / out / total)</dt>
                      <dd className="font-mono font-medium">
                        {displayedDiagRun.accounting_complete
                          ? `${displayedDiagRun.prompt_tokens ?? '?'} / ${displayedDiagRun.completion_tokens ?? '?'} / ${displayedDiagRun.total_tokens ?? '?'}`
                          : 'Unknown (incomplete)'}
                      </dd>
                    </div>
                    <div className="rounded-lg border border-border px-2.5 py-1.5">
                      <dt className="text-muted-foreground">TTFT</dt>
                      <dd className="font-mono font-medium">
                        {displayedDiagRun.attempts[0]?.ttft_ms !== null &&
                        displayedDiagRun.attempts[0]?.ttft_ms !== undefined
                          ? `${displayedDiagRun.attempts[0].ttft_ms} ms`
                          : '—'}
                      </dd>
                    </div>
                  </dl>
                )}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Extraction Diagnostic (Module 6 Live) */}
        <ExtractionDiagnosticCard />

        {/* Calculator Tool Diagnostic (Module 7 Live) */}
        <CalculatorDiagnosticCard />

        {/* Account, S4 Baseline Profile & Information Controls (Module 3 Live) */}
        <div className="grid gap-6 md:grid-cols-2">
          <Card>
            <CardHeader>
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1">
                  <CardTitle className="flex items-center gap-2">
                    <UserCog className="h-4 w-4 text-primary" aria-hidden="true" />
                    <span>Account &amp; S4 Fixed Profile</span>
                  </CardTitle>
                  <CardDescription>
                    Signed-in account metadata and the fixed user profile snapshotted for new S4
                    conversations (existing S4 conversations retain their initial snapshot).
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void handleSignOut()}
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Sign out</span>
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-surface-subtle/60 px-3 py-2.5">
                <div>
                  <p className="text-[11px] text-muted-foreground">Signed-in username</p>
                  <p className="text-sm font-semibold text-foreground">
                    {user?.username ?? '—'}
                  </p>
                </div>
                <div className="text-right">
                  <p className="text-[11px] text-muted-foreground">Memory generation</p>
                  <Badge variant="primarySoft">
                    gen {controlsQuery.data?.memory_generation ?? user?.memory_generation ?? 1}
                  </Badge>
                </div>
              </div>

              <form className="space-y-3" onSubmit={handleSaveS4Profile}>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label htmlFor="s4-answer-length" className="block font-medium text-foreground">
                      S4 Answer Length
                    </label>
                    <select
                      id="s4-answer-length"
                      value={s4AnswerLength}
                      onChange={(e) => setS4AnswerLength(e.target.value)}
                      disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                      className="w-full rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    >
                      <option value="concise">Concise</option>
                      <option value="balanced">Balanced</option>
                      <option value="detailed">Detailed</option>
                    </select>
                  </div>

                  <div className="space-y-1">
                    <label htmlFor="s4-knowledge-level" className="block font-medium text-foreground">
                      S4 Knowledge Level
                    </label>
                    <select
                      id="s4-knowledge-level"
                      value={s4KnowledgeLevel}
                      onChange={(e) => setS4KnowledgeLevel(e.target.value)}
                      disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                      className="w-full rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    >
                      <option value="beginner">Beginner</option>
                      <option value="intermediate">Intermediate</option>
                      <option value="expert">Expert</option>
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label htmlFor="s4-language" className="block font-medium text-foreground">
                      S4 Preferred Language
                    </label>
                    <input
                      id="s4-language"
                      type="text"
                      value={s4Language}
                      onChange={(e) => setS4Language(e.target.value)}
                      disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                      className="w-full rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    />
                  </div>
                  <div className="space-y-1">
                    <label htmlFor="s4-example-style" className="block font-medium text-foreground">
                      S4 Example Style
                    </label>
                    <input
                      id="s4-example-style"
                      type="text"
                      value={s4ExampleStyle}
                      onChange={(e) => setS4ExampleStyle(e.target.value)}
                      disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                      className="w-full rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label htmlFor="s4-notes" className="block font-medium text-foreground">
                    S4 Profile Notes
                  </label>
                  <input
                    id="s4-notes"
                    type="text"
                    value={s4Notes}
                    onChange={(e) => setS4Notes(e.target.value)}
                    placeholder="Optional fixed instructions for S4 comparison runs"
                    disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                    className="w-full rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                  />
                </div>

                <Button
                  type="submit"
                  size="sm"
                  variant="outline"
                  disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                >
                  <Save className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {updateControlsMutation.isPending ? 'Saving S4 profile…' : 'Save S4 profile'}
                  </span>
                </Button>
              </form>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Shield className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Information &amp; Privacy Controls</span>
              </CardTitle>
              <CardDescription>
                Control preference capture, memory retention, JSON export, preference erasure, and
                account deletion.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              {controlsQuery.error && (
                <div
                  role="alert"
                  className="rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
                >
                  {controlsQuery.error instanceof Error
                    ? controlsQuery.error.message
                    : 'Unable to load account controls.'}
                </div>
              )}

              {controlsError && (
                <div
                  role="alert"
                  className="rounded-xl border border-danger/30 bg-danger/10 p-3 text-xs text-foreground"
                >
                  {controlsError}
                </div>
              )}

              {controlsNotice && (
                <div
                  role="status"
                  className="rounded-xl border border-success/30 bg-success/10 p-3 text-xs text-foreground"
                >
                  {controlsNotice}
                </div>
              )}

              <div className="space-y-2.5">
                <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-border bg-surface-subtle/50 px-3 py-2.5">
                  <div>
                    <span className="block font-medium text-foreground">
                      Automatic state extraction
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      Allow AURA to extract and update structured user preferences from turns.
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={
                      controlsQuery.data?.state_capture_enabled ??
                      user?.state_capture_enabled ??
                      true
                    }
                    disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                    onChange={(e) =>
                      updateControlsMutation.mutate({ state_capture_enabled: e.target.checked })
                    }
                    aria-label="Automatic state extraction"
                    className="h-4 w-4 accent-primary"
                  />
                </label>

                <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-border bg-surface-subtle/50 px-3 py-2.5">
                  <div>
                    <span className="block font-medium text-foreground">
                      Conversation memory retention
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      Disabling pauses long-term conversation memory (S3) and persistent state capture.
                      Explicitly uploaded RAG documents are managed separately under Documents and never
                      reconstruct forgotten preferences.
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={
                      controlsQuery.data?.memory_retention_enabled ??
                      user?.memory_retention_enabled ??
                      true
                    }
                    disabled={controlsQuery.isLoading || updateControlsMutation.isPending}
                    onChange={(e) =>
                      updateControlsMutation.mutate({
                        memory_retention_enabled: e.target.checked,
                      })
                    }
                    aria-label="Conversation memory retention"
                    className="h-4 w-4 accent-primary"
                  />
                </label>
              </div>

              {clearSummary && (
                <div className="rounded-xl border border-border bg-surface-subtle/60 p-3 text-[11px] text-muted-foreground">
                  Last clear: {clearSummary.state_items_deleted} state items,{' '}
                  {clearSummary.state_events_deleted} state events,{' '}
                  {clearSummary.memory_embeddings_deleted} memory vectors removed;{' '}
                  {clearSummary.messages_marked_ineligible} historical messages marked ineligible.
                </div>
              )}

              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={exporting}
                  onClick={() => void handleExport()}
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{exporting ? 'Exporting JSON…' : 'Export data (JSON)'}</span>
                </Button>

                <Button
                  ref={clearBtnRef}
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={clearPrefsMutation.isPending}
                  onClick={() => setClearDialogOpen(true)}
                >
                  <Eraser className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Clear saved preferences</span>
                </Button>

                <Button
                  ref={deleteAccountBtnRef}
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={() => {
                    setDeleteError(null);
                    setDeletePassword('');
                    setDeleteDialogOpen(true);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Delete account</span>
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      <AccessibleDialog
        open={clearDialogOpen}
        onClose={() => setClearDialogOpen(false)}
        title="Clear saved preferences?"
        description="This permanently deletes learned structured preferences, preference audit history, run state snapshots, and conversation memory embeddings. Your chat transcripts and S4 fixed profile remain intact, and older turns are marked ineligible for re-extraction."
        returnFocusRef={clearBtnRef}
      >
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-autofocus
            onClick={() => setClearDialogOpen(false)}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            disabled={clearPrefsMutation.isPending}
            onClick={() => clearPrefsMutation.mutate()}
          >
            {clearPrefsMutation.isPending ? 'Clearing…' : 'Clear preferences'}
          </Button>
        </div>
      </AccessibleDialog>

      <AccessibleDialog
        open={deleteDialogOpen}
        onClose={() => setDeleteDialogOpen(false)}
        title="Permanently delete your account?"
        description="This action permanently erases your account, sessions, conversations, learned preferences, uploaded document records, and experiments from PostgreSQL. Enter your current password to confirm."
        returnFocusRef={deleteAccountBtnRef}
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setDeleteError(null);
            deleteAccountMutation.mutate(deletePassword);
          }}
        >
          {deleteError && (
            <div
              role="alert"
              className="rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-foreground"
            >
              {deleteError}
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="delete-account-password" className="block text-xs font-medium text-foreground">
              Confirm current password
            </label>
            <input
              id="delete-account-password"
              data-autofocus
              type="password"
              autoComplete="current-password"
              required
              value={deletePassword}
              onChange={(e) => setDeletePassword(e.target.value)}
              placeholder="Enter your password"
              className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </div>

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setDeleteDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="destructive"
              size="sm"
              disabled={deleteAccountMutation.isPending || deletePassword.length === 0}
            >
              {deleteAccountMutation.isPending ? 'Deleting account…' : 'Delete account permanently'}
            </Button>
          </div>
        </form>
      </AccessibleDialog>
    </div>
  );
}
