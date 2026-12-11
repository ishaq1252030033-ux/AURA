"""Conservative clause-by-clause deterministic fallback & missing-clause correction rescue."""

from __future__ import annotations

import re
import unicodedata

from app.extraction.contracts import (
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractionInput,
    ExtractionResult,
    ValidatedExtractionProposal,
)
from app.extraction.validator import (
    _extract_sentence_for_span,
    _has_unresolved_contradiction_text,
    _resolve_self_corrections_and_conflicts,
    check_missing_prior_context,
    is_quoted_or_hypothetical_span,
    is_third_person_or_negated_span,
    normalize_extracted_value,
    split_clauses_with_spans,
)

_PERSISTENT_CUE_RE = re.compile(
    r"\b(?:from\s+now\s+on|always|going\s+forward|by\s+default|i\s+prefer|actually,?\s+i\s+prefer)\b",
    re.IGNORECASE,
)
_TASK_CUE_RE = re.compile(
    r"\b(?:until\s+this\s+task\s+is\s+(?:finished|done|complete)|for\s+this\s+task)\b",
    re.IGNORECASE,
)
_TURN_CUE_RE = re.compile(
    r"\b(?:for\s+this\s+answer\s+only|for\s+this\s+answer|this\s+turn\s+only|just\s+this\s+once|just\s+for\s+now|for\s+this\s+question)\b",
    re.IGNORECASE,
)

_EXPLICIT_PATTERNS: list[
    tuple[
        re.Pattern[str],
        str,  # field_key
        str,  # normalized value or '$1'
        str,  # default_scope when explicit cue missing
        str,  # reason
    ]
] = [
    (
        re.compile(
            r"\b(?:keep\s+(?:your\s+)?answers?\s+short|keep\s+the\s+explanations?\s+short|keep\s+it\s+short|make\s+it\s+concise|concise\s+answers?|brief\s+answers?|short\s+answers?|concise\s+explanations?|do\s+not\s+use\s+long\s+explanations?|don't\s+use\s+long\s+explanations?|avoid\s+long\s+explanations?)\b",
            re.IGNORECASE,
        ),
        "answer_length",
        "concise",
        "turn",
        "Explicit user instruction for concise answers.",
    ),
    (
        re.compile(
            r"\b(?:explain\s+in\s+detail|detailed\s+explanations?|detailed\s+answers?|make\s+it\s+detailed|keep\s+(?:your\s+)?answers?\s+detailed|prefer\s+detailed|prefer\s+detail)\b",
            re.IGNORECASE,
        ),
        "answer_length",
        "detailed",
        "turn",
        "Explicit user instruction for detailed explanations.",
    ),
    (
        re.compile(r"\bstep[\s-]+by[\s-]+step\b", re.IGNORECASE),
        "answer_length",
        "step_by_step",
        "turn",
        "User requested step-by-step response structure.",
    ),
    (
        re.compile(
            r"\b(?:use\s+python\s+examples?|python\s+(?:code\s+)?examples?|code[\s-]+first|code\s+examples?)\b",
            re.IGNORECASE,
        ),
        "example_style",
        "code_first",
        "turn",
        "User requested Python/code examples.",
    ),
    (
        re.compile(r"\breal[\s-]+world\s+examples?\b", re.IGNORECASE),
        "example_style",
        "real_world",
        "turn",
        "User requested real-world examples.",
    ),
    (
        re.compile(r"\bexplain\s+mathematically\b|\bmathematical\s+examples?\b", re.IGNORECASE),
        "example_style",
        "mathematical",
        "turn",
        "User requested mathematical explanation style.",
    ),
    (
        re.compile(
            r"\b(?:in\s+simple\s+language|use\s+simpler\s+words?|at\s+a\s+beginner\s+level|like\s+i(?:'m|\s+am)\s+a\s+beginner|beginner\s+level|beginner[\s-]friendly)\b",
            re.IGNORECASE,
        ),
        "knowledge_level",
        "beginner",
        "turn",
        "User requested simpler/beginner complexity level.",
    ),
    (
        re.compile(
            r"\b(?:i\s+meant|respond\s+in|answer\s+in|reply\s+in|use|switch\s+to|write\s+in)\s+(english|urdu|hindi|spanish|french|arabic|german|chinese|bilingual_en_ur)\b",
            re.IGNORECASE,
        ),
        "language",
        "$1",
        "turn",
        "User specified preferred response language.",
    ),
    (
        re.compile(r"\b(?:for\s+my\s+(.{3,80}?)\s+tomorrow)\b", re.IGNORECASE),
        "current_goal",
        "Prepare for $1 tomorrow",
        "task",
        "User stated a goal for an upcoming tomorrow review/event.",
    ),
    (
        re.compile(
            r"\b(?:answer\s+immediately\s+with\s+high\s+urgency|right\s+now.*?\b(?:urgent|immediately|urgency)\b|\burgency\s+is\s+immediate\b)\b",
            re.IGNORECASE,
        ),
        "urgency",
        "immediate",
        "turn",
        "User indicated immediate urgency.",
    ),
    (
        re.compile(r"\b(?:urgency\s+is\s+low|no\s+rush\s+at\s+all)\b", re.IGNORECASE),
        "urgency",
        "low",
        "turn",
        "User indicated low urgency.",
    ),
]


def extract_deterministic_clauses(
    extraction_input: ExtractionInput,
    *,
    require_bound_task: bool = False,
) -> tuple[str, list[ValidatedExtractionProposal], str | None, str | None, list[str]]:
    """Conservatively scan non-quoted, non-third-person clauses for documented explicit rules."""
    msg_nfc = unicodedata.normalize("NFC", extraction_input.message_text)
    warnings: list[str] = []

    missing_ctx_q = check_missing_prior_context(msg_nfc, extraction_input.prior_context)
    if missing_ctx_q is not None:
        return (
            "clarification_needed",
            [],
            "Missing prior turn context for bare correction feedback.",
            missing_ctx_q,
            warnings,
        )

    contradiction_q = _has_unresolved_contradiction_text(msg_nfc)
    if contradiction_q is not None:
        return (
            "clarification_needed",
            [],
            "Conflicting instructions within the same message.",
            contradiction_q,
            warnings,
        )

    candidates: list[ValidatedExtractionProposal] = []
    has_prior = bool(
        extraction_input.prior_context and extraction_input.prior_context.has_prior_assistant_turn
    )

    if has_prior:
        m_long = re.search(r"\btoo\s+long\b", msg_nfc, re.IGNORECASE)
        if m_long and not is_quoted_or_hypothetical_span(msg_nfc, m_long.start(), m_long.end()):
            if (
                is_third_person_or_negated_span(
                    msg_nfc,
                    m_long.start(),
                    m_long.end(),
                    field_key="answer_length",
                    normalized_value="concise",
                )
                is None
            ):
                scope = "persistent" if _PERSISTENT_CUE_RE.search(msg_nfc) else "turn"
                candidates.append(
                    ValidatedExtractionProposal(
                        field_key="answer_length",
                        value="concise",
                        scope=scope,
                        classification="explicit",
                        source_span=m_long.group(0),
                        span_start=m_long.start(),
                        span_end=m_long.end(),
                        confidence=0.9,
                        reason="Correction feedback ('too long') mapped to concise answer length.",
                    )
                )

        m_tech = re.search(r"\btoo\s+technical\b", msg_nfc, re.IGNORECASE)
        if m_tech and not is_quoted_or_hypothetical_span(msg_nfc, m_tech.start(), m_tech.end()):
            if (
                is_third_person_or_negated_span(
                    msg_nfc,
                    m_tech.start(),
                    m_tech.end(),
                    field_key="knowledge_level",
                    normalized_value="beginner",
                )
                is None
            ):
                scope = "persistent" if _PERSISTENT_CUE_RE.search(msg_nfc) else "turn"
                candidates.append(
                    ValidatedExtractionProposal(
                        field_key="knowledge_level",
                        value="beginner",
                        scope=scope,
                        classification="explicit",
                        source_span=m_tech.group(0),
                        span_start=m_tech.start(),
                        span_end=m_tech.end(),
                        confidence=0.9,
                        reason="Correction feedback ('too technical') mapped to beginner knowledge level.",
                    )
                )

        if re.search(r"\bkeep\s+doing\s+that\b", msg_nfc, re.IGNORECASE) and _PERSISTENT_CUE_RE.search(
            msg_nfc
        ):
            prev_prefs = extraction_input.prior_context.previous_turn_applied_preferences  # type: ignore[union-attr]
            for pk, pv in prev_prefs.items():
                if pk in (
                    "answer_length",
                    "language",
                    "example_style",
                    "knowledge_level",
                    "current_goal",
                    "urgency",
                ):
                    m_span = re.search(r"keep\s+doing\s+that[^.!?;]*", msg_nfc, re.IGNORECASE)
                    if m_span:
                        candidates.append(
                            ValidatedExtractionProposal(
                                field_key=pk,  # type: ignore[arg-type]
                                value=normalize_extracted_value(pk, pv),  # type: ignore[arg-type]
                                scope="persistent",
                                classification="explicit",
                                source_span=m_span.group(0),
                                span_start=m_span.start(),
                                span_end=m_span.end(),
                                confidence=0.88,
                                reason=f"Promoted prior turn '{pk}={pv}' to persistent per user request.",
                            )
                        )

    clauses = split_clauses_with_spans(msg_nfc)
    for clause_text, c_start, c_end in clauses:
        sentence_text, _, _ = _extract_sentence_for_span(msg_nfc, c_start, c_end)
        # Turn/task scope applies across sentence clauses unless a specific sub-clause overrides
        has_turn = bool(_TURN_CUE_RE.search(clause_text) or _TURN_CUE_RE.search(sentence_text))
        has_task = bool(_TASK_CUE_RE.search(clause_text) or _TASK_CUE_RE.search(sentence_text))
        has_persist = bool(_PERSISTENT_CUE_RE.search(clause_text) or _PERSISTENT_CUE_RE.search(msg_nfc))

        for pat, field_key, raw_val_tpl, default_scope, reason in _EXPLICIT_PATTERNS:
            for match in pat.finditer(clause_text):
                abs_start = c_start + match.start()
                abs_end = c_start + match.end()

                if is_quoted_or_hypothetical_span(msg_nfc, abs_start, abs_end):
                    continue

                raw_val = raw_val_tpl
                if "$1" in raw_val_tpl:
                    raw_val = raw_val_tpl.replace("$1", match.group(1))
                try:
                    norm_val = normalize_extracted_value(field_key, raw_val)  # type: ignore[arg-type]
                except Exception:
                    continue

                if (
                    is_third_person_or_negated_span(
                        msg_nfc,
                        abs_start,
                        abs_end,
                        field_key=field_key,  # type: ignore[arg-type]
                        normalized_value=norm_val,
                    )
                    is not None
                ):
                    continue

                if has_turn:
                    scope = "turn"
                elif has_task:
                    scope = "task"
                elif has_persist and not (field_key == "current_goal" and extraction_input.task_id is not None):
                    scope = "persistent"
                else:
                    scope = default_scope

                if scope == "task" and extraction_input.task_id is None and require_bound_task:
                    scope = "turn"

                candidates.append(
                    ValidatedExtractionProposal(
                        field_key=field_key,  # type: ignore[arg-type]
                        value=norm_val,
                        scope=scope,  # type: ignore[arg-type]
                        classification="explicit",
                        source_span=match.group(0),
                        span_start=abs_start,
                        span_end=abs_end,
                        confidence=0.92,
                        reason=reason,
                    )
                )

    if not candidates:
        return "no_op", [], None, None, warnings

    ok, resolved, conflict_q = _resolve_self_corrections_and_conflicts(
        msg_nfc, candidates, warnings
    )
    if not ok:
        return (
            "clarification_needed",
            [],
            "Conflicting instructions within the same message.",
            conflict_q,
            warnings,
        )

    return "proposed", resolved, None, None, warnings


def deterministic_fallback_extract(
    extraction_input: ExtractionInput,
    *,
    validation_warnings: list[str] | None = None,
    require_bound_task: bool = False,
) -> ExtractionResult:
    """Wrap `extract_deterministic_clauses` as a typed fallback `ExtractionResult`."""
    outcome, resolved, clar_reason, clar_q, fb_warnings = extract_deterministic_clauses(
        extraction_input, require_bound_task=require_bound_task
    )
    warnings = list(validation_warnings or []) + fb_warnings
    method = "no_op" if outcome == "no_op" else "fallback"
    return ExtractionResult(
        outcome=outcome,  # type: ignore[arg-type]
        method=method,  # type: ignore[arg-type]
        proposals=resolved,
        clarification_reason=clar_reason,
        clarification_question=clar_q,
        validation_warnings=warnings,
        prompt_version=EXTRACTION_PROMPT_VERSION,
        schema_version=EXTRACTION_SCHEMA_VERSION,
    )
