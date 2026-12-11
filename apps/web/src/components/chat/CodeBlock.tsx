import { Check, Copy } from 'lucide-react';
import { useState } from 'react';

import { Button } from '@/components/ui/button';
import { copyTextSafe } from '@/lib/clipboard';

export interface CodeBlockProps {
  code: string;
  language?: string;
}

export function CodeBlock({ code, language = 'text' }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    const ok = await copyTextSafe(code);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  }

  return (
    <div className="my-3 w-full max-w-full overflow-hidden rounded-xl border border-border bg-surface-subtle">
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-1.5 text-xs text-muted-foreground">
        <span className="font-mono font-medium lowercase">{language || 'text'}</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void handleCopy()}
          aria-label={copied ? 'Code copied to clipboard' : `Copy ${language} code`}
          className="h-7 gap-1.5 rounded-lg px-2 text-xs"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-success" aria-hidden="true" />
              <span className="text-success">Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Copy</span>
            </>
          )}
        </Button>
      </div>
      <pre className="w-full max-w-full overflow-x-auto p-3.5 font-mono text-xs leading-relaxed text-foreground">
        <code>{code}</code>
      </pre>
      <span className="sr-only" aria-live="polite">
        {copied ? 'Code copied to clipboard.' : ''}
      </span>
    </div>
  );
}
