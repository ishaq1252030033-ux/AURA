import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BarChart3,
  BookOpen,
  FileText,
  FlaskConical,
  History,
  Layers,
  LogOut,
  MessageSquare,
  MessageSquarePlus,
  Settings,
  Sparkles,
  Trash2,
  UserCheck,
} from 'lucide-react';
import { NavLink, useLocation, useNavigate, useSearchParams } from 'react-router';

import { deleteConversation } from '@/api/chat';
import { fetchConversations } from '@/api/state';
import { useAuth } from '@/components/auth/AuthContext';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { broadcastAuraSync } from '@/lib/crossTabSync';
import { cn } from '@/lib/utils';

export interface SidebarProps {
  onNewChat: () => void;
  onNavigate?: () => void;
  newChatButtonRef?: React.Ref<HTMLButtonElement>;
}

const PRIMARY_LINKS = [
  { to: '/aura', label: 'AURA', icon: Sparkles },
  { to: '/s1', label: 'S1 · Question only', icon: MessageSquare },
  { to: '/s2', label: 'S2 · Recent history', icon: History },
  { to: '/s3', label: 'S3 · Retrieved memory', icon: BookOpen },
  { to: '/s4', label: 'S4 · Fixed profile', icon: UserCheck },
  { to: '/evaluation', label: 'Evaluation', icon: BarChart3 },
] as const;

const UTILITY_LINKS = [
  { to: '/documents', label: 'Documents', icon: FileText },
  { to: '/settings', label: 'Settings', icon: Settings },
] as const;

function NavItem({
  to,
  label,
  icon: Icon,
  onNavigate,
  badge,
}: {
  to: string;
  label: string;
  icon: typeof Sparkles;
  onNavigate?: () => void;
  badge?: string;
}) {
  return (
    <NavLink
      to={to}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'group flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-sm font-medium aura-transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
          isActive
            ? 'bg-primary-soft text-primary-soft-foreground shadow-2xs'
            : 'text-muted-foreground hover:bg-surface-subtle hover:text-foreground',
        )
      }
    >
      {({ isActive }) => (
        <>
          <span className="flex min-w-0 items-center gap-2.5">
            <Icon
              className={cn(
                'h-4 w-4 shrink-0',
                isActive
                  ? 'text-primary-soft-foreground'
                  : 'text-muted-foreground group-hover:text-foreground',
              )}
              aria-hidden="true"
            />
            <span className="truncate">{label}</span>
          </span>
          {badge && (
            <Badge variant="outline" className="shrink-0 px-1.5 py-0 text-[10px]">
              {badge}
            </Badge>
          )}
        </>
      )}
    </NavLink>
  );
}

export function Sidebar({ onNewChat, onNavigate, newChatButtonRef }: SidebarProps) {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const activeConversationId = searchParams.get('c');
  const routeSegment = location.pathname.replace(/^\/+/, '').split('/')[0] || 'aura';
  const activeSystemFilter = (['aura', 's1', 's2', 's3', 's4'] as const).includes(
    routeSegment as 'aura' | 's1' | 's2' | 's3' | 's4',
  )
    ? (routeSegment as 'aura' | 's1' | 's2' | 's3' | 's4')
    : null;

  const conversationsQuery = useQuery({
    queryKey: ['aura-conversations', user?.id],
    queryFn: ({ signal }) => fetchConversations(signal),
    enabled: Boolean(user),
    retry: false,
  });

  const visibleConversations = (conversationsQuery.data ?? []).filter((conv) =>
    activeSystemFilter ? conv.system_type === activeSystemFilter : true,
  );

  const deleteConvMutation = useMutation({
    mutationFn: (conversationId: string) => deleteConversation(conversationId),
    onSuccess: async (_, deletedId) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['aura-conversations', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['state-overview', user?.id] }),
        queryClient.invalidateQueries({ queryKey: ['state-events', user?.id] }),
      ]);
      queryClient.removeQueries({ queryKey: ['conversation-detail', user?.id] });
      if (user?.id) {
        broadcastAuraSync({ type: 'conversation_deleted', userId: user.id, conversationId: deletedId });
      }
      if (activeConversationId === deletedId) {
        navigate(location.pathname, { replace: true });
      }
    },
  });

  async function handleSignOut() {
    await signOut();
    onNavigate?.();
    navigate('/login', { replace: true });
  }

  return (
    <div className="flex h-full flex-col bg-card text-card-foreground">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3.5">
        <NavLink
          to="/aura"
          onClick={onNavigate}
          className="flex items-center gap-2.5 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-xs">
            <Layers className="h-4 w-4" aria-hidden="true" />
          </span>
          <span className="flex flex-col">
            <span className="text-sm font-semibold tracking-tight text-foreground">AURA</span>
            <span className="text-[11px] leading-tight text-muted-foreground">
              Research Workspace
            </span>
          </span>
        </NavLink>
      </div>

      <div className="p-3">
        <Button
          ref={newChatButtonRef}
          variant="outline"
          className="w-full justify-start gap-2 rounded-xl border-border bg-background hover:bg-surface-subtle"
          onClick={onNewChat}
        >
          <MessageSquarePlus className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>New chat</span>
        </Button>
      </div>

      <nav aria-label="Primary workspace navigation" className="space-y-1 px-3">
        <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Systems &amp; Research
        </p>
        {PRIMARY_LINKS.map((item) => (
          <NavItem
            key={item.to}
            to={item.to}
            label={item.label}
            icon={item.icon}
            onNavigate={onNavigate}
          />
        ))}
      </nav>

      <div className="mt-5 flex-1 overflow-y-auto px-3">
        <p className="px-2 pb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          {activeSystemFilter ? `${activeSystemFilter.toUpperCase()} conversations` : 'Recent conversations'}
        </p>
        {visibleConversations.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border bg-surface-subtle/60 p-3 text-xs leading-relaxed text-muted-foreground">
            {activeSystemFilter
              ? `No saved ${activeSystemFilter.toUpperCase()} conversations yet. Send a message here to start a persisted thread.`
              : 'No saved conversations yet. Start a message in any system to save a thread.'}
          </div>
        ) : (
          <ul className="space-y-1">
            {visibleConversations.map((conv) => {
              const isSelected = activeConversationId === conv.id;
              return (
                <li key={conv.id} className="group flex items-center gap-1">
                  <NavLink
                    to={`/${conv.system_type}?c=${encodeURIComponent(conv.id)}`}
                    onClick={onNavigate}
                    className={cn(
                      'flex min-w-0 flex-1 items-center gap-2 rounded-xl px-2.5 py-1.5 text-xs aura-transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                      isSelected
                        ? 'bg-primary-soft font-medium text-primary-soft-foreground'
                        : 'text-muted-foreground hover:bg-surface-subtle hover:text-foreground',
                    )}
                    title={conv.title || 'Untitled conversation'}
                  >
                    <MessageSquare className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">{conv.title || 'Untitled conversation'}</span>
                    {!activeSystemFilter && (
                      <span className="ml-auto shrink-0 rounded bg-surface-subtle px-1 text-[10px] font-mono uppercase text-muted-foreground">
                        {conv.system_type}
                      </span>
                    )}
                  </NavLink>
                  <button
                    type="button"
                    disabled={deleteConvMutation.isPending}
                    onClick={() => deleteConvMutation.mutate(conv.id)}
                    aria-label={`Delete conversation ${conv.title || conv.id}`}
                    title="Delete conversation"
                    className="rounded-lg p-1.5 text-muted-foreground opacity-70 hover:bg-destructive-soft hover:text-destructive hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-pointer"
                  >
                    <Trash2 className="h-3 w-3" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="mt-auto border-t border-border p-3 space-y-1">
        {UTILITY_LINKS.map((item) => (
          <NavItem
            key={item.to}
            to={item.to}
            label={item.label}
            icon={item.icon}
            onNavigate={onNavigate}
          />
        ))}
        {import.meta.env.DEV && (
          <NavItem
            to="/preview"
            label="Component preview"
            icon={FlaskConical}
            badge="DEV"
            onNavigate={onNavigate}
          />
        )}
        {user ? (
          <div className="mt-2 flex items-center justify-between gap-2 rounded-xl border border-border bg-surface-subtle/70 px-2.5 py-2">
            <div className="min-w-0">
              <p className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
                Signed in
              </p>
              <p className="truncate text-xs font-medium text-foreground" title={user.username}>
                {user.username}
              </p>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={() => void handleSignOut()}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        ) : (
          <NavLink
            to="/login"
            onClick={onNavigate}
            className="mt-2 flex items-center justify-center rounded-xl border border-border px-3 py-2 text-xs font-medium text-foreground hover:bg-surface-subtle"
          >
            Sign in
          </NavLink>
        )}
      </div>
    </div>
  );
}
