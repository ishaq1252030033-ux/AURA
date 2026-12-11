"""Validated Response Planner node for AURA using the shared OllamaAdapter + deterministic fallback."""

from __future__ import annotations

import re
from typing import Any

from app.agent.contracts import (
    AURA_GRAPH_VERSION,
    AURA_PLAN_PROMPT_VERSION,
    AURA_PLAN_SCHEMA_VERSION,
    AURA_RESPOND_PROMPT_VERSION,
    AppliedPreferenceRef,
    AuraPlanSchema,
    AuraValidatedPlan,
)
from app.agent.prompts import build_baseline_planning_messages, build_planning_messages
from app.core.config import Settings
from app.models.ollama_adapter import (
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaAdapterError,
    OllamaCallTelemetry,
    StructuredOutputResult,
)
from app.tools.calculator import is_valid_calculator_syntax

_ALLOWED_TOOLS = {"calculator", "document_rag"}

_ARITHMETIC_EXTRACT_RE = re.compile(
    r"(?:calculate|compute|evaluate|solve|what\s+is)\s+([0-9+\-*/%().\s^]+)\s*[?.!]*$",
    re.IGNORECASE,
)
_PURE_ARITHMETIC_RE = re.compile(r"^\s*([0-9+\-*/%().\s]+)\s*$")
_DOC_REF_RE = re.compile(
    r"\b(uploaded\s+(?:document|file|pdf|notes?)|selected\s+documents?|in\s+(?:my|the)\s+(?:document|pdf|file|notes?)|"
    r"according\s+to\s+(?:the\s+)?(?:document|pdf|file)|summarize\s+(?:the\s+)?(?:document|file|pdf))\b",
    re.IGNORECASE,
)
_PREFERENCE_ONLY_RE = re.compile(
    r"^\s*(?:i\s+prefer|keep\s+answers|respond\s+in|use\s+code|too\s+long|too\s+short|too\s+technical|from\s+now\s+on)\b",
    re.IGNORECASE,
)


def extract_arithmetic_candidate(text: str) -> str | None:
    """Heuristically extract a clean arithmetic expression only when clearly requested."""
    cleaned = " ".join(text.strip().split())
    m_pure = _PURE_ARITHMETIC_RE.match(cleaned)
    if m_pure:
        cand = m_pure.group(1).strip()
        if any(op in cand for op in ("+", "-", "*", "/", "%")):
            ok, _ = is_valid_calculator_syntax(cand)
            if ok:
                return cand
    m = _ARITHMETIC_EXTRACT_RE.search(cleaned)
    if m:
        cand = m.group(1).replace("^", "**").strip()
        if any(op in cand for op in ("+", "-", "*", "/", "%")):
            ok, _ = is_valid_calculator_syntax(cand)
            if ok:
                return cand
    # Also scan parenthesized or inline binary arithmetic preceded by calculate/compute/what is
    if re.search(r"\b(calculate|compute|evaluate)\b", cleaned, re.IGNORECASE):
        raw_expr = re.sub(r"^\s*(?:please\s+)?(?:calculate|compute|evaluate)\s+", "", cleaned, flags=re.IGNORECASE)
        raw_expr = raw_expr.rstrip("?.! ").strip()
        ok, _ = is_valid_calculator_syntax(raw_expr)
        if ok and any(op in raw_expr for op in ("+", "-", "*", "/", "%")):
            return raw_expr
    return None


def _build_applied_refs(effective_snapshot: dict[str, Any]) -> tuple[list[AppliedPreferenceRef], dict[str, str | None], str | None]:
    fields = effective_snapshot.get("fields", {})
    refs: list[AppliedPreferenceRef] = []
    style: dict[str, str | None] = {
        "answer_length": "balanced",
        "language": "en",
        "example_style": None,
        "knowledge_level": None,
        "urgency": None,
    }
    goal: str | None = effective_snapshot.get("active_task_goal")

    if isinstance(fields, dict):
        for key in sorted(fields.keys()):
            entry = fields[key]
            if not isinstance(entry, dict) or "value" not in entry:
                continue
            val = str(entry["value"])
            refs.append(
                AppliedPreferenceRef(
                    field_key=key,
                    value=val,
                    scope=str(entry.get("scope") or "persistent"),
                    origin=str(entry.get("origin") or "explicit"),
                    revision=int(entry.get("revision") or 1),
                )
            )
            if key in style:
                style[key] = val
            elif key == "current_goal":
                goal = val
    return refs, style, goal


def _is_pure_preference_or_ambiguous_message(text: str, extraction_outcome: str) -> bool:
    cleaned = " ".join(text.strip().split())
    if extraction_outcome == "clarification_needed":
        # Check if there is a real question/task clause separate from preference ambiguity
        clauses = [c.strip() for c in re.split(r"[.?!;\n]+", cleaned) if c.strip()]
        has_non_pref_question = any(
            not _PREFERENCE_ONLY_RE.match(c)
            and len(c.split()) >= 3
            and not re.search(r"\b(english\s+or|short\s+or\s+detailed|detailed\s+or\s+short)\b", c, re.IGNORECASE)
            for c in clauses
        )
        return not has_non_pref_question
    return False


def _deterministic_fallback_plan(
    *,
    user_message: str,
    selected_document_ids: list[str],
    ready_document_count: int,
    extraction_outcome: str,
    extraction_clarification: str | None,
    refs: list[AppliedPreferenceRef],
    style: dict[str, str | None],
    goal: str | None,
    reason: str,
) -> AuraValidatedPlan:
    calc_expr = extract_arithmetic_candidate(user_message)
    if calc_expr is not None:
        return AuraValidatedPlan(
            graph_version=AURA_GRAPH_VERSION,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="calculator",
            tool_name="calculator",
            validated_arguments={"expression": calc_expr},
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Selected calculator tool for arithmetic expression '{calc_expr}' ({reason}).",
            planning_method="deterministic_fallback",
            fallback_used=True,
            fallback_reason=reason,
        )

    if selected_document_ids or (ready_document_count > 0 and _DOC_REF_RE.search(user_message)):
        doc_query = " ".join(user_message.strip().split())[:500]
        return AuraValidatedPlan(
            graph_version=AURA_GRAPH_VERSION,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="document_rag",
            tool_name="document_rag",
            validated_arguments={
                "query": doc_query,
                "selected_document_ids": selected_document_ids,
            },
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Selected document_rag retrieval over {len(selected_document_ids) or 'owned'} document(s) ({reason}).",
            planning_method="deterministic_fallback",
            fallback_used=True,
            fallback_reason=reason,
        )

    if _is_pure_preference_or_ambiguous_message(user_message, extraction_outcome):
        return AuraValidatedPlan(
            graph_version=AURA_GRAPH_VERSION,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="clarification",
            tool_name=None,
            validated_arguments={
                "clarification_question": extraction_clarification
                or "Could you clarify what preference or topic you would like me to address?",
            },
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Selected clarification because no standalone task/question remained ({reason}).",
            planning_method="deterministic_fallback",
            fallback_used=True,
            fallback_reason=reason,
        )

    append_note = (
        extraction_clarification
        if (extraction_outcome == "clarification_needed" and extraction_clarification)
        else None
    )
    pref_str = ", ".join(f"{r.field_key}={r.value} ({r.scope})" for r in refs) or "default balanced style"
    return AuraValidatedPlan(
        graph_version=AURA_GRAPH_VERSION,
        plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
        plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
        respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
        action="direct",
        tool_name=None,
        validated_arguments={},
        selected_document_ids=selected_document_ids,
        applied_preferences=refs,
        response_style=style,
        current_goal=goal,
        decision_summary=f"Direct response applying {pref_str} ({reason}).",
        planning_method="deterministic_fallback",
        fallback_used=True,
        fallback_reason=reason,
        clarification_append_note=append_note,
    )


def _validate_parsed_plan_or_fallback(
    *,
    structured: StructuredOutputResult[AuraPlanSchema],
    user_message: str,
    selected_document_ids: list[str],
    ready_document_count: int,
    extraction_outcome: str,
    extraction_clarification: str | None,
    refs: list[AppliedPreferenceRef],
    style: dict[str, str | None],
    goal: str | None,
    pipeline_version: str = AURA_GRAPH_VERSION,
) -> AuraValidatedPlan:
    """Validate structured planner output against tool allowlists or fall back deterministically."""
    if not structured.succeeded or structured.parsed is None:
        plan = _deterministic_fallback_plan(
            user_message=user_message,
            selected_document_ids=selected_document_ids,
            ready_document_count=ready_document_count,
            extraction_outcome=extraction_outcome,
            extraction_clarification=extraction_clarification,
            refs=refs,
            style=style,
            goal=goal,
            reason=f"Planner JSON invalid after repair ({structured.validation_error or 'schema_error'})",
        )
        return plan.model_copy(update={"graph_version": pipeline_version})

    parsed: AuraPlanSchema = structured.parsed
    planning_method = "repaired_model" if structured.repaired else "model"

    arithmetic_candidate = extract_arithmetic_candidate(user_message)
    if parsed.tool_name is not None and parsed.tool_name not in _ALLOWED_TOOLS:
        plan = _deterministic_fallback_plan(
            user_message=user_message,
            selected_document_ids=selected_document_ids,
            ready_document_count=ready_document_count,
            extraction_outcome=extraction_outcome,
            extraction_clarification=extraction_clarification,
            refs=refs,
            style=style,
            goal=goal,
            reason=f"Disallowed tool '{parsed.tool_name}' rejected",
        )
        return plan.model_copy(update={"graph_version": pipeline_version})

    if parsed.action == "calculator":
        expr = parsed.calculator_expression or arithmetic_candidate or ""
        ok, err = is_valid_calculator_syntax(expr)
        if not ok:
            if arithmetic_candidate is not None:
                expr = arithmetic_candidate
                ok = True
            else:
                plan = _deterministic_fallback_plan(
                    user_message=user_message,
                    selected_document_ids=selected_document_ids,
                    ready_document_count=ready_document_count,
                    extraction_outcome=extraction_outcome,
                    extraction_clarification=extraction_clarification,
                    refs=refs,
                    style=style,
                    goal=goal,
                    reason=f"Invalid calculator expression ({err})",
                )
                return plan.model_copy(update={"graph_version": pipeline_version})
        return AuraValidatedPlan(
            graph_version=pipeline_version,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="calculator",
            tool_name="calculator",
            validated_arguments={"expression": expr},
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Calculator evaluation for '{expr}'.",
            planning_method=planning_method,
            fallback_used=False,
        )

    if arithmetic_candidate is not None and not _DOC_REF_RE.search(user_message):
        return AuraValidatedPlan(
            graph_version=pipeline_version,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="calculator",
            tool_name="calculator",
            validated_arguments={"expression": arithmetic_candidate},
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Selected calculator tool for arithmetic expression '{arithmetic_candidate}'.",
            planning_method="deterministic_fallback",
            fallback_used=True,
            fallback_reason="Planner skipped explicit arithmetic expression; routed to allowlisted calculator.",
        )

    if parsed.action == "document_rag" or (selected_document_ids and not _PREFERENCE_ONLY_RE.match(user_message)):
        doc_authorized = bool(selected_document_ids) or (
            ready_document_count > 0 and bool(_DOC_REF_RE.search(user_message))
        )
        if not doc_authorized:
            pref_desc = ", ".join(f"{r.field_key}={r.value}" for r in refs) or "default balanced style"
            return AuraValidatedPlan(
                graph_version=pipeline_version,
                plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
                plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
                respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
                action="direct",
                tool_name=None,
                validated_arguments={},
                selected_document_ids=[],
                applied_preferences=refs,
                response_style=style,
                current_goal=goal,
                decision_summary=f"Direct response applying {pref_desc}; document_rag not needed without selected/referenced documents.",
                planning_method=planning_method,
                fallback_used=parsed.action == "document_rag",
                fallback_reason="Prevented spurious document_rag without selected documents or explicit document reference."
                if parsed.action == "document_rag"
                else None,
            )

        query_text = " ".join((parsed.document_query or user_message).strip().split())[:500]
        return AuraValidatedPlan(
            graph_version=pipeline_version,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="document_rag",
            tool_name="document_rag",
            validated_arguments={
                "query": query_text,
                "selected_document_ids": selected_document_ids,
            },
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary=f"Document RAG retrieval across {len(selected_document_ids) or ready_document_count} owned document(s).",
            planning_method=planning_method if parsed.action == "document_rag" else "deterministic_fallback",
            fallback_used=parsed.action != "document_rag",
            fallback_reason=(
                "User explicitly attached documents for this turn; routed to document_rag."
                if parsed.action != "document_rag"
                else None
            ),
        )

    if parsed.action == "clarification" and not _is_pure_preference_or_ambiguous_message(
        user_message, extraction_outcome
    ):
        q_note = parsed.clarification_question or extraction_clarification
        return AuraValidatedPlan(
            graph_version=pipeline_version,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="direct",
            tool_name=None,
            validated_arguments={},
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary="Direct response preserving main question with brief clarification note.",
            planning_method=planning_method,
            fallback_used=False,
            clarification_append_note=q_note,
        )

    if parsed.action == "clarification":
        clar_q = (
            parsed.clarification_question
            or extraction_clarification
            or "Could you clarify what you would like me to adjust or explain?"
        )
        return AuraValidatedPlan(
            graph_version=pipeline_version,
            plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
            plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
            respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
            action="clarification",
            tool_name=None,
            validated_arguments={"clarification_question": clar_q},
            selected_document_ids=selected_document_ids,
            applied_preferences=refs,
            response_style=style,
            current_goal=goal,
            decision_summary="Requested clarification before guessing missing context.",
            planning_method=planning_method,
            fallback_used=False,
        )

    pref_str = ", ".join(f"{r.field_key}={r.value} ({r.scope})" for r in refs) or "default balanced style"
    append_note = (
        extraction_clarification
        if (extraction_outcome == "clarification_needed" and extraction_clarification)
        else None
    )
    return AuraValidatedPlan(
        graph_version=pipeline_version,
        plan_prompt_version=AURA_PLAN_PROMPT_VERSION,
        plan_schema_version=AURA_PLAN_SCHEMA_VERSION,
        respond_prompt_version=AURA_RESPOND_PROMPT_VERSION,
        action="direct",
        tool_name=None,
        validated_arguments={},
        selected_document_ids=selected_document_ids,
        applied_preferences=refs,
        response_style=style,
        current_goal=goal,
        decision_summary=f"Direct response applying {pref_str}.",
        planning_method=planning_method,
        fallback_used=False,
        clarification_append_note=append_note,
    )


async def generate_validated_aura_plan(
    *,
    user_id: Any,
    user_message: str,
    effective_snapshot: dict[str, Any],
    selected_document_ids: list[str],
    selected_document_titles: dict[str, str],
    ready_document_count: int,
    extraction_result: dict[str, Any],
    adapter: OllamaAdapter,
    settings: Settings,
    generation_config: dict[str, Any] | None = None,
    cancel_event: Any = None,
) -> tuple[AuraValidatedPlan, list[OllamaCallTelemetry]]:
    """Run model-based planning via OllamaAdapter with allowlist validation and bounded fallback."""
    refs, style, goal = _build_applied_refs(effective_snapshot)
    effective_fields = effective_snapshot.get("fields", {})
    extraction_outcome = str(extraction_result.get("outcome") or "no_op")
    extraction_clarification = extraction_result.get("clarification_question")

    messages = build_planning_messages(
        user_message=user_message,
        effective_fields=effective_fields if isinstance(effective_fields, dict) else {},
        active_task_goal=effective_snapshot.get("active_task_goal"),
        selected_document_titles=selected_document_titles,
        ready_document_count=ready_document_count,
        extraction_outcome=extraction_outcome,
        clarification_question=extraction_clarification,
    )
    plan_max_tok = int(
        (generation_config or {}).get("aura_plan_max_tokens", settings.aura_plan_max_tokens)
    )
    plan_cfg = FrozenGenerationConfig.from_run_config(
        generation_config,
        settings=settings,
        max_tokens_override=plan_max_tok,
        temperature_override=0.0,
    )

    try:
        structured = await adapter.generate_structured(
            user_id=user_id,
            messages=messages,
            output_schema=AuraPlanSchema,
            purpose="plan",
            schema_version=f"{AURA_PLAN_PROMPT_VERSION}/{AURA_PLAN_SCHEMA_VERSION}",
            config=plan_cfg,
            settings=settings,
            cancel_event=cancel_event,
        )
    except OllamaAdapterError:
        raise

    attempts = list(structured.attempts)
    plan = _validate_parsed_plan_or_fallback(
        structured=structured,
        user_message=user_message,
        selected_document_ids=selected_document_ids,
        ready_document_count=ready_document_count,
        extraction_outcome=extraction_outcome,
        extraction_clarification=extraction_clarification,
        refs=refs,
        style=style,
        goal=goal,
        pipeline_version=AURA_GRAPH_VERSION,
    )
    return plan, attempts


async def generate_validated_baseline_plan(
    *,
    system_type: str,
    user_id: Any,
    user_message: str,
    selected_document_ids: list[str],
    selected_document_titles: dict[str, str],
    ready_document_count: int,
    context_label: str | None,
    context_summary: str | None,
    context_method_version: str,
    adapter: OllamaAdapter,
    settings: Settings,
    generation_config: dict[str, Any] | None = None,
    cancel_event: Any = None,
) -> tuple[AuraValidatedPlan, list[OllamaCallTelemetry]]:
    """Run shared tool routing for S1-S4 seeing ONLY allowed baseline context (zero AURA state)."""
    messages = build_baseline_planning_messages(
        system_type=system_type,
        user_message=user_message,
        selected_document_titles=selected_document_titles,
        ready_document_count=ready_document_count,
        context_label=context_label,
        context_summary=context_summary,
    )
    plan_max_tok = int(
        (generation_config or {}).get("aura_plan_max_tokens", settings.aura_plan_max_tokens)
    )
    plan_cfg = FrozenGenerationConfig.from_run_config(
        generation_config,
        settings=settings,
        max_tokens_override=plan_max_tok,
        temperature_override=0.0,
    )
    try:
        structured = await adapter.generate_structured(
            user_id=user_id,
            messages=messages,
            output_schema=AuraPlanSchema,
            purpose="plan",
            schema_version=f"{AURA_PLAN_PROMPT_VERSION}/{AURA_PLAN_SCHEMA_VERSION}",
            config=plan_cfg,
            settings=settings,
            cancel_event=cancel_event,
        )
    except OllamaAdapterError:
        raise

    attempts = list(structured.attempts)
    baseline_style: dict[str, str | None] = {
        "answer_length": "balanced",
        "language": "en",
        "example_style": None,
        "knowledge_level": None,
        "urgency": None,
    }
    plan = _validate_parsed_plan_or_fallback(
        structured=structured,
        user_message=user_message,
        selected_document_ids=selected_document_ids,
        ready_document_count=ready_document_count,
        extraction_outcome="no_op",
        extraction_clarification=None,
        refs=[],
        style=baseline_style,
        goal=None,
        pipeline_version=f"{settings.baseline_prompt_bundle_version}/{context_method_version}",
    )
    return plan, attempts
