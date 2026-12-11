"""Async extraction service coordinating Ollama structured output, single repair, and traceable stage accounting."""

from __future__ import annotations

import asyncio
import json

from app.core.config import Settings
from app.extraction.contracts import (
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractionInput,
    ExtractionMethod,
    ExtractionOutcome,
    ExtractionResult,
    ExtractionStageTrace,
    ModelExtractionOutput,
    ValidatedExtractionProposal,
)
from app.extraction.fallback import extract_deterministic_clauses
from app.extraction.prompts import build_extraction_messages
from app.extraction.validator import (
    _resolve_self_corrections_and_conflicts,
    validate_and_resolve_raw_proposals,
)
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaCallTelemetry,
)
import unicodedata


def _apply_deterministic_rescue(
    *,
    extraction_input: ExtractionInput,
    base_outcome: ExtractionOutcome,
    base_proposals: list[ValidatedExtractionProposal],
    base_clar_reason: str | None,
    base_clar_q: str | None,
    require_bound_task: bool,
    model_failed: bool,
) -> tuple[
    ExtractionOutcome,
    list[ValidatedExtractionProposal],
    str | None,
    str | None,
    list[str],
    list[str],
]:
    """Merge missing deterministic clauses or full fallback cleanly while tracking every change."""
    det_out, det_props, det_clar_r, det_clar_q, det_warn = extract_deterministic_clauses(
        extraction_input, require_bound_task=require_bound_task
    )
    applied_notes: list[str] = []

    if model_failed:
        if det_out == "proposed":
            applied_notes.extend([f"fallback:{p.field_key}={p.value}({p.scope})" for p in det_props])
        elif det_out == "clarification_needed":
            applied_notes.append("fallback:clarification_needed")
        return (
            det_out,  # type: ignore[return-value]
            det_props,
            det_clar_r,
            det_clar_q,
            det_warn,
            applied_notes,
        )

    # Model succeeded or parsed cleanly, check if deterministic stage adds/clarifies missing rules
    if base_outcome == "clarification_needed":
        return base_outcome, [], base_clar_reason, base_clar_q, det_warn, applied_notes

    if det_out == "clarification_needed":
        applied_notes.append("deterministic_clarification_override")
        return "clarification_needed", [], det_clar_r, det_clar_q, det_warn, applied_notes

    merged: list[ValidatedExtractionProposal] = list(base_proposals)
    existing_keys = {p.field_key for p in merged}

    for dp in det_props:
        if dp.field_key not in existing_keys:
            merged.append(dp)
            existing_keys.add(dp.field_key)
            applied_notes.append(f"recovered_clause:{dp.field_key}={dp.value}({dp.scope})")
        else:
            same_key_existing = [p for p in merged if p.field_key == dp.field_key]
            latest_end = max(p.span_end for p in same_key_existing)
            if dp.span_start >= latest_end and all(p.value != dp.value for p in same_key_existing):
                merged.append(dp)
                applied_notes.append(f"recovered_correction:{dp.field_key}={dp.value}({dp.scope})")

    if not applied_notes:
        return base_outcome, base_proposals, base_clar_reason, base_clar_q, det_warn, applied_notes

    msg_nfc = unicodedata.normalize("NFC", extraction_input.message_text)
    ok, resolved, conflict_q = _resolve_self_corrections_and_conflicts(msg_nfc, merged, det_warn)
    if not ok:
        applied_notes.append("deterministic_conflict_clarification")
        return (
            "clarification_needed",
            [],
            "Conflicting instructions within the same message.",
            conflict_q,
            det_warn,
            applied_notes,
        )

    final_outcome: ExtractionOutcome = "proposed" if resolved else "no_op"
    return final_outcome, resolved, None, None, det_warn, applied_notes


async def extract_preferences(
    *,
    extraction_input: ExtractionInput,
    adapter: OllamaAdapter,
    settings: Settings,
    config_override: FrozenGenerationConfig | None = None,
    require_bound_task: bool = False,
    cancel_event: asyncio.Event | None = None,
) -> ExtractionResult:
    """Run structured extraction via OllamaAdapter, bounded single repair, and traceable deterministic checks."""
    base_cfg = config_override or FrozenGenerationConfig.from_settings(
        settings,
        model_override=settings.ollama_dev_model,
        max_tokens_override=min(settings.ollama_max_tokens, 512),
        temperature_override=0.0,
    )
    bounded_repair = min(1, max(0, base_cfg.structured_repair_attempts))
    frozen = FrozenGenerationConfig(
        model=base_cfg.model,
        temperature=base_cfg.temperature,
        num_ctx=base_cfg.num_ctx,
        num_predict=base_cfg.num_predict,
        seed=base_cfg.seed,
        keep_alive=base_cfg.keep_alive,
        connect_timeout_seconds=base_cfg.connect_timeout_seconds,
        read_timeout_seconds=base_cfg.read_timeout_seconds,
        total_timeout_seconds=base_cfg.total_timeout_seconds,
        max_retries=base_cfg.max_retries,
        structured_repair_attempts=bounded_repair,
    )

    messages = build_extraction_messages(extraction_input)
    structured_res = await adapter.generate_structured(
        user_id=extraction_input.user_id,
        messages=messages,
        output_schema=ModelExtractionOutput,
        purpose="extraction",
        schema_version=f"{EXTRACTION_PROMPT_VERSION}/{EXTRACTION_SCHEMA_VERSION}",
        config=frozen,
        settings=settings,
        cancel_event=cancel_event,
    )

    attempts: list[OllamaCallTelemetry] = list(structured_res.attempts)
    repair_used = sum(1 for item in attempts if item.purpose == "repair")

    initial_raw = structured_res.raw_text if not structured_res.repaired else None
    initial_props_count = 0
    initial_val_outcome: ExtractionOutcome | None = None
    initial_val_warnings: list[str] = []

    repair_attempted = bool(structured_res.repaired)
    repair_succeeded = bool(structured_res.repaired and structured_res.succeeded)
    repaired_raw = structured_res.raw_text if structured_res.repaired else None

    val_outcome: ExtractionOutcome = "no_op"
    val_proposals: list[ValidatedExtractionProposal] = []
    val_clar_reason: str | None = None
    val_clar_q: str | None = None
    all_warnings: list[str] = []
    model_failed = False

    if structured_res.succeeded and structured_res.parsed is not None:
        if not structured_res.repaired:
            initial_props_count = len(structured_res.parsed.proposals)
        val_outcome, val_proposals, val_clar_reason, val_clar_q, val_warnings = (
            validate_and_resolve_raw_proposals(
                structured_res.parsed,
                extraction_input=extraction_input,
                require_bound_task=require_bound_task,
            )
        )
        initial_val_outcome = val_outcome  # type: ignore[assignment]
        initial_val_warnings = list(val_warnings)
        all_warnings.extend(val_warnings)

        # Trigger at most ONE bounded semantic repair when model emitted invalid/rejected proposals
        had_invalid_proposals = (
            bool(structured_res.parsed.proposals)
            and val_outcome == "no_op"
            and any(
                w.startswith("Dropped proposal") or w.startswith("Rejected '")
                for w in val_warnings
            )
        )
        if had_invalid_proposals and repair_used == 0 and bounded_repair >= 1:
            repair_attempted = True
            repair_messages = [
                ChatMessage(
                    role="system",
                    content=(
                        "Fix the extraction JSON so EVERY source_span is an exact substring copied verbatim "
                        "from <USER_MESSAGE>, every field/value matches actual lexical evidence in that span, "
                        "and self-corrections use the final instruction."
                    ),
                ),
                ChatMessage(
                    role="user",
                    content=(
                        f"<USER_MESSAGE>{extraction_input.message_text}</USER_MESSAGE>\n"
                        f"Validation issues: {'; '.join(val_warnings)}\n"
                        f"Previous JSON: {structured_res.raw_text[:1500]}"
                    ),
                ),
            ]
            repair_res = await adapter.generate_text(
                user_id=extraction_input.user_id,
                messages=repair_messages,
                purpose="repair",
                config=frozen,
                schema_or_prompt_version=f"{EXTRACTION_PROMPT_VERSION}/{EXTRACTION_SCHEMA_VERSION}",
                response_format=ModelExtractionOutput.model_json_schema(),
                attempt_offset=len(attempts),
                force_retry_flag=True,
                settings=settings,
                cancel_event=cancel_event,
            )
            attempts.extend(repair_res.attempts)
            repair_used += 1
            repaired_raw = repair_res.text

            try:
                repaired_parsed = ModelExtractionOutput.model_validate(json.loads(repair_res.text))
                repair_succeeded = True
                val_outcome, val_proposals, val_clar_reason, val_clar_q, rep_warn = (
                    validate_and_resolve_raw_proposals(
                        repaired_parsed,
                        extraction_input=extraction_input,
                        require_bound_task=require_bound_task,
                    )
                )
                all_warnings.extend(rep_warn)
            except Exception as exc:
                repair_succeeded = False
                model_failed = True
                all_warnings.append(f"Semantic repair attempt failed validation: {exc}")
    else:
        model_failed = True
        if structured_res.validation_error:
            all_warnings.append(f"Model schema failure: {structured_res.validation_error}")

    validated_stage_outcome: ExtractionOutcome = "no_op" if model_failed else val_outcome
    validated_stage_proposals: list[ValidatedExtractionProposal] = [] if model_failed else list(val_proposals)

    (
        final_outcome,
        final_proposals,
        final_clar_reason,
        final_clar_q,
        det_warnings,
        det_applied,
    ) = _apply_deterministic_rescue(
        extraction_input=extraction_input,
        base_outcome=validated_stage_outcome,
        base_proposals=validated_stage_proposals,
        base_clar_reason=val_clar_reason,
        base_clar_q=val_clar_q,
        require_bound_task=require_bound_task,
        model_failed=model_failed,
    )
    all_warnings.extend(det_warnings)

    if det_applied or model_failed:
        final_method: ExtractionMethod = "no_op" if final_outcome == "no_op" else "fallback"
    elif repair_attempted and repair_succeeded:
        final_method = "repaired_model"
    else:
        final_method = "model"

    stage_trace = ExtractionStageTrace(
        initial_raw_output=initial_raw or structured_res.raw_text,
        initial_proposals_count=initial_props_count,
        initial_validation_outcome=initial_val_outcome,
        initial_validation_warnings=initial_val_warnings,
        repaired_raw_output=repaired_raw,
        repair_attempted=repair_attempted,
        repair_succeeded=repair_succeeded,
        validated_repaired_outcome=validated_stage_outcome,
        validated_repaired_proposals=validated_stage_proposals,
        deterministic_fallback_used=bool(det_applied),
        deterministic_corrections_applied=det_applied,
        final_method=final_method,
        final_outcome=final_outcome,
    )

    return ExtractionResult(
        outcome=final_outcome,
        method=final_method,
        proposals=final_proposals,
        clarification_reason=final_clar_reason,
        clarification_question=final_clar_q,
        validation_warnings=all_warnings,
        prompt_version=EXTRACTION_PROMPT_VERSION,
        schema_version=EXTRACTION_SCHEMA_VERSION,
        frozen_model=frozen.model,
        frozen_generation_config=frozen.to_dict(),
        attempts=attempts,
        raw_model_output=repaired_raw or initial_raw or structured_res.raw_text,
        stage_trace=stage_trace,
    )
