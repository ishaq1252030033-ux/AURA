import { FileText, Info, Paperclip, Send, Square, X } from 'lucide-react';
import { useId, useRef, useState, type KeyboardEvent } from 'react';

import type { ApiDocumentItem } from '@/api/documents';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tooltip } from '@/components/ui/tooltip';
import { CHAT_INPUT_MAX_CHARS } from '@/types/aura';

export interface ChatComposerProps {
  value: string;
  onChange: (next: string) => void;
  systemName: string;
  textareaRef?: React.RefObject<HTMLTextAreaElement | null>;
  isGenerating?: boolean;
  submissionDisabled?: boolean;
  availabilityNotice?: string;
  availableDocuments?: ApiDocumentItem[];
  selectedDocumentIds?: string[];
  onToggleDocument?: (documentId: string) => void;
  onSend?: (text?: string) => void;
  onStop?: () => void;
}

export function ChatComposer({
  value,
  onChange,
  systemName,
  textareaRef: externalRef,
  isGenerating = false,
  submissionDisabled = true,
  availabilityNotice = 'Chat becomes available after model integration.',
  availableDocuments = [],
  selectedDocumentIds = [],
  onToggleDocument,
  onSend,
  onStop,
}: ChatComposerProps) {
  const internalRef = useRef<HTMLTextAreaElement>(null);
  const inputRef = externalRef ?? internalRef;
  const isComposingRef = useRef(false);
  const [isComposing, setIsComposing] = useState(false);
  const [docPickerOpen, setDocPickerOpen] = useState(false);
  const helperId = useId();
  const limitId = useId();

  const remaining = CHAT_INPUT_MAX_CHARS - value.length;
  const canSubmit =
    !submissionDisabled && !isGenerating && value.trim().length > 0 && remaining >= 0;

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Respect IME composition before acting on Enter
    if (event.nativeEvent.isComposing || isComposingRef.current || isComposing) {
      return;
    }

    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      // Read live textarea value so immediate Enter after fill/paste never hits a stale React closure
      const currentText = event.currentTarget.value;
      const canSubmitLive =
        !submissionDisabled &&
        !isGenerating &&
        currentText.trim().length > 0 &&
        CHAT_INPUT_MAX_CHARS - currentText.length >= 0;
      if (canSubmitLive && onSend) {
        onSend(currentText);
      }
    }
  }

  return (
    <div className="border-t border-border bg-card px-4 py-3 sm:px-6">
      <div className="mx-auto w-full max-w-[760px] space-y-2">
        <div className="rounded-2xl border border-border bg-background p-2.5 shadow-[var(--shadow-subtle)] focus-within:border-primary/50 focus-within:ring-2 focus-within:ring-ring/25 aura-transition">
          <label htmlFor={`composer-${systemName}`} className="sr-only">
            Message {systemName}
          </label>
          <textarea
            id={`composer-${systemName}`}
            ref={inputRef}
            rows={2}
            value={value}
            maxLength={CHAT_INPUT_MAX_CHARS}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onCompositionStart={() => {
              isComposingRef.current = true;
              setIsComposing(true);
            }}
            onCompositionEnd={() => {
              isComposingRef.current = false;
              setIsComposing(false);
            }}
            aria-describedby={`${helperId} ${limitId}`}
            placeholder={`Draft a message for ${systemName}...`}
            className="max-h-40 min-h-[52px] w-full resize-y bg-transparent px-1.5 py-1 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <Tooltip
                label={
                  submissionDisabled
                    ? 'Document selection is available once chat is active'
                    : 'Select ready uploaded documents for RAG grounding'
                }
                side="top"
              >
                <Button
                  type="button"
                  variant={docPickerOpen || selectedDocumentIds.length > 0 ? 'secondary' : 'ghost'}
                  size="icon-sm"
                  disabled={submissionDisabled || !onToggleDocument}
                  onClick={() => setDocPickerOpen((prev) => !prev)}
                  aria-expanded={docPickerOpen}
                  aria-label="Select documents for this turn"
                  title="Select documents for this turn"
                >
                  <Paperclip className="h-4 w-4" aria-hidden="true" />
                </Button>
              </Tooltip>
              {selectedDocumentIds.length > 0 && (
                <div className="flex flex-wrap items-center gap-1">
                  {selectedDocumentIds.map((docId) => {
                    const doc = availableDocuments.find((d) => d.id === docId);
                    return (
                      <Badge
                        key={docId}
                        variant="secondary"
                        className="gap-1 pr-1 text-[11px] font-normal"
                      >
                        <FileText className="h-3 w-3 text-primary" aria-hidden="true" />
                        <span className="max-w-[140px] truncate">{doc?.filename ?? docId}</span>
                        {onToggleDocument && (
                          <button
                            type="button"
                            onClick={() => onToggleDocument(docId)}
                            aria-label={`Remove ${doc?.filename ?? docId}`}
                            className="rounded p-0.5 hover:bg-background/60 cursor-pointer"
                          >
                            <X className="h-3 w-3" aria-hidden="true" />
                          </button>
                        )}
                      </Badge>
                    );
                  })}
                </div>
              )}
              <span id={helperId} className="text-[11px] text-muted-foreground">
                Enter to send · Shift+Enter for new line
              </span>
            </div>

            <div className="flex items-center gap-2">
              <span
                id={limitId}
                className="font-mono text-[11px] text-muted-foreground"
                aria-live="polite"
              >
                {value.length.toLocaleString()} / {CHAT_INPUT_MAX_CHARS.toLocaleString()}
              </span>

              {isGenerating ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={onStop}
                  aria-label="Stop generating response"
                >
                  <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                  <span>Stop</span>
                </Button>
              ) : (
                <Tooltip
                  label={submissionDisabled ? availabilityNotice : `Send message to ${systemName}`}
                  side="top"
                >
                  <Button
                    size="sm"
                    disabled={!canSubmit}
                    onClick={() => onSend?.(value)}
                    aria-label={
                      submissionDisabled
                        ? `Send disabled: ${availabilityNotice}`
                        : `Send message to ${systemName}`
                    }
                  >
                    <Send className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Send</span>
                  </Button>
                </Tooltip>
              )}
            </div>
          </div>
        </div>

        {docPickerOpen && !submissionDisabled && onToggleDocument && (
          <div className="rounded-2xl border border-border bg-card p-3 shadow-[var(--shadow-subtle)] space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-foreground">
                Select ready uploaded documents for RAG grounding
              </span>
              <button
                type="button"
                onClick={() => setDocPickerOpen(false)}
                className="text-[11px] text-muted-foreground hover:text-foreground cursor-pointer"
              >
                Done
              </button>
            </div>
            {availableDocuments.filter((d) => d.status === 'ready').length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No ready uploaded documents yet. Upload `.txt`, `.md`, or `.pdf` files in Documents.
              </p>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {availableDocuments
                  .filter((d) => d.status === 'ready')
                  .map((doc) => {
                    const checked = selectedDocumentIds.includes(doc.id);
                    return (
                      <button
                        key={doc.id}
                        type="button"
                        aria-pressed={checked}
                        onClick={() => onToggleDocument(doc.id)}
                        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs aura-transition cursor-pointer ${
                          checked
                            ? 'border-primary/50 bg-primary-soft text-primary-soft-foreground font-medium'
                            : 'border-border bg-surface-subtle text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        <FileText className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span className="max-w-[200px] truncate">{doc.filename}</span>
                      </button>
                    );
                  })}
              </div>
            )}
          </div>
        )}

        {submissionDisabled && (
          <p className="flex items-center gap-1.5 px-1 text-xs text-muted-foreground">
            <Info className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{availabilityNotice}</span>
          </p>
        )}
      </div>
    </div>
  );
}
