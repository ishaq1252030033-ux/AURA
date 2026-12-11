"""Shared context-window budgeting and deterministic segment trimming for AURA and S1-S4."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings
from app.core.errors import ApiError

ContextSegmentKind = Literal[
    "state_summary",
    "profile",
    "recent_history",
    "retrieved_memory",
    "document_chunk",
    "other",
]

MESSAGE_FRAMING_OVERHEAD_TOKENS = 6


@dataclass(frozen=True, slots=True)
class TokenEstimate:
    """Explicitly labeled token estimate using conservative character scaling."""

    tokens: int
    raw_chars: int
    estimated: Literal[True]
    method: Literal["chars_conservative"]
    safety_margin_ratio: float


@dataclass(frozen=True, slots=True)
class ContextSegment:
    """Optional memory/history/RAG segment competing for shared prompt budget."""

    segment_id: str
    kind: ContextSegmentKind
    label: str
    content: str
    priority: int  # Higher priority is kept ahead of lower priority; FIFO ties keep earlier order


@dataclass(frozen=True, slots=True)
class TrimmedSegmentRecord:
    """Audit entry explaining why an optional segment was dropped during trimming."""

    segment_id: str
    kind: ContextSegmentKind
    label: str
    estimated_tokens: int
    reason: str


@dataclass(frozen=True, slots=True)
class BudgetedContextResult:
    """Resolved prompt budget decision recording kept/trimmed segments and size accounting."""

    system_instructions: str
    current_request: str
    kept_segments: list[ContextSegment]
    trimmed_segments: list[TrimmedSegmentRecord]
    num_ctx: int
    max_output_tokens: int
    system_reserve_tokens: int
    available_input_tokens: int
    essential_tokens: int
    estimated_input_tokens: int
    estimation_method: Literal["chars_conservative"]
    safety_margin_ratio: float
    actual_prompt_tokens: int | None = None

    def with_actual_prompt_tokens(self, prompt_tokens: int | None) -> "BudgetedContextResult":
        """Return copy enriched with Ollama-measured input tokens when available."""
        return BudgetedContextResult(
            system_instructions=self.system_instructions,
            current_request=self.current_request,
            kept_segments=self.kept_segments,
            trimmed_segments=self.trimmed_segments,
            num_ctx=self.num_ctx,
            max_output_tokens=self.max_output_tokens,
            system_reserve_tokens=self.system_reserve_tokens,
            available_input_tokens=self.available_input_tokens,
            essential_tokens=self.essential_tokens,
            estimated_input_tokens=self.estimated_input_tokens,
            estimation_method=self.estimation_method,
            safety_margin_ratio=self.safety_margin_ratio,
            actual_prompt_tokens=prompt_tokens,
        )


def estimate_tokens(text: str, settings: Settings, *, extra_tokens: int = 0) -> TokenEstimate:
    """Estimate token count conservatively so UTF-8, code, and formatting do not overflow context."""
    raw_chars = len(text)
    if raw_chars == 0:
        tokens = extra_tokens
    else:
        base = raw_chars / settings.context_chars_per_token
        margined = math.ceil(base * (1.0 + settings.context_safety_margin_ratio))
        tokens = margined + extra_tokens
    return TokenEstimate(
        tokens=tokens,
        raw_chars=raw_chars,
        estimated=True,
        method="chars_conservative",
        safety_margin_ratio=settings.context_safety_margin_ratio,
    )


def apply_context_budget(
    *,
    system_instructions: str,
    current_request: str,
    optional_segments: list[ContextSegment],
    settings: Settings,
    num_ctx_override: int | None = None,
    max_output_override: int | None = None,
) -> BudgetedContextResult:
    """Reserve essential instructions, request, and output ceiling, trimming optional context deterministically."""
    num_ctx = num_ctx_override or settings.ollama_num_ctx
    max_output = max_output_override or settings.ollama_max_tokens
    reserve = settings.context_system_reserve_tokens
    available_input = num_ctx - max_output - reserve

    if available_input <= 0:
        raise ApiError(
            status_code=422,
            code="CONTEXT_BUDGET_INVALID",
            message=(
                f"Configured context window ({num_ctx}) is smaller than output + system reserves "
                f"({max_output + reserve})."
            ),
            details={
                "num_ctx": num_ctx,
                "max_output_tokens": max_output,
                "system_reserve_tokens": reserve,
            },
        )

    sys_est = estimate_tokens(
        system_instructions, settings, extra_tokens=MESSAGE_FRAMING_OVERHEAD_TOKENS
    )
    req_est = estimate_tokens(
        current_request, settings, extra_tokens=MESSAGE_FRAMING_OVERHEAD_TOKENS
    )
    essential_tokens = sys_est.tokens + req_est.tokens

    if essential_tokens > available_input:
        raise ApiError(
            status_code=422,
            code="CONTEXT_BUDGET_EXCEEDED",
            message=(
                "Essential system instructions and current request exceed the available context budget "
                f"({essential_tokens} > {available_input} estimated tokens)."
            ),
            details={
                "essential_tokens": essential_tokens,
                "available_input_tokens": available_input,
                "num_ctx": num_ctx,
                "max_output_tokens": max_output,
                "system_reserve_tokens": reserve,
                "estimation_method": "chars_conservative",
            },
        )

    remaining = available_input - essential_tokens
    indexed = list(enumerate(optional_segments))
    # Sort descending by priority; preserve original relative order within same priority via index
    prioritized = sorted(indexed, key=lambda pair: (-pair[1].priority, pair[0]))

    kept_by_idx: dict[int, ContextSegment] = {}
    trimmed_by_idx: dict[int, TrimmedSegmentRecord] = {}
    total_estimated = essential_tokens

    for orig_idx, seg in prioritized:
        seg_est = estimate_tokens(seg.content, settings, extra_tokens=MESSAGE_FRAMING_OVERHEAD_TOKENS)
        if seg_est.tokens <= remaining:
            kept_by_idx[orig_idx] = seg
            remaining -= seg_est.tokens
            total_estimated += seg_est.tokens
        else:
            trimmed_by_idx[orig_idx] = TrimmedSegmentRecord(
                segment_id=seg.segment_id,
                kind=seg.kind,
                label=seg.label,
                estimated_tokens=seg_est.tokens,
                reason=(
                    f"exceeds_remaining_budget ({seg_est.tokens} needed, {remaining} remaining)"
                ),
            )

    kept_ordered = [kept_by_idx[idx] for idx in sorted(kept_by_idx)]
    trimmed_ordered = [trimmed_by_idx[idx] for idx in sorted(trimmed_by_idx)]

    return BudgetedContextResult(
        system_instructions=system_instructions,
        current_request=current_request,
        kept_segments=kept_ordered,
        trimmed_segments=trimmed_ordered,
        num_ctx=num_ctx,
        max_output_tokens=max_output,
        system_reserve_tokens=reserve,
        available_input_tokens=available_input,
        essential_tokens=essential_tokens,
        estimated_input_tokens=total_estimated,
        estimation_method="chars_conservative",
        safety_margin_ratio=settings.context_safety_margin_ratio,
    )
