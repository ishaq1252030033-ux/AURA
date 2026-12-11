import { BarChart3, FileText, MessageSquare } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import { ChatWorkspace } from '@/components/chat/ChatWorkspace';
import {
  DocumentUploadCard,
  DocumentWorkspaceGrid,
} from '@/components/documents/DocumentComponents';
import {
  EvaluationCaseDetailList,
  EvaluationCharts,
  EvaluationComparisonMatrix,
  EvaluationControlBar,
  EvaluationProgress,
} from '@/components/evaluation/EvaluationComponents';
import { AuraInspector, type InspectorTabKey } from '@/components/inspector/AuraInspector';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  PREVIEW_CHANGE_EVENTS,
  PREVIEW_DOCUMENTS,
  PREVIEW_EXPERIMENT,
  PREVIEW_MESSAGES,
  PREVIEW_PIPELINE_STAGES,
  PREVIEW_STATE_ITEMS,
} from '@/dev/previewFixtures';
import { SYSTEM_CONFIGS } from '@/lib/systems';

type PreviewSection = 'chat' | 'evaluation' | 'documents';

export function PreviewPage() {
  const [section, setSection] = useState<PreviewSection>('chat');
  const [draft, setDraft] = useState('');
  const [desktopInspectorOpen, setDesktopInspectorOpen] = useState(true);
  const [mobileInspectorOpen, setMobileInspectorOpen] = useState(false);
  const [isDesktop, setIsDesktop] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 1024 : true,
  );
  const [inspectorTab, setInspectorTab] = useState<InspectorTabKey>('preferences');
  const [selectedMessageId, setSelectedMessageId] = useState<string>('msg_a2');
  const [selectedDocId, setSelectedDocId] = useState<string>('doc_1');
  const inspectorToggleRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    function handleResize() {
      setIsDesktop(window.innerWidth >= 1024);
    }
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  const inspectorOpen = isDesktop ? desktopInspectorOpen : mobileInspectorOpen;

  function handleToggleInspector() {
    if (isDesktop) {
      setDesktopInspectorOpen((prev) => !prev);
    } else {
      setMobileInspectorOpen((prev) => !prev);
    }
  }

  const assistantDecisions = PREVIEW_MESSAGES.filter((m) => m.decisionRecord);
  const activeDecision =
    assistantDecisions.find((m) => m.id === selectedMessageId)?.decisionRecord ??
    assistantDecisions[assistantDecisions.length - 1]?.decisionRecord ??
    null;

  const turnOptions = assistantDecisions.map((m) => ({
    messageId: m.id,
    label: m.decisionRecord?.turnId ?? m.id,
  }));

  function handleSelectMessage(messageId: string) {
    setSelectedMessageId(messageId);
    if (isDesktop) {
      setDesktopInspectorOpen(true);
    } else {
      setMobileInspectorOpen(true);
    }
    setInspectorTab('this-response');
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {/* Explicit Sample Data Banner & Section Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-warning-border bg-warning-soft px-4 py-2.5 sm:px-6">
        <div className="flex items-center gap-2">
          <Badge variant="warning">DEV ONLY</Badge>
          <span className="text-xs font-semibold text-warning sm:text-sm">
            Sample data — component preview
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Preview sections">
          <Button
            variant={section === 'chat' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setSection('chat')}
          >
            <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
            <span>AURA Chat &amp; Inspector</span>
          </Button>
          <Button
            variant={section === 'evaluation' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setSection('evaluation')}
          >
            <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Evaluation</span>
          </Button>
          <Button
            variant={section === 'documents' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setSection('documents')}
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Documents</span>
          </Button>
        </div>
      </div>

      {section === 'chat' && (
        <div className="flex min-h-0 min-w-0 flex-1">
          <ChatWorkspace
            system={SYSTEM_CONFIGS.aura}
            draft={draft}
            onDraftChange={setDraft}
            messages={PREVIEW_MESSAGES}
            selectedMessageId={selectedMessageId}
            onSelectMessage={handleSelectMessage}
            showInspectorToggle
            inspectorOpen={inspectorOpen}
            onToggleInspector={handleToggleInspector}
            inspectorToggleRef={inspectorToggleRef}
            processingStages={PREVIEW_PIPELINE_STAGES}
            submissionDisabled
            onRetryThread={() => undefined}
          />

          <AuraInspector
            open={inspectorOpen}
            onCloseMobile={() => setMobileInspectorOpen(false)}
            toggleTriggerRef={inspectorToggleRef}
            activeTab={inspectorTab}
            onTabChange={setInspectorTab}
            stateItems={PREVIEW_STATE_ITEMS}
            decisionRecord={activeDecision}
            turnOptions={turnOptions}
            onSelectTurn={handleSelectMessage}
            changeEvents={PREVIEW_CHANGE_EVENTS}
            hasActiveTask
            controlsDisabled
          />
        </div>
      )}

      {section === 'evaluation' && (
        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8">
          <div className="mx-auto max-w-5xl space-y-6">
            <EvaluationControlBar
              defaultModel="qwen2.5:1.5b"
              experimentModel="qwen2.5:3b"
              runDisabled
            />
            <EvaluationProgress experiment={PREVIEW_EXPERIMENT} />
            <EvaluationComparisonMatrix metrics={PREVIEW_EXPERIMENT.metrics} />
            <EvaluationCharts metrics={PREVIEW_EXPERIMENT.metrics} />
            <EvaluationCaseDetailList cases={PREVIEW_EXPERIMENT.caseDetails} />
          </div>
        </div>
      )}

      {section === 'documents' && (
        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8">
          <div className="mx-auto max-w-5xl space-y-6">
            <DocumentUploadCard disabled />
            <DocumentWorkspaceGrid
              documents={PREVIEW_DOCUMENTS}
              selectedDocId={selectedDocId}
              onSelectDoc={setSelectedDocId}
              actionsDisabled
            />
          </div>
        </div>
      )}
    </div>
  );
}

export default PreviewPage;
