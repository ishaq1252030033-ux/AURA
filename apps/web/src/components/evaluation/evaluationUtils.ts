import type { DenominatorView, SystemType } from '@/api/evaluation';

export const STANDARD_SYSTEM_ORDER: SystemType[] = ['aura', 's1', 's2', 's3', 's4'];

export const ABLATION_SYSTEM_ORDER: SystemType[] = [
  'aura_no_update',
  'aura_no_conflict_resolution',
  'aura_no_state_planning',
];

export const SYSTEM_ORDER: SystemType[] = [...STANDARD_SYSTEM_ORDER, ...ABLATION_SYSTEM_ORDER];

export const SYSTEM_LABELS: Record<SystemType, string> = {
  aura: 'AURA',
  s1: 'S1 (Current Q)',
  s2: 'S2 (Recent 20)',
  s3: 'S3 (Vector Mem)',
  s4: 'S4 (Fixed Profile)',
  aura_no_update: 'AURA (No Update)',
  aura_no_conflict_resolution: 'AURA (No Conflict Res.)',
  aura_no_state_planning: 'AURA (No State Plan)',
};

export const SYSTEM_COLORS: Record<SystemType, string> = {
  aura: '#4338CA',
  s1: '#047857',
  s2: '#B45309',
  s3: '#0E7490',
  s4: '#7C3AED',
  aura_no_update: '#4F46E5',
  aura_no_conflict_resolution: '#DB2777',
  aura_no_state_planning: '#0284C7',
};

export interface MetricRatioPayload {
  name?: string;
  unit?: string;
  notes?: string;
  value: number | null;
  numerator: number | null;
  denominator: number | null;
  applicable: boolean;
  missing_count?: number;
  exclusion_count?: number;
}

export interface DualDenominatorMetricPayload {
  name?: string;
  all_eligible_attempted?: MetricRatioPayload;
  conditional_completed_only?: MetricRatioPayload;
}

export interface SystemEfficiencyPayload {
  cold_runs?: number;
  warm_runs?: number;
  total_runs?: number;
  completed_runs?: number;
  failed_runs?: number;
  cancelled_runs?: number;
  truncated_runs?: number;
  total_model_calls?: number;
  repair_and_retry_calls?: number;
  total_tokens_exact?: number | null;
  known_total_tokens_subtotal?: number;
  known_prompt_tokens_subtotal?: number;
  known_completion_tokens_subtotal?: number;
  known_wall_clock_ms_subtotal?: number;
  wall_clock_ms_mean_known?: number | null;
  incomplete_telemetry_runs?: number;
}

export interface SystemCoveragePayload {
  scheduled_turns?: number;
  attempted_turns?: number;
  completed_turns?: number;
  failed_turns?: number;
  cancelled_turns?: number;
  blocked_turns?: number;
  pending_turns?: number;
}

export interface SystemSummaryEntry {
  coverage?: SystemCoveragePayload;
  metrics?: {
    system_type?: SystemType;
    state_metrics?: Record<string, MetricRatioPayload>;
    tool_selection?: DualDenominatorMetricPayload;
    calculator_exact?: DualDenominatorMetricPayload;
    citation_id_validity?: DualDenominatorMetricPayload;
    explicit_constraints?: DualDenominatorMetricPayload;
    retrieval_empty_count?: number;
    retrieval_undefined_precision_cases?: number;
    retrieval_recall_over_labeled?: MetricRatioPayload;
    retrieval_precision_among_returned?: MetricRatioPayload;
    retrieval_fixed_precision_at_k?: MetricRatioPayload;
    rubric_summary?: {
      total_judgments?: number;
      scorable_judgments?: number;
      verdict_counts?: {
        correct?: number;
        partially_correct?: number;
        incorrect?: number;
        unscorable?: number;
      };
      strict_correct_rate_all?: number | null;
      strict_correct_rate_scorable?: number | null;
      preference_adherence_rate?: number | null;
      abstention_accuracy?: number | null;
      factual_grounding_rate?: number | null;
      mean_score?: number | null;
      eligible_responses_denominator?: number;
      reviewed_count?: number;
    } | null;
    efficiency?: SystemEfficiencyPayload;
  };
}

export interface HumanReviewSummaryPayload {
  rubric_version?: string;
  rubric_review_status?: string;
  eligible_responses?: number;
  dual_reviewed_count?: number;
  pending_count?: number;
  agreement_count?: number;
  disagreement_count?: number;
  disagreements_pending_adjudication_count?: number;
  adjudicated_count?: number;
  contains_synthetic_test_labels?: boolean;
  per_system?: Partial<
    Record<
      SystemType,
      {
        eligible_responses?: number;
        dual_reviewed?: number;
        agreements?: number;
        disagreements?: number;
        disagreements_pending_adjudication?: number;
        adjudicated_count?: number;
        pending_count?: number;
      }
    >
  >;
}

export interface ExperimentSummaryPayload {
  coverage?: {
    total_scheduled_turns?: number;
    attempted_turns?: number;
    completed_turns?: number;
    failed_turns?: number;
    blocked_turns?: number;
    cancelled_turns?: number;
    pending_turns?: number;
  };
  per_system?: Partial<Record<SystemType, SystemSummaryEntry>>;
  warmup_telemetry?: {
    status?: string;
    model_name?: string;
    model_digest?: string | null;
    total_tokens?: number | null;
    wall_clock_ms?: number | null;
    excluded_from_primary_totals?: boolean;
  } | null;
  rubric_review_status?: string;
  human_review_summary?: HumanReviewSummaryPayload;
}

export type MetricCellStatus =
  | 'measured'
  | 'na'
  | 'pending_review'
  | 'undefined'
  | 'unknown'
  | 'not_run';

export interface FormattedMetricCell {
  status: MetricCellStatus;
  primaryText: string;
  secondaryText: string | null;
  percentValue: number | null;
  numerator: number | null;
  denominator: number | null;
  notes: string;
}

export function formatRatioCell(
  metric: MetricRatioPayload | undefined | null,
  isSystemRun: boolean,
): FormattedMetricCell {
  if (!isSystemRun || !metric) {
    return {
      status: 'not_run',
      primaryText: 'Not run',
      secondaryText: null,
      percentValue: null,
      numerator: null,
      denominator: null,
      notes: 'System was not included or has no recorded runs yet.',
    };
  }
  if (metric.applicable === false) {
    return {
      status: 'na',
      primaryText: 'N/A',
      secondaryText: 'Does not apply',
      percentValue: null,
      numerator: null,
      denominator: null,
      notes: metric.notes ?? 'Metric does not apply to this system.',
    };
  }
  if (metric.value === null) {
    const den = metric.denominator ?? 0;
    if (den === 0) {
      return {
        status: 'undefined',
        primaryText: 'Undefined',
        secondaryText: '0/0 eligible',
        percentValue: null,
        numerator: metric.numerator ?? 0,
        denominator: 0,
        notes: metric.notes ?? 'Zero eligible turns in denominator.',
      };
    }
    return {
      status: 'unknown',
      primaryText: 'Unknown',
      secondaryText: 'Missing telemetry',
      percentValue: null,
      numerator: metric.numerator,
      denominator: metric.denominator,
      notes: metric.notes ?? 'Required telemetry was missing.',
    };
  }
  const pct = Math.round(metric.value * 1000) / 10;
  const numStr =
    metric.numerator !== null ? String(Math.round(metric.numerator * 100) / 100) : '?';
  const denStr =
    metric.denominator !== null ? String(Math.round(metric.denominator * 100) / 100) : '?';
  return {
    status: 'measured',
    primaryText: `${pct.toFixed(1)}%`,
    secondaryText: `${numStr}/${denStr}`,
    percentValue: pct,
    numerator: metric.numerator,
    denominator: metric.denominator,
    notes: metric.notes ?? '',
  };
}

export function pickDualMetric(
  dual: DualDenominatorMetricPayload | undefined,
  view: DenominatorView,
): MetricRatioPayload | undefined {
  if (!dual) return undefined;
  return view === 'conditional_completed_only'
    ? dual.conditional_completed_only
    : dual.all_eligible_attempted;
}

export function extractExperimentSummary(
  raw: Record<string, unknown> | null | undefined,
): ExperimentSummaryPayload {
  if (!raw || typeof raw !== 'object') return {};
  return raw as ExperimentSummaryPayload;
}
