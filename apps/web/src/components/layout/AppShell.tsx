import { Menu, PanelLeftClose, PanelLeftOpen } from 'lucide-react';
import { useRef, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router';

import { RouteErrorBoundary } from '@/components/layout/RouteErrorBoundary';
import { Sidebar } from '@/components/layout/Sidebar';
import { Button } from '@/components/ui/button';
import { AccessibleDrawer } from '@/components/ui/dialog';
import { Tooltip } from '@/components/ui/tooltip';
import { loadSidebarCollapsed, saveSidebarCollapsed } from '@/lib/preferences';

export interface AppShellProps {
  children: ReactNode;
  onNewChat: () => void;
  newChatTriggerRef?: React.RefObject<HTMLButtonElement | null>;
}

export function AppShell({ children, onNewChat, newChatTriggerRef }: AppShellProps) {
  const location = useLocation();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [desktopSidebarCollapsed, setDesktopSidebarCollapsed] = useState(() =>
    loadSidebarCollapsed(),
  );
  const mobileMenuBtnRef = useRef<HTMLButtonElement>(null);

  function toggleDesktopSidebar() {
    setDesktopSidebarCollapsed((prev) => {
      const next = !prev;
      saveSidebarCollapsed(next);
      return next;
    });
  }

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-xl focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-primary-foreground focus:outline-none focus:ring-2 focus:ring-ring"
      >
        Skip to main content
      </a>

      {/* Desktop Left Sidebar (~232px) */}
      {!desktopSidebarCollapsed && (
        <aside
          aria-label="Workspace sidebar"
          className="hidden lg:flex lg:w-[232px] lg:shrink-0 lg:flex-col lg:border-r lg:border-border lg:bg-card"
        >
          <div className="flex-1 min-h-0">
            <Sidebar
              onNewChat={onNewChat}
              newChatButtonRef={newChatTriggerRef}
            />
          </div>
          <div className="border-t border-border px-3 py-2 flex justify-end">
            <Tooltip label="Collapse navigation sidebar" side="top">
              <Button
                variant="ghost"
                size="icon-sm"
                onClick={toggleDesktopSidebar}
                aria-label="Collapse navigation sidebar"
                title="Collapse navigation sidebar"
              >
                <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
              </Button>
            </Tooltip>
          </div>
        </aside>
      )}

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Compact Top Bar for Mobile/Tablet Nav Drawer or Collapsed Desktop Sidebar */}
        <div className="flex items-center justify-between gap-2 border-b border-border bg-card px-3 py-2 lg:hidden">
          <div className="flex items-center gap-2">
            <Button
              ref={mobileMenuBtnRef}
              variant="ghost"
              size="icon-sm"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileNavOpen}
              aria-controls="mobile-nav-drawer"
              title="Open navigation menu"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </Button>
            <span className="text-sm font-semibold tracking-tight">AURA</span>
          </div>
          <span className="text-xs text-muted-foreground">Research Workspace</span>
        </div>

        {desktopSidebarCollapsed && (
          <div className="hidden lg:flex items-center gap-2 border-b border-border bg-card px-4 py-2">
            <Tooltip label="Expand navigation sidebar" side="bottom">
              <Button
                variant="outline"
                size="sm"
                onClick={toggleDesktopSidebar}
                aria-label="Expand navigation sidebar"
                title="Expand navigation sidebar"
              >
                <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
                <span>Navigation</span>
              </Button>
            </Tooltip>
          </div>
        )}

        <main id="main-content" className="flex min-h-0 min-w-0 flex-1 flex-col">
          <RouteErrorBoundary resetKey={location.pathname}>
            {children}
          </RouteErrorBoundary>
        </main>
      </div>

      {/* Mobile / Narrow Viewport Navigation Drawer */}
      <AccessibleDrawer
        open={mobileNavOpen}
        onClose={() => setMobileNavOpen(false)}
        side="left"
        title="Navigation"
        returnFocusRef={mobileMenuBtnRef}
      >
        <div id="mobile-nav-drawer" className="h-full">
          <Sidebar
            onNewChat={() => {
              setMobileNavOpen(false);
              onNewChat();
            }}
            onNavigate={() => setMobileNavOpen(false)}
          />
        </div>
      </AccessibleDrawer>
    </div>
  );
}
