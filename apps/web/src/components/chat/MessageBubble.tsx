import { AlertCircle, Bot, Check, Copy, Eye, User } from 'lucide-react';
import { Fragment, useState } from 'react';

import { CodeBlock } from '@/components/chat/CodeBlock';
import { SourceCitations } from '@/components/chat/SourceCitations';
import { RetryStopControls } from '@/components/chat/ThreadControls';
import { ToolResultSummary } from '@/components/chat/ToolResultSummary';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { copyTextSafe } from '@/lib/clipboard';
import { cn } from '@/lib/utils';
import type { ChatMessageViewModel, SourceCitationViewModel } from '@/types/aura';

type ContentSegment =
  | { type: 'text'; text: string }
  | { type: 'code'; language: string; code: string };

function parseMessageContent(raw: string): ContentSegment[] {
  const segments: ContentSegment[] = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;

  for (const match of raw.matchAll(fenceRegex)) {
    const index = match.index ?? 0;
    if (index > lastIndex) {
      segments.push({ type: 'text', text: raw.slice(lastIndex, index) });
    }
    segments.push({
      type: 'code',
      language: match[1] || 'text',
      code: match[2].replace(/\r?\n$/, ''),
    });
    lastIndex = index + match[0].length;
  }

  if (lastIndex < raw.length) {
    segments.push({ type: 'text', text: raw.slice(lastIndex) });
  }

  return segments.length > 0 ? segments : [{ type: 'text', text: raw }];
}

function renderInlineText(text: string) {
  const parts = text.split(/(`[^`\n]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith('`') && part.endsWith('`') && part.length >= 2) {
      return (
        <code
          key={idx}
          className="rounded-md border border-border bg-surface-subtle px-1.5 py-0.5 font-mono text-[0.85em] text-foreground break-all"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

export interface MessageBubbleProps {
  message: ChatMessageViewModel;
  isSelected?: boolean;
  onSelectDecision?: (messageId: string) => void;
  onRetryMessage?: (messageId: string) => void;
  onInspectSource?: (citation: SourceCitationViewModel) => void;
}

export function MessageBubble({
  message,
  isSelected = false,
  onSelectDecision,
  onRetryMessage,
  onInspectSource,
}: MessageBubbleProps) {
  const isUser = message.role === 'user';
  const [copied, setCopied] = useState(false);
  const segments = parseMessageContent(message.content);
  const canInspectDecision = !isUser && Boolean(message.decisionRecord && onSelectDecision);
  const canCopy = !isUser && message.content.trim().length > 0;

  async function handleCopyMessage() {
    const ok = await copyTextSafe(message.content);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  }

  return (
    <article
      data-testid={`message-bubble-${message.role}`}
      aria-label={`${isUser ? 'User' : 'Assistant'} message`}
      className={cn('flex w-full gap-3', isUser ? 'justify-end' : 'justify-start')}
    >
      {!isUser && (
        <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-border bg-card text-primary shadow-2xs">
          <Bot className="h-4 w-4" aria-hidden="true" />
        </div>
      )}

      <div
        className={cn(
          'min-w-0 max-w-full rounded-2xl border px-4 py-3 text-sm leading-relaxed shadow-[var(--shadow-subtle)] aura-transition',
          isUser
            ? 'max-w-[85%] border-primary/20 bg-primary text-primary-foreground'
            : 'flex-1 border-border bg-card text-card-foreground',
          isSelected && !isUser && 'ring-2 ring-ring',
        )}
      >
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span
            className={cn(
              'font-medium',
              isUser ? 'text-primary-foreground' : 'text-foreground',
            )}
          >
            {isUser ? 'You' : 'Assistant'}
          </span>
          <div className="flex items-center gap-2">
            {message.isStopped && (
              <Badge variant="warning" className="text-[10px]">
                Stopped
              </Badge>
            )}
            {message.isTruncated && (
              <Badge variant="outline" className="text-[10px]">
                Truncated (token limit)
              </Badge>
            )}
            <time
              className={cn(
                'text-[11px]',
                isUser ? 'text-primary-foreground/95' : 'text-muted-foreground',
              )}
            >
              {message.timestamp}
            </time>
            {canCopy && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void handleCopyMessage()}
                aria-label={copied ? 'Response copied to clipboard' : 'Copy response text'}
                className="h-6 gap-1 rounded-lg px-2 text-[11px]"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-success" aria-hidden="true" />
                    <span className="text-success">Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" aria-hidden="true" />
                    <span>Copy</span>
                  </>
                )}
              </Button>
            )}
            {canInspectDecision && (
              <Button
                variant={isSelected ? 'secondary' : 'ghost'}
                size="sm"
                onClick={() => onSelectDecision?.(message.id)}
                aria-pressed={isSelected}
                className="h-6 rounded-lg px-2 text-[11px]"
              >
                <Eye className="h-3 w-3" aria-hidden="true" />
                <span>{isSelected ? 'Inspecting' : 'Inspect turn'}</span>
              </Button>
            )}
          </div>
        </div>

        <div className="min-w-0 space-y-2 break-words [overflow-wrap:anywhere]">
          {segments.map((segment, index) =>
            segment.type === 'code' ? (
              <CodeBlock key={index} code={segment.code} language={segment.language} />
            ) : (
              <p key={index} className="whitespace-pre-wrap">
                {renderInlineText(segment.text)}
              </p>
            ),
          )}
        </div>

        {message.isTruncated && !message.isStopped && (
          <p
            data-testid="message-truncated-notice"
            className="mt-2.5 flex items-center gap-1.5 rounded-xl border border-warning-border bg-warning-soft px-2.5 py-1.5 text-[11px] text-warning"
          >
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              Response reached the shared output token limit and may be incomplete.
            </span>
          </p>
        )}

        {message.isStopped && !message.errorMessage && onRetryMessage && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-warning-border bg-warning-soft p-3 text-xs text-warning">
            <span className="flex items-center gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>Generation stopped before completion.</span>
            </span>
            <RetryStopControls
              hasError
              onRetry={() => onRetryMessage(message.id)}
            />
          </div>
        )}

        {message.errorMessage && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive-border bg-destructive-soft p-3 text-xs text-destructive">
            <span className="flex items-center gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{message.errorMessage}</span>
            </span>
            <RetryStopControls
              hasError
              onRetry={() => onRetryMessage?.(message.id)}
            />
          </div>
        )}

        {message.toolResults && message.toolResults.length > 0 && (
          <ToolResultSummary toolResults={message.toolResults} />
        )}

        {message.citations && message.citations.length > 0 && (
          <SourceCitations citations={message.citations} onInspectSource={onInspectSource} />
        )}
      </div>

      {isUser && (
        <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-secondary text-secondary-foreground">
          <User className="h-4 w-4" aria-hidden="true" />
        </div>
      )}
    </article>
  );
}
