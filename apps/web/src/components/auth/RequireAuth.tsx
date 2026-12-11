import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';
import { type ReactNode } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router';

import { useAuth } from '@/components/auth/AuthContext';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export function RequireAuth({ children }: { children: ReactNode }) {
  const { status, bootstrapError, refreshSession } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  if (status === 'loading') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
        <div
          role="status"
          aria-live="polite"
          className="flex items-center gap-3 rounded-2xl border border-border bg-card px-5 py-4 text-sm text-muted-foreground shadow-[var(--shadow-card)]"
        >
          <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
          <span>Verifying session with AURA backend…</span>
        </div>
      </div>
    );
  }

  if (status === 'error') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
        <Card className="w-full max-w-md">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <AlertTriangle className="h-4 w-4 text-warning" aria-hidden="true" />
              <span>Backend or Database Unavailable</span>
            </CardTitle>
            <CardDescription>
              AURA could not verify your session with the API server or PostgreSQL.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div
              role="alert"
              className="rounded-xl border border-warning/30 bg-warning/10 p-3 text-xs leading-relaxed text-foreground"
            >
              {bootstrapError ?? 'Check that the backend API and PostgreSQL database are running.'}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => void refreshSession()}>
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Retry connection</span>
              </Button>
              <Button variant="outline" size="sm" onClick={() => navigate('/login')}>
                Go to Sign in
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (status === 'unauthenticated') {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }

  return <>{children}</>;
}
