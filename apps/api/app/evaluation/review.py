"""Human review templates, dual-reviewer disagreement validation, adjudication, and release sealing (Module 11)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation.dataset_contract import (
    AdjudicationRecord,
    EVAL_CASE_SCHEMA_VERSION,
    EvaluationCase,
    ReviewerRecord,
)
from app.evaluation.validation import (
    DEFAULT_DATASET_DIR,
    DEFAULT_FIXTURES_DIR,
    audit_dataset_leakage,
    sha256_file,
    validate_dataset_and_evidence,
)

RELEASE_SCHEMA_VERSION = "eval-release-v1.0.0"

REVIEW_CSV_COLUMNS = [
    "case_id",
    "split",
    "primary_category",
    "scenario_family_id",
    "reviewer_1_id",
    "reviewer_1_reviewed_at",
    "reviewer_1_decision",
    "reviewer_1_scope_correct",
    "reviewer_1_ground_truth_correct",
    "reviewer_1_tools_correct",
    "reviewer_1_evidence_correct",
    "reviewer_1_category_split_ok",
    "reviewer_1_duplicate_clearance",
    "reviewer_1_notes",
    "reviewer_2_id",
    "reviewer_2_reviewed_at",
    "reviewer_2_decision",
    "reviewer_2_scope_correct",
    "reviewer_2_ground_truth_correct",
    "reviewer_2_tools_correct",
    "reviewer_2_evidence_correct",
    "reviewer_2_category_split_ok",
    "reviewer_2_duplicate_clearance",
    "reviewer_2_notes",
    "adjudicator_id",
    "adjudicated_at",
    "final_decision",
    "resolved_fields",
    "resolution_notes",
]


class CaseReviewSubmission(BaseModel):
    """Completed review bundle for a single benchmark case submitted by two independent reviewers."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    reviewer_1: ReviewerRecord
    reviewer_2: ReviewerRecord
    adjudication: AdjudicationRecord | None = None

    @model_validator(mode="after")
    def _validate_independence(self) -> CaseReviewSubmission:
        if self.reviewer_1.reviewer_id.strip().lower() == self.reviewer_2.reviewer_id.strip().lower():
            raise ValueError(
                f"Case '{self.case_id}': reviewer_1 and reviewer_2 must be distinct people."
            )
        return self


@dataclass
class ReviewValidationReport:
    """Result of validating human review completeness and adjudications."""

    ok: bool
    total_cases: int
    reviewed_cases: int
    unreviewed_cases: list[str] = field(default_factory=list)
    disagreements_needing_adjudication: list[dict[str, Any]] = field(default_factory=list)
    rejected_cases: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "total_cases": self.total_cases,
            "reviewed_cases": self.reviewed_cases,
            "unreviewed_cases": self.unreviewed_cases,
            "disagreements_needing_adjudication": self.disagreements_needing_adjudication,
            "rejected_cases": self.rejected_cases,
            "errors": self.errors,
        }


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    raise ValueError(f"Invalid boolean review field value: {val!r}")


def export_review_templates(
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    out_csv: Path,
    out_jsonl: Path,
) -> int:
    """Export blank review templates in CSV and JSONL formats without synthetic approvals."""
    cases, _, report = validate_dataset_and_evidence(
        dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
    )
    if not report.ok:
        raise ValueError(f"Cannot export review templates from invalid dataset: {report.errors[:3]}")

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=REVIEW_CSV_COLUMNS)
        writer.writeheader()
        for c in cases:
            row = {col: "" for col in REVIEW_CSV_COLUMNS}
            row["case_id"] = c.case_id
            row["split"] = c.split
            row["primary_category"] = c.primary_category
            row["scenario_family_id"] = c.scenario_family_id
            writer.writerow(row)

    jsonl_lines = [
        json.dumps(
            {
                "case_id": c.case_id,
                "split": c.split,
                "primary_category": c.primary_category,
                "scenario_family_id": c.scenario_family_id,
                "reviewer_1": None,
                "reviewer_2": None,
                "adjudication": None,
            },
            ensure_ascii=True,
        )
        for c in cases
    ]
    out_jsonl.write_text("\n".join(jsonl_lines) + "\n", encoding="utf-8")
    return len(cases)


def load_review_submissions(review_path: Path) -> tuple[dict[str, CaseReviewSubmission], list[str]]:
    """Load completed human reviews from either JSONL or CSV."""
    submissions: dict[str, CaseReviewSubmission] = {}
    errors: list[str] = []

    if not review_path.is_file():
        return submissions, [f"Review file not found: {review_path}"]

    if review_path.suffix.lower() == ".csv":
        with review_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader, start=2):
                cid = (row.get("case_id") or "").strip()
                if not cid:
                    continue
                if not (row.get("reviewer_1_id") or "").strip() or not (row.get("reviewer_2_id") or "").strip():
                    continue
                try:
                    r1 = ReviewerRecord(
                        reviewer_id=row["reviewer_1_id"].strip(),
                        reviewed_at=datetime.fromisoformat(row["reviewer_1_reviewed_at"].strip()),
                        decision=row["reviewer_1_decision"].strip(),  # type: ignore[arg-type]
                        scope_correct=_parse_bool(row["reviewer_1_scope_correct"]),
                        ground_truth_correct=_parse_bool(row["reviewer_1_ground_truth_correct"]),
                        tools_correct=_parse_bool(row["reviewer_1_tools_correct"]),
                        evidence_correct=_parse_bool(row["reviewer_1_evidence_correct"]),
                        category_split_ok=_parse_bool(row["reviewer_1_category_split_ok"]),
                        duplicate_clearance=_parse_bool(row["reviewer_1_duplicate_clearance"]),
                        notes=(row.get("reviewer_1_notes") or "").strip(),
                    )
                    r2 = ReviewerRecord(
                        reviewer_id=row["reviewer_2_id"].strip(),
                        reviewed_at=datetime.fromisoformat(row["reviewer_2_reviewed_at"].strip()),
                        decision=row["reviewer_2_decision"].strip(),  # type: ignore[arg-type]
                        scope_correct=_parse_bool(row["reviewer_2_scope_correct"]),
                        ground_truth_correct=_parse_bool(row["reviewer_2_ground_truth_correct"]),
                        tools_correct=_parse_bool(row["reviewer_2_tools_correct"]),
                        evidence_correct=_parse_bool(row["reviewer_2_evidence_correct"]),
                        category_split_ok=_parse_bool(row["reviewer_2_category_split_ok"]),
                        duplicate_clearance=_parse_bool(row["reviewer_2_duplicate_clearance"]),
                        notes=(row.get("reviewer_2_notes") or "").strip(),
                    )
                    adj = None
                    if (row.get("adjudicator_id") or "").strip():
                        adj = AdjudicationRecord(
                            adjudicator_id=row["adjudicator_id"].strip(),
                            adjudicated_at=datetime.fromisoformat(row["adjudicated_at"].strip()),
                            final_decision=row["final_decision"].strip(),  # type: ignore[arg-type]
                            resolved_fields=[
                                s.strip() for s in (row.get("resolved_fields") or "").split("|") if s.strip()
                            ],
                            resolution_notes=(row.get("resolution_notes") or "").strip(),
                        )
                    sub = CaseReviewSubmission(
                        case_id=cid, reviewer_1=r1, reviewer_2=r2, adjudication=adj
                    )
                    if cid in submissions:
                        errors.append(f"CSV line {idx}: duplicate review for '{cid}'.")
                    else:
                        submissions[cid] = sub
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"CSV line {idx} ({cid}): {exc}")
    else:
        for line_no, raw in enumerate(review_path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
                cid = str(obj.get("case_id") or "").strip()
                if obj.get("reviewer_1") is None or obj.get("reviewer_2") is None:
                    continue
                sub = CaseReviewSubmission.model_validate(
                    {
                        "case_id": cid,
                        "reviewer_1": obj["reviewer_1"],
                        "reviewer_2": obj["reviewer_2"],
                        "adjudication": obj.get("adjudication"),
                    }
                )
                if cid in submissions:
                    errors.append(f"JSONL line {line_no}: duplicate review for '{cid}'.")
                else:
                    submissions[cid] = sub
            except Exception as exc:  # noqa: BLE001
                errors.append(f"JSONL line {line_no}: {exc}")

    return submissions, errors


def _detect_disagreements(sub: CaseReviewSubmission) -> list[str]:
    fields: list[str] = []
    r1, r2 = sub.reviewer_1, sub.reviewer_2
    if r1.decision != r2.decision:
        fields.append("decision")
    for bool_field in (
        "scope_correct",
        "ground_truth_correct",
        "tools_correct",
        "evidence_correct",
        "category_split_ok",
        "duplicate_clearance",
    ):
        if getattr(r1, bool_field) != getattr(r2, bool_field):
            fields.append(bool_field)
    return fields


def validate_reviews_against_cases(
    cases: list[EvaluationCase],
    review_path: Path,
) -> ReviewValidationReport:
    """Verify two independent reviews exist per case and all disagreements are adjudicated."""
    submissions, load_errors = load_review_submissions(review_path)
    errors = list(load_errors)
    unreviewed: list[str] = []
    disagreements: list[dict[str, Any]] = []
    rejected: list[str] = []

    known_case_ids = {c.case_id for c in cases}
    for sub_cid in submissions:
        if sub_cid not in known_case_ids:
            errors.append(f"Review references unknown case_id '{sub_cid}'.")

    for case in cases:
        sub = submissions.get(case.case_id)
        if sub is None:
            unreviewed.append(case.case_id)
            continue

        disagreed_fields = _detect_disagreements(sub)
        r1, r2 = sub.reviewer_1, sub.reviewer_2
        both_approved = (
            r1.decision == "approved"
            and r2.decision == "approved"
            and not disagreed_fields
            and all(
                [
                    r1.scope_correct,
                    r1.ground_truth_correct,
                    r1.tools_correct,
                    r1.evidence_correct,
                    r1.category_split_ok,
                    r1.duplicate_clearance,
                ]
            )
        )

        if not both_approved and sub.adjudication is None:
            disagreements.append(
                {
                    "case_id": case.case_id,
                    "reviewer_1_decision": r1.decision,
                    "reviewer_2_decision": r2.decision,
                    "disagreed_fields": disagreed_fields,
                }
            )
            continue

        if sub.adjudication is not None:
            if sub.adjudication.adjudicator_id.strip().lower() in {
                r1.reviewer_id.strip().lower(),
                r2.reviewer_id.strip().lower(),
            }:
                errors.append(
                    f"Case '{case.case_id}': adjudicator must be independent from reviewer_1 and reviewer_2."
                )
            if sub.adjudication.final_decision == "rejected":
                rejected.append(case.case_id)
        elif not both_approved:
            rejected.append(case.case_id)

    ok = (
        len(errors) == 0
        and len(unreviewed) == 0
        and len(disagreements) == 0
        and len(rejected) == 0
    )
    return ReviewValidationReport(
        ok=ok,
        total_cases=len(cases),
        reviewed_cases=len(submissions),
        unreviewed_cases=unreviewed,
        disagreements_needing_adjudication=disagreements,
        rejected_cases=rejected,
        errors=errors,
    )


def seal_dataset_release(
    *,
    release_version: str,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    review_path: Path,
    release_dir: Path,
) -> dict[str, Any]:
    """Refuse release unless validation, leakage audit, and dual human reviews/adjudications pass."""
    target_manifest = release_dir / release_version / "release_manifest.json"
    if target_manifest.exists():
        raise ValueError(
            f"Release '{release_version}' already exists at {target_manifest}; "
            "refusing to overwrite a sealed release."
        )

    cases, fixtures, val_report = validate_dataset_and_evidence(
        dataset_dir=dataset_dir, fixtures_dir=fixtures_dir
    )
    if not val_report.ok:
        raise ValueError(f"Dataset/evidence validation failed: {val_report.errors}")

    leak_report = audit_dataset_leakage(cases, fixtures, datasets_root=dataset_dir.parent)
    if not leak_report.ok:
        raise ValueError("Leakage audit failed with cross-split or legacy overlap errors.")

    rev_report = validate_reviews_against_cases(cases, review_path)
    if not rev_report.ok:
        raise ValueError(
            f"Cannot seal unreviewed/unadjudicated dataset: reviewed={rev_report.reviewed_cases}/{rev_report.total_cases}, "
            f"unreviewed={len(rev_report.unreviewed_cases)}, disagreements={len(rev_report.disagreements_needing_adjudication)}, "
            f"rejected={len(rev_report.rejected_cases)}, errors={rev_report.errors}"
        )

    target_manifest.parent.mkdir(parents=True, exist_ok=True)
    release_payload = {
        "release_schema_version": RELEASE_SCHEMA_VERSION,
        "release_version": release_version,
        "case_schema_version": EVAL_CASE_SCHEMA_VERSION,
        "sealed_at_utc": datetime.now(timezone.utc).isoformat(),
        "human_reviewed": True,
        "cases_count": val_report.cases_loaded,
        "total_turns": val_report.total_turns,
        "counts_by_split": val_report.counts_by_split,
        "counts_by_category": val_report.counts_by_category,
        "file_hashes": {
            **val_report.file_hashes,
            "reviews_file": sha256_file(review_path),
        },
    }
    target_manifest.write_text(json.dumps(release_payload, indent=2), encoding="utf-8")
    return release_payload
