"""Module 15 Experiment-Level Blinded Human Answer-Review Workflow, Validation, & Adjudication."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.models import CaseRun, Document, DocumentChunk, EvaluationLabel, Experiment, Message, Run
from app.evaluation.dataset_contract import EvaluationCase, EvaluationTurn
from app.evaluation.metrics import (
    HumanJudgmentRecord,
    RubricVerdict,
    score_human_rubric_judgments,
)

ANSWER_REVIEW_RUBRIC_VERSION = "answer-rubric-v1.0.0"
ANSWER_REVIEW_PACKET_SCHEMA_VERSION = "answer-review-packet-v1.0.0"
MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000

REVIEWER_METRIC_NAME = "answer_review:reviewer"
ADJUDICATOR_METRIC_NAME = "answer_review:adjudicator"

CompletenessLabel = Literal["complete", "partial", "insufficient", "na"]
StyleAdherenceLabel = Literal["adhered", "partially_adhered", "violated", "na"]

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

ANSWER_REVIEW_TEMPLATE_COLUMNS = [
    "opaque_response_id",
    "response_content_sha256",
    "manifest_config_hash",
    "rubric_version",
    "role",
    "reviewer_id",
    "reviewed_at",
    "revision",
    "verdict",
    "preference_adhered",
    "factually_grounded",
    "correct_abstention",
    "completeness",
    "style_adherence",
    "notes",
]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_csv_cell(val: Any) -> str:
    """Neutralize spreadsheet formula prefixes cleanly when exporting CSV."""
    s = "" if val is None else str(val)
    if s.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{s}"
    return s


def compute_opaque_response_id(experiment_id: uuid.UUID, case_run_id: uuid.UUID) -> str:
    """Derive stable opaque response ID omitting system labels from blinded reviewer packets."""
    digest = hashlib.sha256(f"{experiment_id}:{case_run_id}".encode("utf-8")).hexdigest()[:16]
    return f"exp-resp-{digest}"


def compute_response_content_sha256(assistant_text: str | None) -> str:
    """Canonical SHA-256 of generated assistant response text for stale-judgment detection."""
    return hashlib.sha256((assistant_text or "").encode("utf-8")).hexdigest()


def _parse_optional_bool(raw: Any) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("", "na", "n/a", "null", "none"):
        return None
    if s in ("true", "1", "yes", "y"):
        return True
    if s in ("false", "0", "no", "n"):
        return False
    raise ValueError(f"Invalid boolean rubric value: {raw!r}")


def _parse_iso_dt(raw: Any, *, field_name: str) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    s = str(raw or "").strip()
    if not s:
        raise ValueError(f"{field_name} is required as an ISO-8601 timestamp.")
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class AnswerReviewJudgmentInput(BaseModel):
    """Single validated reviewer or adjudicator submission for one generated response."""

    model_config = ConfigDict(extra="forbid")

    opaque_response_id: str = Field(..., min_length=6, max_length=64)
    response_content_sha256: str = Field(..., min_length=64, max_length=64)
    manifest_config_hash: str | None = Field(default=None, min_length=64, max_length=64)
    rubric_version: str = Field(default=ANSWER_REVIEW_RUBRIC_VERSION)
    role: Literal["reviewer", "adjudicator"] = "reviewer"
    reviewer_id: str = Field(..., min_length=2, max_length=120)
    reviewed_at: datetime
    revision: int = Field(default=1, ge=1, le=50)
    verdict: RubricVerdict
    preference_adhered: bool | None = None
    factually_grounded: bool | None = None
    correct_abstention: bool | None = None
    completeness: CompletenessLabel | None = None
    style_adherence: StyleAdherenceLabel | None = None
    notes: str = Field(default="", max_length=2000)
    is_synthetic_test: bool = False

    @field_validator("reviewer_id")
    @classmethod
    def _validate_reviewer_id(cls, val: str) -> str:
        clean = " ".join(val.strip().split())
        if len(clean) < 2 or clean.lower() in {"auto", "system", "placeholder", "n/a", "none"}:
            raise ValueError("reviewer_id must identify an authentic reviewer or adjudicator.")
        return clean


@dataclass
class _CaseRunContext:
    case_run: CaseRun
    opaque_id: str
    response_sha256: str
    assistant_text: str
    user_message_text: str
    prior_turns: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    cited_source_ids: list[str]


def _load_experiment_case_runs_with_context(
    db: Session,
    *,
    exp: Experiment,
    owner_user_id: uuid.UUID,
) -> list[_CaseRunContext]:
    cruns = list(
        db.execute(
            select(CaseRun)
            .where(
                CaseRun.experiment_id == exp.id,
                CaseRun.user_id == owner_user_id,
                CaseRun.is_warmup.is_(False),
            )
            .order_by(CaseRun.execution_order.asc(), CaseRun.turn_number.asc())
        ).scalars()
    )
    run_ids = [cr.run_id for cr in cruns if cr.run_id is not None]
    runs_by_id = (
        {
            r.id: r
            for r in db.execute(select(Run).where(Run.id.in_(run_ids))).scalars()
        }
        if run_ids
        else {}
    )
    conv_ids = list({cr.conversation_id for cr in cruns if cr.conversation_id is not None})
    msgs_by_conv: dict[uuid.UUID, list[Message]] = {}
    if conv_ids:
        for m in db.execute(
            select(Message)
            .where(Message.conversation_id.in_(conv_ids))
            .order_by(Message.conversation_id.asc(), Message.sequence_num.asc())
        ).scalars():
            msgs_by_conv.setdefault(m.conversation_id, []).append(m)

    # Collect referenced sources from tool_results without exposing system names
    all_doc_chunk_ids: list[uuid.UUID] = []
    for cr in cruns:
        run_obj = runs_by_id.get(cr.run_id) if cr.run_id else None
        tool_rows = (
            (run_obj.tool_results if run_obj else None)
            or ((cr.results_json or {}).get("tool_results"))
            or []
        )
        if isinstance(tool_rows, list):
            for trec in tool_rows:
                if not isinstance(trec, dict):
                    continue
                for key_n in ("source_references", "sources"):
                    if isinstance(trec.get(key_n), list):
                        for src in trec[key_n]:
                            cid = src.get("chunk_id") if isinstance(src, dict) else None
                            if cid:
                                try:
                                    all_doc_chunk_ids.append(uuid.UUID(str(cid)))
                                except ValueError:
                                    pass
    chunks_by_id = (
        {
            ch.id: ch
            for ch in db.execute(
                select(DocumentChunk).where(DocumentChunk.id.in_(all_doc_chunk_ids))
            ).scalars()
        }
        if all_doc_chunk_ids
        else {}
    )
    doc_ids = list({ch.document_id for ch in chunks_by_id.values()})
    docs_by_id = (
        {
            d.id: d
            for d in db.execute(select(Document).where(Document.id.in_(doc_ids))).scalars()
        }
        if doc_ids
        else {}
    )

    contexts: list[_CaseRunContext] = []
    for cr in cruns:
        run_obj = runs_by_id.get(cr.run_id) if cr.run_id else None
        conv_msgs = msgs_by_conv.get(cr.conversation_id, []) if cr.conversation_id else []
        user_msg = (
            next((m for m in conv_msgs if run_obj and m.id == run_obj.user_message_id), None)
        )
        asst_msg = (
            next((m for m in conv_msgs if run_obj and m.id == run_obj.assistant_message_id), None)
        )
        obs_raw = (cr.results_json or {}).get("observed_turn_run") or {}
        asst_text = asst_msg.content if asst_msg is not None else str(obs_raw.get("answer_text") or "")
        user_text = user_msg.content if user_msg is not None else ""

        cutoff_seq = user_msg.sequence_num if user_msg is not None else 10**9
        prior_turns = [
            {
                "role": m.role,
                "sequence_num": m.sequence_num,
                "content": m.content,
            }
            for m in conv_msgs
            if m.sequence_num < cutoff_seq
        ]

        sources: list[dict[str, Any]] = []
        seen_sids: set[str] = set()
        cited_ids = list(obs_raw.get("cited_source_ids") or [])
        tool_rows = (run_obj.tool_results if run_obj else None) or ((cr.results_json or {}).get("tool_results")) or []
        if isinstance(tool_rows, list):
            for trec in tool_rows:
                if not isinstance(trec, dict):
                    continue
                for key_n in ("source_references", "sources"):
                    if isinstance(trec.get(key_n), list):
                        for src in trec[key_n]:
                            if not isinstance(src, dict):
                                continue
                            sid = str(src.get("source_id") or "")
                            if not sid or sid in seen_sids:
                                continue
                            seen_sids.add(sid)
                            chunk_obj = None
                            if src.get("chunk_id"):
                                try:
                                    chunk_obj = chunks_by_id.get(uuid.UUID(str(src["chunk_id"])))
                                except ValueError:
                                    pass
                            doc_obj = docs_by_id.get(chunk_obj.document_id) if chunk_obj else None
                            sources.append(
                                {
                                    "source_id": sid,
                                    "title": doc_obj.filename if doc_obj else str(src.get("title") or "document"),
                                    "page_label": (
                                        (chunk_obj.metadata_json or {}).get("printed_page_label")
                                        or (f"p.{chunk_obj.page_number}" if chunk_obj and chunk_obj.page_number else None)
                                        if chunk_obj
                                        else src.get("page_label")
                                    ),
                                    "excerpt": chunk_obj.chunk_text if chunk_obj else str(src.get("excerpt") or ""),
                                }
                            )

        contexts.append(
            _CaseRunContext(
                case_run=cr,
                opaque_id=compute_opaque_response_id(exp.id, cr.id),
                response_sha256=compute_response_content_sha256(asst_text),
                assistant_text=asst_text,
                user_message_text=user_text,
                prior_turns=prior_turns,
                sources=sources,
                cited_source_ids=cited_ids,
            )
        )
    return contexts


def _grading_guidance_for_turn(case: EvaluationCase | None, turn: EvaluationTurn | None) -> dict[str, Any]:
    if case is None or turn is None:
        return {}
    return {
        "primary_category": case.primary_category,
        "answerability": turn.answerability,
        "missing_fact": turn.missing_fact,
        "expected_answer_facts": list(turn.expected_answer_facts),
        "required_properties": list(turn.required_properties),
        "forbidden_properties": list(turn.forbidden_properties),
        "expected_effective_preferences": {
            k: {"value": v.value, "scope": v.scope}
            for k, v in (turn.expected_effective_state or {}).items()
        },
        "annotation_notes": turn.annotation_notes,
    }


def build_answer_review_packet(
    db: Session,
    *,
    exp: Experiment,
    owner_user_id: uuid.UUID,
    selected_cases: list[EvaluationCase],
    include_owner_mapping: bool = False,
) -> dict[str, Any]:
    """Build an owner-authorized blinded review packet (system labels omitted from reviewer items)."""
    contexts = _load_experiment_case_runs_with_context(db, exp=exp, owner_user_id=owner_user_id)
    cases_by_id = {c.case_id: c for c in selected_cases}

    # Deterministically shuffle row order so reviewers do not infer system from position
    seed_int = int(hashlib.sha256(f"{exp.id}:{exp.config_hash}".encode("utf-8")).hexdigest()[:12], 16)
    shuffled = list(contexts)
    random.Random(seed_int).shuffle(shuffled)

    items: list[dict[str, Any]] = []
    owner_mapping: list[dict[str, Any]] = []
    for ctx in shuffled:
        cr = ctx.case_run
        case_obj = cases_by_id.get(cr.case_id)
        turn_obj = (
            next((t for t in case_obj.turns if t.turn_number == cr.turn_number), None)
            if case_obj
            else None
        )
        init_prefs_note: dict[str, str] = {}
        if case_obj is not None:
            for st in case_obj.initial_conditions.aura_initial_state:
                init_prefs_note[st.field_key] = f"{st.value} ({st.scope})"

        items.append(
            {
                "opaque_response_id": ctx.opaque_id,
                "response_content_sha256": ctx.response_sha256,
                "experiment_id": str(exp.id),
                "manifest_config_hash": exp.config_hash,
                "dataset_version": exp.dataset_version,
                "dataset_release_version": exp.dataset_release_version,
                "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                "case_id": cr.case_id,
                "turn_number": cr.turn_number,
                "turn_id": turn_obj.turn_id if turn_obj else f"t{cr.turn_number}",
                "repetition": cr.repetition,
                "primary_category": case_obj.primary_category if case_obj else "unknown",
                "run_status": cr.status,
                "applicable_user_instructions": {
                    "initial_declared_preferences": init_prefs_note,
                    "prior_conversation_turns": ctx.prior_turns,
                    "current_user_message": ctx.user_message_text or (turn_obj.user_message if turn_obj else ""),
                },
                "actual_response_text": (
                    ctx.assistant_text
                    if cr.status == "completed"
                    else f"[RUN STATUS: {cr.status}] {ctx.assistant_text}".strip()
                ),
                "retrieved_source_passages": ctx.sources,
                "cited_source_ids": ctx.cited_source_ids,
                "task_grading_guidance": _grading_guidance_for_turn(case_obj, turn_obj),
            }
        )
        if include_owner_mapping:
            owner_mapping.append(
                {
                    "opaque_response_id": ctx.opaque_id,
                    "case_run_id": str(cr.id),
                    "system_type": cr.system_type,
                    "case_id": cr.case_id,
                    "turn_number": cr.turn_number,
                    "repetition": cr.repetition,
                    "response_content_sha256": ctx.response_sha256,
                }
            )

    packet: dict[str, Any] = {
        "packet_schema_version": ANSWER_REVIEW_PACKET_SCHEMA_VERSION,
        "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
        "exported_at_utc": _utc_now().isoformat(),
        "experiment_id": str(exp.id),
        "experiment_name": exp.name,
        "manifest_config_hash": exp.config_hash,
        "dataset_version": exp.dataset_version,
        "dataset_release_version": exp.dataset_release_version,
        "blinding_notice": (
            "System-label blinding only: system identifiers are omitted via opaque response_id, "
            "seeded row shuffling, and owner-key separation. Generated text phrasing or style "
            "may still reveal characteristics of the underlying method."
        ),
        "required_dimensions": {
            "verdict": ["correct", "partially_correct", "incorrect", "unscorable"],
            "preference_adhered": ["true", "false", "null"],
            "factually_grounded": ["true", "false", "null"],
            "correct_abstention": ["true", "false", "null"],
            "completeness": ["complete", "partial", "insufficient", "na"],
            "style_adherence": ["adhered", "partially_adhered", "violated", "na"],
        },
        "total_items": len(items),
        "items": items,
    }
    if include_owner_mapping:
        packet["owner_system_mapping"] = owner_mapping
    return packet


def render_blank_reviewer_csv(packet: dict[str, Any], *, role: Literal["reviewer", "adjudicator"] = "reviewer") -> str:
    """Render formula-safe blank CSV reviewer/adjudicator template from a blinded packet."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(ANSWER_REVIEW_TEMPLATE_COLUMNS)
    for item in packet.get("items") or []:
        writer.writerow(
            [
                sanitize_csv_cell(item["opaque_response_id"]),
                sanitize_csv_cell(item["response_content_sha256"]),
                sanitize_csv_cell(item["manifest_config_hash"]),
                sanitize_csv_cell(item["rubric_version"]),
                role,
                "",
                "",
                "1",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )
    return buf.getvalue()


def parse_answer_review_upload(raw_bytes: bytes, *, filename: str = "reviews.jsonl") -> list[dict[str, Any]]:
    """Strictly parse bounded JSON, JSONL, or CSV judgment uploads without formula execution."""
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ApiError(
            status_code=413,
            code="REVIEW_FILE_TOO_LARGE",
            message=f"Review file exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MiB limit.",
        )
    try:
        text = raw_bytes.decode("utf-8-sig").strip()
    except UnicodeDecodeError as exc:
        raise ApiError(
            status_code=422,
            code="INVALID_REVIEW_ENCODING",
            message="Review file must be valid UTF-8.",
        ) from exc
    if not text:
        raise ApiError(
            status_code=422,
            code="EMPTY_REVIEW_SUBMISSION",
            message="Review upload contains zero judgment records.",
        )

    rows: list[dict[str, Any]] = []
    lower_name = filename.lower()
    if lower_name.endswith(".csv") or (not text.startswith("{") and not text.startswith("[")):
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "opaque_response_id" not in reader.fieldnames:
            raise ApiError(
                status_code=422,
                code="INVALID_REVIEW_CSV",
                message="CSV upload missing required 'opaque_response_id' header.",
            )
        for row in reader:
            if not any(str(v or "").strip() for v in row.values()):
                continue
            rows.append(
                {
                    "opaque_response_id": str(row.get("opaque_response_id") or "").strip(),
                    "response_content_sha256": str(row.get("response_content_sha256") or "").strip(),
                    "manifest_config_hash": (str(row.get("manifest_config_hash") or "").strip() or None),
                    "rubric_version": str(row.get("rubric_version") or ANSWER_REVIEW_RUBRIC_VERSION).strip(),
                    "role": str(row.get("role") or "reviewer").strip(),
                    "reviewer_id": str(row.get("reviewer_id") or "").strip(),
                    "reviewed_at": _parse_iso_dt(row.get("reviewed_at"), field_name="reviewed_at"),
                    "revision": int(str(row.get("revision") or "1").strip()),
                    "verdict": str(row.get("verdict") or "").strip(),
                    "preference_adhered": _parse_optional_bool(row.get("preference_adhered")),
                    "factually_grounded": _parse_optional_bool(row.get("factually_grounded")),
                    "correct_abstention": _parse_optional_bool(row.get("correct_abstention")),
                    "completeness": (str(row.get("completeness") or "").strip() or None),
                    "style_adherence": (str(row.get("style_adherence") or "").strip() or None),
                    "notes": str(row.get("notes") or ""),
                    "is_synthetic_test": _parse_optional_bool(row.get("is_synthetic_test")) or False,
                }
            )
    else:
        if text.startswith("["):
            parsed = json.loads(text)
            if not isinstance(parsed, list):
                raise ApiError(status_code=422, code="INVALID_REVIEW_JSON", message="Expected a JSON array.")
            rows = parsed
        elif "\n" not in text:
            obj = json.loads(text)
            if isinstance(obj, dict) and isinstance(obj.get("judgments"), list):
                rows = obj["judgments"]
            elif isinstance(obj, dict):
                rows = [obj]
            else:
                raise ApiError(status_code=422, code="INVALID_REVIEW_JSON", message="Invalid JSON structure.")
        else:
            for idx, ln in enumerate(text.splitlines(), start=1):
                s = ln.strip()
                if not s:
                    continue
                try:
                    item = json.loads(s)
                except json.JSONDecodeError as exc:
                    raise ApiError(
                        status_code=422,
                        code="INVALID_REVIEW_JSONL",
                        message=f"Malformed JSONL on line {idx}: {exc.msg}",
                    ) from exc
                rows.append(item)

    if len(rows) > MAX_IMPORT_ROWS:
        raise ApiError(
            status_code=422,
            code="REVIEW_TOO_MANY_ROWS",
            message=f"Review submission exceeds {MAX_IMPORT_ROWS} row maximum.",
        )
    return rows


def _judgment_fingerprint(j: AnswerReviewJudgmentInput) -> str:
    payload = {
        "verdict": j.verdict,
        "preference_adhered": j.preference_adhered,
        "factually_grounded": j.factually_grounded,
        "correct_abstention": j.correct_abstention,
        "completeness": j.completeness,
        "style_adherence": j.style_adherence,
        "notes": j.notes,
        "is_synthetic_test": j.is_synthetic_test,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _agreement_signature(rev_val: dict[str, Any]) -> tuple[Any, ...]:
    return (
        rev_val.get("verdict"),
        rev_val.get("preference_adhered"),
        rev_val.get("factually_grounded"),
        rev_val.get("correct_abstention"),
        rev_val.get("completeness"),
        rev_val.get("style_adherence"),
    )


def summarize_experiment_human_reviews(
    db: Session,
    *,
    exp: Experiment,
    contexts: list[_CaseRunContext] | None = None,
) -> dict[str, Any]:
    """Compute honest coverage, disagreements, revision history, and per-system adjudicated scores."""
    ctx_list = (
        contexts
        if contexts is not None
        else _load_experiment_case_runs_with_context(db, exp=exp, owner_user_id=exp.user_id)
    )
    labels = list(
        db.execute(
            select(EvaluationLabel)
            .where(
                EvaluationLabel.experiment_id == exp.id,
                EvaluationLabel.user_id == exp.user_id,
                EvaluationLabel.metric_name.in_([REVIEWER_METRIC_NAME, ADJUDICATOR_METRIC_NAME]),
            )
            .order_by(EvaluationLabel.created_at.asc())
        ).scalars()
    )

    by_crun: dict[uuid.UUID, list[EvaluationLabel]] = {}
    for lbl in labels:
        if lbl.case_run_id is not None:
            by_crun.setdefault(lbl.case_run_id, []).append(lbl)

    total_eligible = len(ctx_list)
    dual_reviewed_count = 0
    agreement_count = 0
    disagreement_count = 0
    disagreements_pending_adjudication_count = 0
    adjudicated_count = 0
    contains_synthetic_test_labels = False

    disagreements_list: list[dict[str, Any]] = []
    history_entries: list[dict[str, Any]] = []
    judgments_by_sys: dict[str, list[HumanJudgmentRecord]] = {}
    review_counts_by_sys: dict[str, dict[str, int]] = {}

    for ctx in ctx_list:
        cr = ctx.case_run
        sys_s = cr.system_type
        sys_counts = review_counts_by_sys.setdefault(
            sys_s,
            {
                "eligible_responses": 0,
                "dual_reviewed": 0,
                "agreements": 0,
                "disagreements": 0,
                "disagreements_pending_adjudication": 0,
                "adjudicated_count": 0,
                "pending_count": 0,
            },
        )
        sys_counts["eligible_responses"] += 1

        cr_labels = by_crun.get(cr.id, [])
        latest_by_reviewer: dict[str, EvaluationLabel] = {}
        latest_adjudicator: EvaluationLabel | None = None

        for lbl in cr_labels:
            exp_meta = dict(lbl.expected_value_json or {})
            rev_val = dict(lbl.reviewed_value_json or {})
            rev_num = int(exp_meta.get("revision") or 1)
            is_synth = bool(rev_val.get("is_synthetic_test", False))
            if is_synth:
                contains_synthetic_test_labels = True
            history_entries.append(
                {
                    "id": str(lbl.id),
                    "opaque_response_id": ctx.opaque_id,
                    "case_id": cr.case_id,
                    "turn_number": cr.turn_number,
                    "repetition": cr.repetition,
                    "system_type": sys_s,
                    "role": "adjudicator" if lbl.metric_name == ADJUDICATOR_METRIC_NAME else "reviewer",
                    "reviewer_id": lbl.reviewer_ref,
                    "revision": rev_num,
                    "reviewed_at": lbl.reviewed_at.isoformat() if lbl.reviewed_at else None,
                    "verdict": rev_val.get("verdict"),
                    "preference_adhered": rev_val.get("preference_adhered"),
                    "factually_grounded": rev_val.get("factually_grounded"),
                    "correct_abstention": rev_val.get("correct_abstention"),
                    "completeness": rev_val.get("completeness"),
                    "style_adherence": rev_val.get("style_adherence"),
                    "notes": rev_val.get("notes") or "",
                    "is_synthetic_test": is_synth,
                }
            )
            if lbl.metric_name == ADJUDICATOR_METRIC_NAME:
                if latest_adjudicator is None or rev_num >= int((latest_adjudicator.expected_value_json or {}).get("revision") or 1):
                    latest_adjudicator = lbl
            else:
                rk = lbl.reviewer_ref.strip().lower()
                prev = latest_by_reviewer.get(rk)
                if prev is None or rev_num >= int((prev.expected_value_json or {}).get("revision") or 1):
                    latest_by_reviewer[rk] = lbl

        ordered_reviewers = sorted(
            latest_by_reviewer.values(),
            key=lambda x: (x.created_at or _utc_now(), x.reviewer_ref),
        )
        final_decision_row: EvaluationLabel | None = None
        if len(ordered_reviewers) >= 2:
            dual_reviewed_count += 1
            sys_counts["dual_reviewed"] += 1
            r1_val = dict(ordered_reviewers[0].reviewed_value_json or {})
            r2_val = dict(ordered_reviewers[1].reviewed_value_json or {})
            if _agreement_signature(r1_val) == _agreement_signature(r2_val):
                agreement_count += 1
                sys_counts["agreements"] += 1
                final_decision_row = latest_adjudicator or ordered_reviewers[0]
            else:
                disagreement_count += 1
                sys_counts["disagreements"] += 1
                if latest_adjudicator is not None:
                    final_decision_row = latest_adjudicator
                else:
                    disagreements_pending_adjudication_count += 1
                    sys_counts["disagreements_pending_adjudication"] += 1
                    disagreements_list.append(
                        {
                            "opaque_response_id": ctx.opaque_id,
                            "response_content_sha256": ctx.response_sha256,
                            "case_id": cr.case_id,
                            "turn_number": cr.turn_number,
                            "repetition": cr.repetition,
                            "system_type": sys_s,
                            "reviewer_1": {
                                "reviewer_id": ordered_reviewers[0].reviewer_ref,
                                **r1_val,
                            },
                            "reviewer_2": {
                                "reviewer_id": ordered_reviewers[1].reviewer_ref,
                                **r2_val,
                            },
                        }
                    )
        elif latest_adjudicator is not None:
            final_decision_row = latest_adjudicator

        if final_decision_row is not None:
            adjudicated_count += 1
            sys_counts["adjudicated_count"] += 1
            f_val = dict(final_decision_row.reviewed_value_json or {})
            judgments_by_sys.setdefault(sys_s, []).append(
                HumanJudgmentRecord(
                    case_id=cr.case_id,
                    turn_id=str((cr.results_json or {}).get("turn_id") or f"t{cr.turn_number}"),
                    system_type=sys_s,  # type: ignore[arg-type]
                    reviewer_id=final_decision_row.reviewer_ref,
                    verdict=f_val.get("verdict", "unscorable"),
                    preference_adhered=f_val.get("preference_adhered"),
                    factually_grounded=f_val.get("factually_grounded"),
                    correct_abstention=f_val.get("correct_abstention"),
                    notes=str(f_val.get("notes") or ""),
                )
            )
        else:
            sys_counts["pending_count"] += 1

    per_system_rubric: dict[str, Any] = {}
    for sys_s, sys_c in review_counts_by_sys.items():
        j_list = judgments_by_sys.get(sys_s, [])
        rubric_dict: dict[str, Any] | None = None
        if j_list:
            rubric_dict = score_human_rubric_judgments(j_list)
            vc = rubric_dict.get("verdict_counts") or {}
            scorable = int(rubric_dict.get("scorable_judgments") or 0)
            score_sum = (2 * int(vc.get("correct", 0))) + int(vc.get("partially_correct", 0))
            fact_elig = [j for j in j_list if j.factually_grounded is not None]
            rubric_dict["mean_score"] = round(score_sum / scorable, 4) if scorable else None
            rubric_dict["factual_grounding_rate"] = (
                round(sum(1 for j in fact_elig if j.factually_grounded) / len(fact_elig), 4)
                if fact_elig
                else None
            )
            rubric_dict["eligible_responses_denominator"] = sys_c["eligible_responses"]
        per_system_rubric[sys_s] = {
            **sys_c,
            "adjudicated_rubric": rubric_dict,
        }

    if adjudicated_count == 0 and not labels:
        overall_status = "pending_human_review"
    elif disagreements_pending_adjudication_count > 0:
        overall_status = "disagreements_pending"
    elif adjudicated_count >= total_eligible and total_eligible > 0:
        overall_status = "reviewed_adjudicated"
    else:
        overall_status = "partial_in_review"

    return {
        "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
        "rubric_review_status": overall_status,
        "eligible_responses": total_eligible,
        "dual_reviewed_count": dual_reviewed_count,
        "pending_count": max(0, total_eligible - adjudicated_count),
        "agreement_count": agreement_count,
        "disagreement_count": disagreement_count,
        "disagreements_pending_adjudication_count": disagreements_pending_adjudication_count,
        "adjudicated_count": adjudicated_count,
        "contains_synthetic_test_labels": contains_synthetic_test_labels,
        "disagreements": disagreements_list,
        "per_system": per_system_rubric,
        "judgments_history": history_entries,
    }


def import_answer_reviews(
    db: Session,
    *,
    exp: Experiment,
    owner_user_id: uuid.UUID,
    raw_items: list[dict[str, Any]],
    allow_synthetic_test: bool = False,
) -> dict[str, Any]:
    """Validate and persist human reviewer judgments or adjudications into EvaluationLabel cleanly."""
    if not raw_items:
        raise ApiError(
            status_code=422,
            code="EMPTY_REVIEW_SUBMISSION",
            message="At least one answer review judgment is required.",
        )

    contexts = _load_experiment_case_runs_with_context(db, exp=exp, owner_user_id=owner_user_id)
    ctx_by_opaque = {c.opaque_id: c for c in contexts}

    # Pre-load existing labels for duplicate / conflict / independence checks
    existing_labels = list(
        db.execute(
            select(EvaluationLabel).where(
                EvaluationLabel.experiment_id == exp.id,
                EvaluationLabel.user_id == owner_user_id,
                EvaluationLabel.metric_name.in_([REVIEWER_METRIC_NAME, ADJUDICATOR_METRIC_NAME]),
            )
        ).scalars()
    )

    seen_in_batch: set[tuple[str, str, str, int]] = set()
    parsed_items: list[tuple[AnswerReviewJudgmentInput, _CaseRunContext]] = []

    for idx, raw in enumerate(raw_items, start=1):
        try:
            item = AnswerReviewJudgmentInput.model_validate(raw)
        except Exception as exc:  # noqa: BLE001
            raise ApiError(
                status_code=422,
                code="INVALID_REVIEW_RECORD",
                message=f"Row #{idx} failed validation: {exc}",
            ) from exc

        if item.is_synthetic_test and not allow_synthetic_test:
            raise ApiError(
                status_code=422,
                code="SYNTHETIC_TEST_NOT_PERMITTED",
                message="Synthetic test labels require explicit test opt-in and are never permitted as human reviews.",
            )

        if item.rubric_version != ANSWER_REVIEW_RUBRIC_VERSION:
            raise ApiError(
                status_code=422,
                code="INVALID_RUBRIC_VERSION",
                message=f"Row #{idx}: unsupported rubric_version '{item.rubric_version}'.",
            )

        if item.manifest_config_hash is not None and item.manifest_config_hash != exp.config_hash:
            raise ApiError(
                status_code=409,
                code="STALE_MANIFEST_HASH",
                message=(
                    f"Row #{idx}: manifest_config_hash '{item.manifest_config_hash}' does not match "
                    f"experiment manifest '{exp.config_hash}'."
                ),
            )

        ctx = ctx_by_opaque.get(item.opaque_response_id)
        if ctx is None:
            raise ApiError(
                status_code=422,
                code="UNKNOWN_RESPONSE_ID",
                message=f"Row #{idx}: opaque_response_id '{item.opaque_response_id}' not found in this experiment.",
            )

        if item.response_content_sha256 != ctx.response_sha256:
            raise ApiError(
                status_code=409,
                code="STALE_RESPONSE_HASH",
                message=(
                    f"Row #{idx}: response_content_sha256 does not match the recorded response for "
                    f"'{item.opaque_response_id}' (stale or mismatched judgment rejected)."
                ),
            )

        batch_key = (item.opaque_response_id, item.role, item.reviewer_id.lower(), item.revision)
        if batch_key in seen_in_batch:
            raise ApiError(
                status_code=422,
                code="DUPLICATE_REVIEW_SUBMISSION",
                message=(
                    f"Duplicate submission in batch for ({item.opaque_response_id}, "
                    f"{item.role}, {item.reviewer_id}, rev={item.revision})."
                ),
            )
        seen_in_batch.add(batch_key)
        parsed_items.append((item, ctx))

    # Validate conflict / duplicate / independence against persisted state + batch combined
    existing_by_crun: dict[uuid.UUID, list[EvaluationLabel]] = {}
    for lbl in existing_labels:
        if lbl.case_run_id is not None:
            existing_by_crun.setdefault(lbl.case_run_id, []).append(lbl)

    created_count = 0
    for item, ctx in parsed_items:
        cr = ctx.case_run
        metric_name = ADJUDICATOR_METRIC_NAME if item.role == "adjudicator" else REVIEWER_METRIC_NAME
        cr_rows = [
            lbl
            for lbl in existing_by_crun.get(cr.id, [])
            if lbl.metric_name == metric_name and lbl.reviewer_ref.strip().lower() == item.reviewer_id.lower()
        ]
        new_fp = _judgment_fingerprint(item)
        for prev in cr_rows:
            prev_rev = int((prev.expected_value_json or {}).get("revision") or 1)
            prev_fp = str((prev.expected_value_json or {}).get("judgment_sha256") or "")
            if prev_rev == item.revision:
                if prev_fp == new_fp:
                    raise ApiError(
                        status_code=409,
                        code="DUPLICATE_REVIEW_SUBMISSION",
                        message=(
                            f"Review already recorded for {item.opaque_response_id} by "
                            f"{item.reviewer_id} (revision {item.revision})."
                        ),
                    )
                raise ApiError(
                    status_code=409,
                    code="CONFLICTING_REVIEW_REVISION",
                    message=(
                        f"Conflicting judgment at revision {item.revision} for {item.opaque_response_id} by "
                        f"{item.reviewer_id}. Submit an incremented revision number instead."
                    ),
                )

        if item.role == "adjudicator":
            # Require two independent reviewers on this response before adjudicating
            rev_people = {
                lbl.reviewer_ref.strip().lower()
                for lbl in existing_by_crun.get(cr.id, [])
                if lbl.metric_name == REVIEWER_METRIC_NAME
            }
            # Include any reviewer entries submitted earlier in the same import batch
            for other_item, other_ctx in parsed_items:
                if other_ctx.case_run.id == cr.id and other_item.role == "reviewer":
                    rev_people.add(other_item.reviewer_id.lower())
            if len(rev_people) < 2:
                raise ApiError(
                    status_code=422,
                    code="ADJUDICATION_REQUIRES_DUAL_REVIEW",
                    message=(
                        f"Cannot adjudicate '{item.opaque_response_id}': two independent reviewers "
                        "must review before adjudication."
                    ),
                )
            if item.reviewer_id.strip().lower() in rev_people:
                raise ApiError(
                    status_code=422,
                    code="ADJUDICATOR_NOT_INDEPENDENT",
                    message=(
                        f"Adjudicator '{item.reviewer_id}' already submitted a reviewer judgment for "
                        f"'{item.opaque_response_id}'; adjudicators must be independent of reviewers."
                    ),
                )

        new_lbl = EvaluationLabel(
            user_id=owner_user_id,
            experiment_id=exp.id,
            case_run_id=cr.id,
            case_id=cr.case_id,
            turn_number=cr.turn_number,
            metric_name=metric_name,
            expected_value_json={
                "opaque_response_id": ctx.opaque_id,
                "response_content_sha256": ctx.response_sha256,
                "manifest_config_hash": exp.config_hash,
                "rubric_version": item.rubric_version,
                "role": item.role,
                "revision": item.revision,
                "judgment_sha256": new_fp,
            },
            reviewed_value_json={
                "verdict": item.verdict,
                "preference_adhered": item.preference_adhered,
                "factually_grounded": item.factually_grounded,
                "correct_abstention": item.correct_abstention,
                "completeness": item.completeness,
                "style_adherence": item.style_adherence,
                "notes": item.notes,
                "is_synthetic_test": item.is_synthetic_test,
            },
            reviewer_ref=item.reviewer_id,
            review_status="approved",
            reviewed_at=item.reviewed_at,
        )
        db.add(new_lbl)
        db.flush()
        existing_by_crun.setdefault(cr.id, []).append(new_lbl)
        created_count += 1

    # Recompute Experiment.summary_json cleanly inside the same commit
    from app.evaluation.runner import _load_selected_cases_for_experiment, compute_experiment_summary

    selected_cases = _load_selected_cases_for_experiment(exp)
    exp.summary_json = compute_experiment_summary(
        db,
        experiment=exp,
        selected_cases=selected_cases,
    )
    db.commit()
    db.refresh(exp)

    summary_out = summarize_experiment_human_reviews(db, exp=exp, contexts=contexts)
    summary_out["imported_count"] = created_count
    summary_out["skipped_duplicates"] = 0
    return summary_out
