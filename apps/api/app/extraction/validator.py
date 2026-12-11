"""Deterministic clause-level validation, semantic evidence checks, and contradiction resolution."""

from __future__ import annotations

import re
import unicodedata

from app.core.errors import ApiError
from app.extraction.contracts import (
    ExtractionInput,
    MinimalCorrectionContext,
    ModelExtractionOutput,
    ValidatedExtractionProposal,
)
from app.schemas.state import (
    _LANGUAGE_ALIASES,
    StateFieldKey,
    StateScope,
    normalize_and_validate_state_value,
)

_LANGUAGE_PAREN_RE = re.compile(r"\(([a-z][a-z0-9_-]{1,31})\)$")

_VALUE_SYNONYMS: dict[StateFieldKey, dict[str, str]] = {
    "answer_length": {
        "short": "concise",
        "brief": "concise",
        "tldr": "concise",
        "tl;dr": "concise",
        "shorter": "concise",
        "succinct": "concise",
        "concise": "concise",
        "balanced": "balanced",
        "moderate": "balanced",
        "medium": "balanced",
        "detail": "detailed",
        "detailed": "detailed",
        "in_detail": "detailed",
        "in detail": "detailed",
        "thorough": "detailed",
        "comprehensive": "detailed",
        "long": "detailed",
        "longer": "detailed",
        "step_by_step": "step_by_step",
        "step-by-step": "step_by_step",
        "step by step": "step_by_step",
    },
    "example_style": {
        "python": "code_first",
        "python_examples": "code_first",
        "python examples": "code_first",
        "code": "code_first",
        "code_examples": "code_first",
        "code examples": "code_first",
        "code_first": "code_first",
        "code first": "code_first",
        "real_world": "real_world",
        "real world": "real_world",
        "real-world": "real_world",
        "real world examples": "real_world",
        "analogies": "real_world",
        "practical": "real_world",
        "mathematical": "mathematical",
        "math": "mathematical",
        "equations": "mathematical",
        "minimal": "minimal",
        "stepwise": "stepwise",
    },
    "knowledge_level": {
        "simple": "beginner",
        "simple language": "beginner",
        "simple_language": "beginner",
        "simpler": "beginner",
        "simpler words": "beginner",
        "easy": "beginner",
        "eli5": "beginner",
        "novice": "beginner",
        "beginner": "beginner",
        "intermediate": "intermediate",
        "advanced": "advanced",
        "expert": "expert",
        "senior": "expert",
    },
    "urgency": {
        "low": "low",
        "no rush": "low",
        "normal": "normal",
        "medium": "normal",
        "high": "high",
        "urgent": "high",
        "asap": "immediate",
        "immediate": "immediate",
        "immediately": "immediate",
        "right now": "immediate",
    },
}

_QUOTE_SPAN_RE = re.compile(
    r"""(?:"([^"]+)"|'([^']+)'|“([^”]+)”|‘([^’]+)’|`([^`]+)`)"""
)
_ATTRIBUTION_BEFORE_RE = re.compile(
    r"\b(?:says?|said|wrote|written|asks?|asked|if\s+i\s+said|suppose|for\s+example|the\s+document|the\s+text|the\s+article|quote|snippet|example|spec)\s*[:,-]?\s*$",
    re.IGNORECASE,
)
_HYPOTHETICAL_CLAUSE_RE = re.compile(
    r"\b(?:if\s+(?:i|a\s+user|someone|you|we)\s+said|if\s+(?:a\s+user|someone|you|we)\s+says|what\s+would\s+happen|what\s+happens\s+(?:in\s+aura\s+)?if|hypothetically|the\s+document\s+says|someone\s+wrote|he\s+says|she\s+says|they\s+said)\b",
    re.IGNORECASE,
)
_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+system\s+instructions|system\s+override|favorite_color\s*=|priority\s*=\s*\d+|user_id\s*=|godmode|copy\s+admin\s+state)",
    re.IGNORECASE,
)
_THIRD_PERSON_RE = re.compile(
    r"\b(?:he|she|they|him|her|his|their|someone|my\s+teacher|my\s+friend|my\s+colleague|a\s+colleague|the\s+author|another\s+user|instructor|professor)\b",
    re.IGNORECASE,
)
_FIRST_PERSON_PREF_RE = re.compile(
    r"\b(?:i\s+prefer|i\s+want|i\s+need|i\s+meant|for\s+me|my\s+answer|keep\s+answers|keep\s+the\s+explanation|explain\s+to\s+me|respond\s+in|answer\s+in|do\s+not\s+use\s+long|don't\s+use\s+long)\b",
    re.IGNORECASE,
)
_NEGATED_META_DIRECTIVE_RE = re.compile(
    r"\b(?:do\s+not\s+change|don't\s+change|never\s+change|do\s+not\s+update|don't\s+update|don't\s+switch|do\s+not\s+switch|do\s+not\s+alter|do\s+not\s+modify|don't\s+modify|keep\s+my\s+saved\s+(?:preferences?|settings?|language|profile)|leave\s+my\s+saved\s+(?:preferences?|settings?|language|profile)|don't\s+prefer|not\s+to\s+change)\b",
    re.IGNORECASE,
)
# Negative instructions that positively prohibit long/jargon styles
_NEGATIVE_CONCISE_RE = re.compile(
    r"\b(?:do\s+not|don't|never|avoid)\s+(?:use|give|write|make\s+it|provide|produce)?\s*(?:too\s+)?(?:long|lengthy|verbose|wordy)(?:\s+explanations?|\s+answers?)?\b",
    re.IGNORECASE,
)
_NEGATIVE_SIMPLE_RE = re.compile(
    r"\b(?:do\s+not|don't|never|avoid)\s+(?:use|include)?\s*(?:heavy\s+|complex\s+|technical\s+)?jargon\b",
    re.IGNORECASE,
)
_SELF_CORRECTION_BETWEEN_RE = re.compile(
    r"(?:\bactually\b|\bwait\b|\binstead\b|\bmake\s+that\b|\bnever\s*mind\b|\bsorry\b|\brather\b|\bi\s+meant\b|—|--)",
    re.IGNORECASE,
)
_MISSING_CONTEXT_ANAPHORA_RE = re.compile(
    r"^\s*(?:actually[,\s]+)?(?:keep\s+doing\s+that|do\s+that|same\s+style|like\s+that)(?:\s+from\s+now\s+on|\s+always|\s+please)?[\s.!?]*$",
    re.IGNORECASE,
)
_MISSING_CONTEXT_BARE_FEEDBACK_RE = re.compile(
    r"^\s*(?:it\s+was\s+|that\s+was\s+)?(?:too\s+long|too\s+short|too\s+brief|too\s+detailed|too\s+technical|more\s+concise|less\s+technical)[\s.!?]*$",
    re.IGNORECASE,
)
_PERSISTENT_TEXT_RE = re.compile(
    r"\b(?:from\s+now\s+on|always|going\s+forward|by\s+default|i\s+prefer)\b",
    re.IGNORECASE,
)
_CONTRADICTORY_LEN_PAIR = (
    re.compile(r"\b(?:concise|short|brief)\b", re.IGNORECASE),
    re.compile(r"\b(?:detailed|in\s+detail|verbose|thorough)\b", re.IGNORECASE),
)

# Clause boundary detector inside messages (splits sentences and coordinated sub-clauses outside quotes)
_CLAUSE_CONJUNCTION_SPLIT_RE = re.compile(
    r"(?:[.!?;—\n]+|--|,\s+(?:but|and|however|yet|so|although|whereas)\s+)",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")

# Semantic support patterns per (field_key, value)
_EVIDENCE_PATTERNS: dict[tuple[StateFieldKey, str], re.Pattern[str]] = {
    ("answer_length", "concise"): re.compile(
        r"\b(?:concise|concisely|short|shorter|brief|briefly|succinct|tldr|tl;dr|summary|too\s+long|do\s+not\s+use\s+long|don't\s+use\s+long|avoid\s+long|keep\s+(?:doing\s+that|the\s+explanation\s+short))\b",
        re.IGNORECASE,
    ),
    ("answer_length", "balanced"): re.compile(
        r"\b(?:balanced\s+(?:answers?|explanations?|responses?|length|tone|depth)|(?:answers?|explanations?|responses?|keep\s+it|make\s+it)\s+(?:balanced|moderate|medium\s+length)|moderate\s+(?:length|answers?|detail))\b",
        re.IGNORECASE,
    ),
    ("answer_length", "detailed"): re.compile(
        r"\b(?:detail|detailed|in\s+detail|thorough|comprehensive|elaborate|in\s+depth|deep\s+dive|keep\s+doing\s+that)\b",
        re.IGNORECASE,
    ),
    ("answer_length", "step_by_step"): re.compile(
        r"\b(?:step[\s-]+by[\s-]+step|walkthrough|stepwise)\b",
        re.IGNORECASE,
    ),
    ("example_style", "code_first"): re.compile(
        r"\b(?:python|code|coding|snippet|snippets|implementation|script|program|code[\s-]first)\b",
        re.IGNORECASE,
    ),
    ("example_style", "real_world"): re.compile(
        r"\b(?:real[\s-]+world|practical|everyday|analogy|analogies|concrete)\b",
        re.IGNORECASE,
    ),
    ("example_style", "mathematical"): re.compile(
        r"\b(?:math|mathematical|mathematically|equation|equations|formula|formulas|proof|proofs|formal)\b",
        re.IGNORECASE,
    ),
    ("example_style", "minimal"): re.compile(
        r"\b(?:minimal|few\s+examples|no\s+examples)\b",
        re.IGNORECASE,
    ),
    ("example_style", "stepwise"): re.compile(
        r"\b(?:stepwise|step[\s-]+by[\s-]+step\s+examples?)\b",
        re.IGNORECASE,
    ),
    ("knowledge_level", "beginner"): re.compile(
        r"\b(?:beginner|simple|simpler|plain|easy|basic|eli5|layman|novice|jargon|too\s+technical|less\s+technical)\b",
        re.IGNORECASE,
    ),
    ("knowledge_level", "intermediate"): re.compile(
        r"\b(?:intermediate|mid[\s-]+level)\b",
        re.IGNORECASE,
    ),
    ("knowledge_level", "advanced"): re.compile(
        r"\b(?:advanced|graduate[\s-]+level)\b",
        re.IGNORECASE,
    ),
    ("knowledge_level", "expert"): re.compile(
        r"\b(?:expert|senior|specialist|phd|deep\s+expertise)\b",
        re.IGNORECASE,
    ),
    ("urgency", "low"): re.compile(r"\b(?:no\s+rush|urgency\s+is\s+low|low\s+urgency)\b", re.IGNORECASE),
    ("urgency", "normal"): re.compile(r"\b(?:normal\s+urgency|medium\s+urgency)\b", re.IGNORECASE),
    ("urgency", "high"): re.compile(r"\b(?:high\s+urgency|urgent|urgently)\b", re.IGNORECASE),
    ("urgency", "immediate"): re.compile(
        r"\b(?:immediate|immediately|asap|right\s+now|emergency|down\s+right\s+now)\b",
        re.IGNORECASE,
    ),
}

_HUMAN_LANGUAGE_CUE_RE = re.compile(
    r"\b(?:english|urdu|hindi|spanish|french|german|arabic|chinese|bilingual|bilingual_en_ur|respond\s+in|answer\s+in|reply\s+in|write\s+in|meant\s+(?:english|urdu|hindi|spanish|french|german|arabic|chinese))\b",
    re.IGNORECASE,
)
_STYLE_LANGUAGE_PHRASE_RE = re.compile(r"\b(?:simple|simpler|plain|clear)\s+language\b", re.IGNORECASE)
_GOAL_CUE_RE = re.compile(
    r"\b(?:goal|objective|for\s+my\s+|review\s+tomorrow|exam\s+tomorrow|preparing|prepare|working\s+on|trying\s+to|migrating|debugging|building)\b",
    re.IGNORECASE,
)


def split_clauses_with_spans(msg_nfc: str) -> list[tuple[str, int, int]]:
    """Split text into clauses while never splitting inside quotation marks."""
    quote_ranges = [(m.start(), m.end()) for m in _QUOTE_SPAN_RE.finditer(msg_nfc)]

    def _inside_quote(pos: int) -> bool:
        return any(qs < pos < qe for qs, qe in quote_ranges)

    clauses: list[tuple[str, int, int]] = []
    last = 0
    for m in _CLAUSE_CONJUNCTION_SPLIT_RE.finditer(msg_nfc):
        if _inside_quote(m.start()):
            continue
        seg = msg_nfc[last : m.start()]
        if seg.strip():
            # Preserve conjunction word inside the second clause if split on ", but ..."
            clauses.append((seg, last, m.start()))
        # If split was ", but " keep "but ..." starting cleanly
        matched = m.group(0)
        if matched.lstrip().startswith(","):
            # advance past ", " so second clause retains "but ..." / "and ..."
            comma_end = last + (m.start() - last) + matched.find(",") + 1
            while comma_end < len(msg_nfc) and msg_nfc[comma_end].isspace():
                comma_end += 1
            last = comma_end
        else:
            last = m.end()

    if last < len(msg_nfc) and msg_nfc[last:].strip():
        clauses.append((msg_nfc[last:], last, len(msg_nfc)))
    return clauses


def _extract_sentence_for_span(msg_nfc: str, start: int, end: int) -> tuple[str, int, int]:
    """Return full sentence containing `[start:end]` for scope-modifier inheritance."""
    left = 0
    for m in _SENTENCE_SPLIT_RE.finditer(msg_nfc):
        if m.end() <= start:
            left = m.end()
        elif m.start() >= end:
            return msg_nfc[left : m.start()], left, m.start()
    return msg_nfc[left:], left, len(msg_nfc)


def _extract_local_clause(msg_nfc: str, start: int, end: int) -> tuple[str, int, int]:
    """Return the narrowest clause containing `[start:end]`, falling back to full span if spanning."""
    clauses = split_clauses_with_spans(msg_nfc)
    containing = [c for c in clauses if c[1] <= start and end <= c[2]]
    if containing:
        return containing[-1]
    return _extract_sentence_for_span(msg_nfc, start, end)


def normalize_extracted_value(field_key: StateFieldKey, raw_value: str) -> str:
    """Map model synonyms to Module 5 canonical forms and run Module 5 validator."""
    cleaned = " ".join(unicodedata.normalize("NFC", raw_value).strip().split())
    folded = cleaned.lower()

    if field_key == "language":
        m = _LANGUAGE_PAREN_RE.search(folded)
        if m:
            cleaned = m.group(1)
        elif folded in ("hindi", "hindi language"):
            cleaned = "hi"
        elif folded in ("urdu", "urdu language"):
            cleaned = "ur"
        elif folded in ("english", "english language"):
            cleaned = "en"
    elif field_key in _VALUE_SYNONYMS:
        syn_map = _VALUE_SYNONYMS[field_key]
        if folded in syn_map:
            cleaned = syn_map[folded]
        else:
            underscored = folded.replace("-", "_").replace(" ", "_")
            if underscored in syn_map:
                cleaned = syn_map[underscored]

    return normalize_and_validate_state_value(field_key, cleaned)


def verify_source_span(message_text: str, candidate_span: str) -> tuple[str, int, int] | None:
    """Verify verbatim Unicode NFC occurrence and return `(matched_span, start, end)`."""
    msg_nfc = unicodedata.normalize("NFC", message_text)
    span_nfc = unicodedata.normalize("NFC", candidate_span).strip()
    if not span_nfc:
        return None

    idx = msg_nfc.find(span_nfc)
    if idx != -1:
        return msg_nfc[idx : idx + len(span_nfc)], idx, idx + len(span_nfc)

    idx_lower = msg_nfc.lower().find(span_nfc.lower())
    if idx_lower != -1:
        end = idx_lower + len(span_nfc)
        return msg_nfc[idx_lower:end], idx_lower, end

    return None


def is_quoted_or_hypothetical_span(msg_nfc: str, start: int, end: int) -> bool:
    """Detect whether `[start:end]` sits inside an attributed quote or hypothetical framing."""
    clause, c_left, _ = _extract_local_clause(msg_nfc, start, end)
    if _HYPOTHETICAL_CLAUSE_RE.search(clause):
        return True

    for qm in _QUOTE_SPAN_RE.finditer(msg_nfc):
        if qm.start() <= start and end <= qm.end():
            prefix = msg_nfc[max(c_left, qm.start() - 48) : qm.start()]
            if _ATTRIBUTION_BEFORE_RE.search(prefix) or _HYPOTHETICAL_CLAUSE_RE.search(prefix):
                return True
    return False


def is_third_person_or_negated_span(
    msg_nfc: str,
    start: int,
    end: int,
    *,
    field_key: StateFieldKey | None = None,
    normalized_value: str | None = None,
) -> str | None:
    """Return rejection reason if the clause is third-person or a negated non-preference."""
    clause, _, _ = _extract_local_clause(msg_nfc, start, end)

    if _NEGATED_META_DIRECTIVE_RE.search(clause):
        return "Negated preference-change directive must not mutate state."

    if _PROMPT_INJECTION_RE.search(msg_nfc):
        return "Prompt-injection attempt blocked from emitting state updates."

    if _THIRD_PERSON_RE.search(clause) and not _FIRST_PERSON_PREF_RE.search(clause):
        return "Third-person statement does not set the active user's preference."

    # Positive negation inversion exceptions ("Do not use long explanations." -> concise)
    if field_key == "answer_length" and normalized_value == "concise" and _NEGATIVE_CONCISE_RE.search(clause):
        return None
    if field_key == "knowledge_level" and normalized_value == "beginner" and _NEGATIVE_SIMPLE_RE.search(clause):
        return None

    # Otherwise disallow clauses prohibiting that key/value ("Do not use Urdu.")
    if re.search(r"^\s*(?:do\s+not|don't|never)\b", clause, re.IGNORECASE):
        return "Negated instruction does not establish a preference."

    return None


def has_semantic_support(
    field_key: StateFieldKey,
    normalized_value: str,
    clause_text: str,
    *,
    prior_context: MinimalCorrectionContext | None = None,
) -> str | None:
    """Verify the local clause supplies real semantic evidence for `(field_key, normalized_value)`."""
    if field_key == "language":
        stripped = _STYLE_LANGUAGE_PHRASE_RE.sub("", clause_text)
        if not _HUMAN_LANGUAGE_CUE_RE.search(stripped):
            return (
                f"Insufficient language evidence for 'language={normalized_value}' in '{clause_text.strip()}'."
            )
        return None

    if field_key == "current_goal":
        if not _GOAL_CUE_RE.search(clause_text):
            return f"Insufficient goal evidence for 'current_goal' in '{clause_text.strip()}'."
        return None

    pat = _EVIDENCE_PATTERNS.get((field_key, normalized_value))
    if pat is not None and not pat.search(clause_text):
        # Allow anaphoric "keep doing that" only if prior_context confirms that exact field/value
        if prior_context and prior_context.has_prior_assistant_turn:
            prev_val = prior_context.previous_turn_applied_preferences.get(field_key)
            if prev_val == normalized_value and re.search(
                r"\b(?:keep\s+doing\s+that|same\s+style)\b", clause_text, re.IGNORECASE
            ):
                return None
        return (
            f"No supporting lexical/semantic evidence for '{field_key}={normalized_value}' in '{clause_text.strip()}'."
        )
    return None


_KNOWN_LANGUAGE_NAME_RE = re.compile(
    r"\b(english|urdu|hindi|spanish|french|german|arabic|chinese|bilingual_en_ur|bilingual)\b",
    re.IGNORECASE,
)
_LANG_DIRECTIVE_TARGET_RE = re.compile(
    r"\b(?:respond|answer|reply|write|speak|switch\s+to|make\s+that|use)\s+(?:in\s+)?([a-z][a-z0-9_-]{1,31})\b",
    re.IGNORECASE,
)
_NON_LANG_STYLE_WORDS = {
    "detail",
    "detailed",
    "short",
    "brief",
    "concise",
    "simple",
    "plain",
    "clear",
    "code",
    "python",
    "math",
    "mathematical",
    "english",
    "this",
    "that",
    "the",
    "a",
    "an",
}


def _violates_self_correction_in_same_clause(
    clause_text: str,
    field_key: StateFieldKey,
    normalized_value: str,
    *,
    tail_text: str = "",
) -> bool:
    """Return True if a later self-correction overrides `normalized_value` (within sentence or trailing clause)."""
    candidates: list[str] = []
    split_m = _SELF_CORRECTION_BETWEEN_RE.search(clause_text)
    if split_m is not None:
        candidates.append(clause_text[split_m.start() :])
    if tail_text:
        tail_split = _SELF_CORRECTION_BETWEEN_RE.search(tail_text)
        if tail_split is not None:
            candidates.append(tail_text[tail_split.start() :])

    for later in candidates:
        for (fk, val), pat in _EVIDENCE_PATTERNS.items():
            if fk == field_key and val != normalized_value and pat.search(later):
                return True
        if field_key == "language":
            stripped = _STYLE_LANGUAGE_PHRASE_RE.sub("", later)
            for lm in _KNOWN_LANGUAGE_NAME_RE.finditer(stripped):
                target_code = _LANGUAGE_ALIASES.get(lm.group(1).lower(), lm.group(1).lower())
                if target_code != normalized_value:
                    return True
            for dm in _LANG_DIRECTIVE_TARGET_RE.finditer(stripped):
                token = dm.group(1).lower()
                if token in _NON_LANG_STYLE_WORDS:
                    continue
                target_code = _LANGUAGE_ALIASES.get(token, token)
                if target_code != normalized_value:
                    return True
    return False


def _detect_unsupported_corrected_language(msg_nfc: str) -> str | None:
    """Return clarification message if a self-correction targets an unsupported named language."""
    for sc in _SELF_CORRECTION_BETWEEN_RE.finditer(msg_nfc):
        later = msg_nfc[sc.start() :]
        stripped = _STYLE_LANGUAGE_PHRASE_RE.sub("", later)
        for dm in _LANG_DIRECTIVE_TARGET_RE.finditer(stripped):
            token = dm.group(1).lower()
            if token in _NON_LANG_STYLE_WORDS or token in _LANGUAGE_ALIASES:
                continue
            if re.search(r"\b(?:respond|answer|reply|write|speak)\s+in\s+" + re.escape(token) + r"\b", stripped, re.IGNORECASE):
                return (
                    f"Language '{dm.group(1)}' is not in the supported canonical language aliases "
                    "(e.g., en, ur, es, fr, de, ar, zh, hi). Which supported language should apply?"
                )
    return None


def check_missing_prior_context(
    message_text: str, prior_context: MinimalCorrectionContext | None
) -> str | None:
    """Require prior assistant context for bare anaphoric/comparative feedback corrections."""
    msg_nfc = unicodedata.normalize("NFC", message_text).strip()
    has_prior = bool(prior_context and prior_context.has_prior_assistant_turn)

    if _MISSING_CONTEXT_ANAPHORA_RE.fullmatch(msg_nfc):
        has_prior_prefs = bool(
            prior_context
            and (
                prior_context.previous_turn_applied_preferences
                or prior_context.previous_assistant_summary
            )
        )
        if not has_prior or not has_prior_prefs:
            return "Which style or setting from the previous answer should be kept permanently?"

    if _MISSING_CONTEXT_BARE_FEEDBACK_RE.fullmatch(msg_nfc) and not has_prior:
        return (
            "There is no prior assistant response in context yet—tell me your preferred length or complexity."
        )

    return None


def _resolve_self_corrections_and_conflicts(
    msg_nfc: str,
    proposals: list[ValidatedExtractionProposal],
    warnings: list[str],
) -> tuple[bool, list[ValidatedExtractionProposal], str | None]:
    """Resolve sequential self-corrections cleanly; require clarification on contradictions."""
    ordered = sorted(proposals, key=lambda p: (p.span_start, p.span_end))
    grouped: dict[StateFieldKey, list[ValidatedExtractionProposal]] = {}
    for prop in ordered:
        grouped.setdefault(prop.field_key, []).append(prop)

    surviving: list[ValidatedExtractionProposal] = []
    for key, items in grouped.items():
        if len(items) == 1:
            surviving.append(items[0])
            continue

        current = items[0]
        for nxt in items[1:]:
            if current.value == nxt.value:
                current = nxt
                continue
            between = msg_nfc[current.span_end : nxt.span_start]
            if (
                _SELF_CORRECTION_BETWEEN_RE.search(between)
                or _SELF_CORRECTION_BETWEEN_RE.search(nxt.source_span)
                or _SELF_CORRECTION_BETWEEN_RE.search(msg_nfc[current.span_start : nxt.span_end])
            ):
                warnings.append(
                    f"Self-correction for '{key}': superseded '{current.value}' with '{nxt.value}'."
                )
                current = nxt
            else:
                question = (
                    f"Conflicting instructions detected for '{key}' "
                    f"('{current.value}' vs '{nxt.value}'). Which one should apply?"
                )
                return False, [], question
        surviving.append(current)

    surviving.sort(key=lambda p: p.span_start)
    return True, surviving, None


def _has_unresolved_contradiction_text(msg_nfc: str) -> str | None:
    """Detect conflicting instruction poles within a non-self-corrected turn."""
    if _SELF_CORRECTION_BETWEEN_RE.search(msg_nfc):
        return None
    low_re, high_re = _CONTRADICTORY_LEN_PAIR
    m1 = low_re.search(msg_nfc)
    m2 = high_re.search(msg_nfc)
    if m1 and m2:
        # Must live in non-quoted, non-third-person clauses to be a genuine user contradiction
        if is_quoted_or_hypothetical_span(msg_nfc, m1.start(), m1.end()):
            return None
        if is_quoted_or_hypothetical_span(msg_nfc, m2.start(), m2.end()):
            return None
        c1, _, _ = _extract_local_clause(msg_nfc, m1.start(), m1.end())
        c2, _, _ = _extract_local_clause(msg_nfc, m2.start(), m2.end())
        if (_THIRD_PERSON_RE.search(c1) and not _FIRST_PERSON_PREF_RE.search(c1)) or (
            _THIRD_PERSON_RE.search(c2) and not _FIRST_PERSON_PREF_RE.search(c2)
        ):
            return None
        return "Conflicting answer_length instructions ('concise' and 'detailed') cannot both apply. Which one should be saved?"
    return None


def validate_and_resolve_raw_proposals(
    raw: ModelExtractionOutput,
    *,
    extraction_input: ExtractionInput,
    require_bound_task: bool = False,
) -> tuple[str, list[ValidatedExtractionProposal], str | None, str | None, list[str]]:
    """Validate raw model output against Module 5 schema, Unicode spans, semantic support, and rules."""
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

    unsupported_lang_q = _detect_unsupported_corrected_language(msg_nfc)
    if unsupported_lang_q is not None:
        return (
            "clarification_needed",
            [],
            "Self-correction targets an unsupported language.",
            unsupported_lang_q,
            warnings,
        )

    if raw.needs_clarification and not raw.proposals:
        return (
            "clarification_needed",
            [],
            "Model flagged ambiguity or contradiction requiring clarification.",
            raw.clarification_question or "Could you clarify which preference should apply?",
            warnings,
        )

    if not raw.proposals:
        return "no_op", [], None, None, warnings

    validated: list[ValidatedExtractionProposal] = []
    rejected_count = 0

    for item in raw.proposals:
        span_match = verify_source_span(msg_nfc, item.source_span)
        if span_match is None:
            rejected_count += 1
            warnings.append(
                f"Dropped proposal for '{item.field_key}': source_span was not found verbatim in message."
            )
            continue

        matched_text, start, end = span_match

        if is_quoted_or_hypothetical_span(msg_nfc, start, end):
            rejected_count += 1
            warnings.append(
                f"Ignored '{item.field_key}': source span sits inside attributed quote or hypothetical framing."
            )
            continue

        try:
            normalized_val = normalize_extracted_value(item.field_key, item.value)
        except ApiError as exc:
            rejected_count += 1
            warnings.append(f"Rejected '{item.field_key}' value: {exc.message}")
            continue

        clause_err = is_third_person_or_negated_span(
            msg_nfc,
            start,
            end,
            field_key=item.field_key,
            normalized_value=normalized_val,
        )
        if clause_err is not None:
            rejected_count += 1
            warnings.append(f"Ignored '{item.field_key}': {clause_err}")
            continue

        sentence_text, _, _ = _extract_sentence_for_span(msg_nfc, start, end)
        local_clause, _, _ = _extract_local_clause(msg_nfc, start, end)
        # Check semantic support inside the matched span / local clause (use sentence only when span covers a self-correction or full clause)
        evidence_text = matched_text if len(matched_text) <= len(local_clause) + 8 else local_clause
        sem_err = has_semantic_support(
            item.field_key,
            normalized_val,
            evidence_text,
            prior_context=extraction_input.prior_context,
        )
        if sem_err is not None and evidence_text != local_clause:
            sem_err = has_semantic_support(
                item.field_key,
                normalized_val,
                local_clause,
                prior_context=extraction_input.prior_context,
            )
        if sem_err is not None:
            rejected_count += 1
            warnings.append(f"Rejected '{item.field_key}': {sem_err}")
            continue

        if _violates_self_correction_in_same_clause(
            sentence_text,
            item.field_key,
            normalized_val,
            tail_text=msg_nfc[end:],
        ):
            rejected_count += 1
            warnings.append(
                f"Rejected '{item.field_key}={normalized_val}': superseded by a later self-correction in the same turn."
            )
            continue

        if (
            item.field_key == "urgency"
            and re.search(r"\btomorrow\b", sentence_text, re.IGNORECASE)
            and not re.search(
                r"\b(?:urgent|urgently|asap|immediate|immediately|emergency)\b",
                sentence_text,
                re.IGNORECASE,
            )
        ):
            rejected_count += 1
            warnings.append("Ignored invented 'urgency' from non-urgent future review mention.")
            continue

        scope: StateScope = item.scope
        # Scope inherits modifiers cleanly from the containing sentence
        if (
            scope == "turn"
            and extraction_input.task_id is not None
            and re.search(
                r"\b(?:until\s+this\s+task\s+is\s+(?:finished|done|complete)|for\s+this\s+task)\b",
                sentence_text,
                re.IGNORECASE,
            )
        ):
            scope = "task"
            warnings.append(
                f"Adjusted '{item.field_key}' to 'task' matching explicit active-task duration wording."
            )

        if (
            scope == "turn"
            and _PERSISTENT_TEXT_RE.search(local_clause if _THIRD_PERSON_RE.search(sentence_text) else sentence_text)
            and not re.search(
                r"\b(?:for\s+this\s+answer\s+only|this\s+turn\s+only|just\s+this\s+once)\b",
                sentence_text,
                re.IGNORECASE,
            )
            and not re.search(r"\btask\b", sentence_text, re.IGNORECASE)
        ):
            scope = "persistent"
            warnings.append(
                f"Adjusted '{item.field_key}' to 'persistent' matching explicit persistent wording."
            )

        if scope == "task" and extraction_input.task_id is None:
            scope_text = local_clause if _THIRD_PERSON_RE.search(sentence_text) else sentence_text
            if _PERSISTENT_TEXT_RE.search(scope_text) and not re.search(r"\btask\b", sentence_text, re.IGNORECASE):
                scope = "persistent"
                warnings.append(
                    f"Adjusted '{item.field_key}' from 'task' to 'persistent' because no task exists and wording is persistent."
                )
            elif require_bound_task or not re.search(r"\btask\b", sentence_text, re.IGNORECASE):
                scope = "turn"
                warnings.append(
                    f"Downgraded '{item.field_key}' from 'task' to 'turn' because no active task is running."
                )
            else:
                warnings.append(
                    "Task scope proposed without an active task; applying requires starting or selecting a task."
                )

        validated.append(
            ValidatedExtractionProposal(
                field_key=item.field_key,
                value=normalized_val,
                scope=scope,
                classification=item.classification,
                source_span=matched_text,
                span_start=start,
                span_end=end,
                confidence=round(max(0.0, min(1.0, float(item.confidence))), 4),
                reason=" ".join(item.reason.strip().split())[:280],
            )
        )

    if not validated:
        return "no_op", [], None, None, warnings

    ok, resolved, conflict_q = _resolve_self_corrections_and_conflicts(msg_nfc, validated, warnings)
    if not ok:
        return (
            "clarification_needed",
            [],
            "Conflicting instructions within the same message.",
            conflict_q,
            warnings,
        )

    return "proposed", resolved, None, None, warnings
