import { AlertCircle, Eye, EyeOff, KeyRound, Moon, Sparkles, Sun } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router';

import { ApiRequestError } from '@/api/client';
import { useAuth } from '@/components/auth/AuthContext';
import { useTheme } from '@/components/layout/ThemeProvider';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export function LoginPage() {
  const { status, signIn, noticeMessage, clearNotice } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const location = useLocation();
  const navigate = useNavigate();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const destination =
    typeof (location.state as { from?: unknown } | null)?.from === 'string'
      ? ((location.state as { from: string }).from.startsWith('/') &&
        !(location.state as { from: string }).from.startsWith('/login') &&
        !(location.state as { from: string }).from.startsWith('/register')
          ? (location.state as { from: string }).from
          : '/aura')
      : '/aura';

  if (status === 'authenticated') {
    return <Navigate to={destination} replace />;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearNotice();
    setErrorMessage(null);
    setSubmitting(true);
    try {
      await signIn(username, password);
      navigate(destination, { replace: true });
    } catch (error) {
      if (error instanceof ApiRequestError) {
        if (error.status === 429 && error.retryAfterSeconds) {
          setErrorMessage(
            `${error.message} Try again in ${error.retryAfterSeconds} seconds.`,
          );
        } else {
          setErrorMessage(error.message);
        }
      } else if (error instanceof Error) {
        setErrorMessage(error.message);
      } else {
        setErrorMessage('Sign in failed. Please check your credentials and connection.');
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-background px-4 py-8 text-foreground sm:px-6 flex flex-col">
      <header className="mx-auto flex w-full max-w-md items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-sm">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight">AURA</span>
              <Badge variant="primarySoft">Research</Badge>
            </div>
            <p className="text-[11px] text-muted-foreground">
              Adaptive User-aware Reasoning Assistant
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
        >
          {theme === 'light' ? (
            <Moon className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Sun className="h-4 w-4" aria-hidden="true" />
          )}
        </Button>
      </header>

      <main className="mx-auto my-auto w-full max-w-md py-6">
        <Card>
          <CardHeader className="space-y-1.5">
            <CardTitle className="flex items-center gap-2 text-lg">
              <KeyRound className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>Sign in to AURA</span>
            </CardTitle>
            <CardDescription>
              Access your private conversations, state controls, S4 profile, and research evaluations.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {noticeMessage && (
              <div
                role="status"
                className="rounded-xl border border-border bg-surface-subtle px-3.5 py-2.5 text-xs text-foreground"
              >
                {noticeMessage}
              </div>
            )}

            {errorMessage && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-danger/35 bg-danger/10 px-3.5 py-2.5 text-xs text-foreground"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
                <span>{errorMessage}</span>
              </div>
            )}

            <form className="space-y-4" onSubmit={(e) => void handleSubmit(e)}>
              <div className="space-y-1.5">
                <label htmlFor="login-username" className="block text-xs font-medium text-foreground">
                  Username
                </label>
                <input
                  id="login-username"
                  name="username"
                  type="text"
                  autoComplete="username"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="your.username"
                  className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="login-password" className="block text-xs font-medium text-foreground">
                  Password
                </label>
                <div className="relative flex items-center">
                  <input
                    id="login-password"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter your password"
                    className="w-full rounded-xl border border-border bg-background py-2 pl-3 pr-10 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-2 rounded-lg p-1.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    {showPassword ? (
                      <EyeOff className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Eye className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>

              <Button type="submit" className="w-full" disabled={submitting}>
                {submitting ? 'Signing in…' : 'Sign in'}
              </Button>
            </form>

            <p className="border-t border-border pt-4 text-center text-xs text-muted-foreground">
              Need an account?{' '}
              <Link
                to="/register"
                className="font-medium text-primary underline-offset-4 hover:underline"
              >
                Create a local account
              </Link>
            </p>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
