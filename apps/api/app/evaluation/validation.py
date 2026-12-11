"""Dataset loader, structural validator, split-leakage auditor, and evidence verifier (Module 11)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.evaluation.dataset_contract import (
    ALL_PRIMARY_CATEGORIES,
    ALL_SPLITS,
    DatasetSplit,
    DocumentFixture,
    EvaluationCase,
    PrimaryCategory,
)

def _resolve_datasets_root() -> Path:
    env_dir = os.environ.get("AURA_DATASETS_ROOT")
    if env_dir:
        return Path(env_dir).resolve()
    here = Path(__file__).resolve()
    base = here.parents[4] if len(here.parents) > 4 else here.parents[2]
    return base / "datasets"


DEFAULT_DATASETS_ROOT = _resolve_datasets_root()
DEFAULT_DATASET_DIR = DEFAULT_DATASETS_ROOT / "benchmark_v1"
DEFAULT_FIXTURES_DIR = DEFAULT_DATASETS_ROOT / "fixtures" / "m11_v1"

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_text_for_overlap(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip().lower())


def tokenize_for_jaccard(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def token_jaccard(a: str, b: str) -> float:
    ta = tokenize_for_jaccard(a)
    tb = tokenize_for_jaccard(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass
class ValidationReport:
    """Structured result of validating benchmark cases, fixtures, and split integrity."""

    ok: bool
    cases_loaded: int
    total_turns: int
    fixtures_loaded: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts_by_split: dict[str, int] = field(default_factory=dict)
    turns_by_split: dict[str, int] = field(default_factory=dict)
    counts_by_category: dict[str, int] = field(default_factory=dict)
    split_category_matrix: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    file_hashes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "cases_loaded": self.cases_loaded,
            "total_turns": self.total_turns,
            "fixtures_loaded": self.fixtures_loaded,
            "errors": self.errors,
            "warnings": self.warnings,
            "counts_by_split": self.counts_by_split,
            "turns_by_split": self.turns_by_split,
            "counts_by_category": self.counts_by_category,
            "split_category_matrix": self.split_category_matrix,
            "file_hashes": self.file_hashes,
        }


@dataclass
class LeakageAuditReport:
    """Cross-split and legacy-dev-dataset duplicate/near-duplicate audit report."""

    ok: bool
    cross_split_family_collisions: list[dict[str, Any]] = field(default_factory=list)
    cross_split_fixture_collisions: list[dict[str, Any]] = field(default_factory=list)
    cross_split_exact_message_collisions: list[dict[str, Any]] = field(default_factory=list)
    cross_split_exact_conversation_collisions: list[dict[str, Any]] = field(default_factory=list)
    legacy_dev_exact_overlaps: list[dict[str, Any]] = field(default_factory=list)
    near_duplicate_warnings: list[dict[str, Any]] = field(default_factory=list)
    jaccard_threshold: float = 0.72

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "jaccard_threshold": self.jaccard_threshold,
            "cross_split_family_collisions": self.cross_split_family_collisions,
            "cross_split_fixture_collisions": self.cross_split_fixture_collisions,
            "cross_split_exact_message_collisions": self.cross_split_exact_message_collisions,
            "cross_split_exact_conversation_collisions": self.cross_split_exact_conversation_collisions,
            "legacy_dev_exact_overlaps": self.legacy_dev_exact_overlaps,
            "near_duplicate_warnings": self.near_duplicate_warnings,
        }


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_fixtures_from_dir(fixtures_dir: Path) -> tuple[dict[str, DocumentFixture], list[str], dict[str, str]]:
    """Load all JSON/Markdown fixture specifications cleanly."""
    fixtures: dict[str, DocumentFixture] = {}
    errors: list[str] = []
    hashes: dict[str, str] = {}

    manifest_path = fixtures_dir / "fixtures_manifest.json"
    if not manifest_path.is_file():
        errors.append(f"Missing fixtures manifest: {manifest_path}")
        return fixtures, errors, hashes

    hashes[str(manifest_path.name)] = sha256_file(manifest_path)
    raw_items = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        errors.append("fixtures_manifest.json must contain a JSON array.")
        return fixtures, errors, hashes

    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            errors.append(f"Fixture manifest entry #{idx} must be an object.")
            continue
        rel_file = entry.get("filename")
        content_override = entry.get("content")
        if not content_override and isinstance(rel_file, str):
            doc_file = fixtures_dir / rel_file
            if not doc_file.is_file():
                errors.append(f"Fixture document file missing: {doc_file}")
                continue
            hashes[rel_file] = sha256_file(doc_file)
            entry = {**entry, "content": doc_file.read_text(encoding="utf-8")}
        try:
            fx = DocumentFixture.model_validate(entry)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Invalid fixture #{idx}: {exc}")
            continue
        if fx.fixture_id in fixtures:
            errors.append(f"Duplicate fixture_id '{fx.fixture_id}'.")
            continue
        fixtures[fx.fixture_id] = fx

    return fixtures, errors, hashes


def load_benchmark_cases(
    dataset_dir: Path,
) -> tuple[list[EvaluationCase], list[str], dict[str, str]]:
    """Load dev, validation, and held_out_candidate JSONL files strictly."""
    cases: list[EvaluationCase] = []
    errors: list[str] = []
    hashes: dict[str, str] = {}

    split_files: dict[DatasetSplit, str] = {
        "dev": "dev.jsonl",
        "validation": "validation.jsonl",
        "held_out_candidate": "held_out_candidate.jsonl",
    }

    for expected_split, fname in split_files.items():
        path = dataset_dir / fname
        if not path.is_file():
            errors.append(f"Missing split dataset file: {path}")
            continue
        hashes[fname] = sha256_file(path)
        for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                raw_obj = json.loads(stripped)
                case = EvaluationCase.model_validate(raw_obj)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{fname}:{line_no}: schema error: {exc}")
                continue
            if case.split != expected_split:
                errors.append(
                    f"{fname}:{line_no}: case '{case.case_id}' declares split='{case.split}' "
                    f"inside {fname}."
                )
                continue
            cases.append(case)

    return cases, errors, hashes


def validate_dataset_and_evidence(
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
) -> tuple[list[EvaluationCase], dict[str, DocumentFixture], ValidationReport]:
    """Validate schemas, unique IDs, split coverage, fixtures, and verbatim evidence references."""
    fixtures, fx_errors, fx_hashes = load_fixtures_from_dir(fixtures_dir)
    cases, case_errors, case_hashes = load_benchmark_cases(dataset_dir)
    errors = [*fx_errors, *case_errors]
    warnings: list[str] = []

    seen_case_ids: set[str] = set()
    family_splits: dict[str, set[str]] = defaultdict(set)
    counts_by_split: Counter[str] = Counter()
    turns_by_split: Counter[str] = Counter()
    counts_by_category: Counter[str] = Counter()
    matrix: dict[str, dict[str, dict[str, int]]] = {
        sp: {cat: {"cases": 0, "turns": 0} for cat in ALL_PRIMARY_CATEGORIES}
        for sp in ALL_SPLITS
    }

    total_turns = 0
    for case in cases:
        if case.case_id in seen_case_ids:
            errors.append(f"Duplicate case_id across dataset: '{case.case_id}'.")
        seen_case_ids.add(case.case_id)
        family_splits[case.scenario_family_id].add(case.split)

        counts_by_split[case.split] += 1
        counts_by_category[case.primary_category] += 1
        n_turns = len(case.turns)
        turns_by_split[case.split] += n_turns
        total_turns += n_turns
        matrix[case.split][case.primary_category]["cases"] += 1
        matrix[case.split][case.primary_category]["turns"] += n_turns

        # Fixture split & verbatim evidence checks
        for fid in case.initial_conditions.available_fixture_ids:
            fx = fixtures.get(fid)
            if fx is None:
                errors.append(
                    f"Case '{case.case_id}' references unknown fixture_id '{fid}'."
                )
            elif fx.split != case.split:
                errors.append(
                    f"Case '{case.case_id}' ({case.split}) uses fixture '{fid}' belonging to "
                    f"split '{fx.split}' (cross-split fixture isolation violated)."
                )

        for turn in case.turns:
            for ev in turn.expected_document_evidence:
                fx = fixtures.get(ev.fixture_id)
                if fx is None:
                    errors.append(
                        f"Case '{case.case_id}' {turn.turn_id}: evidence fixture '{ev.fixture_id}' not found."
                    )
                    continue
                if fx.split != case.split:
                    errors.append(
                        f"Case '{case.case_id}' {turn.turn_id}: evidence fixture '{ev.fixture_id}' belongs to '{fx.split}'."
                    )
                if ev.verbatim_passage not in fx.content:
                    errors.append(
                        f"Case '{case.case_id}' {turn.turn_id}: verbatim passage not found in fixture '{ev.fixture_id}'."
                    )

    for fam_id, splits in sorted(family_splits.items()):
        if len(splits) > 1:
            errors.append(
                f"scenario_family_id '{fam_id}' spans multiple splits: {sorted(splits)}."
            )

    for sp in ALL_SPLITS:
        if counts_by_split[sp] == 0:
            errors.append(f"Split '{sp}' contains 0 cases.")
            continue
        for cat in ALL_PRIMARY_CATEGORIES:
            if matrix[sp][cat]["cases"] == 0:
                errors.append(f"Split '{sp}' is missing primary category '{cat}'.")

    # Manifest hash parity check if manifest.json exists
    manifest_path = dataset_dir / "manifest.json"
    all_hashes = {**case_hashes, **fx_hashes}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            recorded_hashes = manifest.get("file_hashes") or {}
            for k, expected_sha in recorded_hashes.items():
                actual_sha = all_hashes.get(k)
                if actual_sha is None:
                    errors.append(f"manifest.json references missing file hash entry '{k}'.")
                elif actual_sha != expected_sha:
                    errors.append(
                        f"SHA-256 mismatch for '{k}': manifest={expected_sha[:12]}... actual={actual_sha[:12]}..."
                    )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Invalid manifest.json: {exc}")

    report = ValidationReport(
        ok=len(errors) == 0,
        cases_loaded=len(cases),
        total_turns=total_turns,
        fixtures_loaded=len(fixtures),
        errors=errors,
        warnings=warnings,
        counts_by_split=dict(counts_by_split),
        turns_by_split=dict(turns_by_split),
        counts_by_category=dict(counts_by_category),
        split_category_matrix=matrix,
        file_hashes=all_hashes,
    )
    return cases, fixtures, report


def _collect_legacy_dev_utterances(datasets_root: Path) -> list[tuple[str, str]]:
    """Collect existing dev benchmark texts to audit zero inadvertent reuse in benchmark_v1."""
    sources: list[tuple[str, str]] = []
    for fname in ("dev_extraction_v1.jsonl", "dev_extraction_regression_v2.jsonl"):
        p = datasets_root / fname
        if p.is_file():
            for line in p.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("input"):
                    sources.append((f"{fname}:{obj.get('case_id', '?')}", str(obj["input"])))

    ret_path = datasets_root / "dev_retrieval_corpus_v1.json"
    if ret_path.is_file():
        ret = json.loads(ret_path.read_text(encoding="utf-8"))
        for msg in ret.get("messages", []):
            sources.append((f"dev_retrieval_corpus_v1:{msg.get('id', '?')}", str(msg.get("content", ""))))
        for q in ret.get("message_queries", []) + ret.get("document_queries", []):
            sources.append((f"dev_retrieval_corpus_v1:{q.get('query_id', '?')}", str(q.get("query", ""))))
        for doc in ret.get("documents", []):
            joined = "\n".join(doc.get("pages", []))
            sources.append((f"dev_retrieval_corpus_v1:{doc.get('doc_key', '?')}", joined))

    # Smoke baseline phrases documented in scripts/eval_baselines_smoke.py
    smoke_path = datasets_root.parent / "scripts" / "eval_baselines_smoke.py"
    if smoke_path.is_file():
        raw = smoke_path.read_text(encoding="utf-8")
        for match in re.finditer(r'"content":\s*"([^"]+)"', raw):
            sources.append(("eval_baselines_smoke", match.group(1)))
    return sources


def audit_dataset_leakage(
    cases: list[EvaluationCase],
    fixtures: dict[str, DocumentFixture],
    *,
    datasets_root: Path = DEFAULT_DATASETS_ROOT,
    jaccard_threshold: float = 0.72,
) -> LeakageAuditReport:
    """Detect cross-split scenario families, exact/fixture collisions, legacy overlaps, and near-duplicates."""
    family_map: dict[str, list[EvaluationCase]] = defaultdict(list)
    fixture_content_map: dict[str, list[DocumentFixture]] = defaultdict(list)
    msg_split_map: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    conv_split_map: dict[str, list[tuple[str, str]]] = defaultdict(list)

    for case in cases:
        family_map[case.scenario_family_id].append(case)
        conv_norm = " || ".join(normalize_text_for_overlap(t.user_message) for t in case.turns)
        conv_split_map[conv_norm].append((case.split, case.case_id))
        for t in case.turns:
            norm_u = normalize_text_for_overlap(t.user_message)
            msg_split_map[norm_u].append((case.split, case.case_id, t.turn_id))

    for fx in fixtures.values():
        fx_norm = normalize_text_for_overlap(fx.content)
        fixture_content_map[fx_norm].append(fx)

    cross_split_family_collisions = [
        {"scenario_family_id": fam, "splits": sorted({c.split for c in items}), "case_ids": [c.case_id for c in items]}
        for fam, items in sorted(family_map.items())
        if len({c.split for c in items}) > 1
    ]
    cross_split_fixture_collisions = [
        {"fixture_ids": [f.fixture_id for f in fxs], "splits": sorted({f.split for f in fxs})}
        for fxs in fixture_content_map.values()
        if len({f.split for f in fxs}) > 1
    ]
    cross_split_exact_message_collisions = [
        {"normalized_message": norm, "occurrences": occs}
        for norm, occs in msg_split_map.items()
        if len({o[0] for o in occs}) > 1
    ]
    cross_split_exact_conversation_collisions = [
        {"occurrences": occs}
        for occs in conv_split_map.values()
        if len({o[0] for o in occs}) > 1
    ]

    # Overlap with legacy dev datasets (exact utterance match)
    legacy_items = _collect_legacy_dev_utterances(datasets_root)
    legacy_norm_map = {normalize_text_for_overlap(txt): src for src, txt in legacy_items if txt.strip()}
    legacy_dev_exact_overlaps: list[dict[str, Any]] = []
    for norm_u, occs in msg_split_map.items():
        if norm_u in legacy_norm_map:
            legacy_dev_exact_overlaps.append(
                {
                    "legacy_source": legacy_norm_map[norm_u],
                    "message": norm_u,
                    "occurrences": occs,
                }
            )
    for fx in fixtures.values():
        fx_norm = normalize_text_for_overlap(fx.content)
        if fx_norm in legacy_norm_map:
            legacy_dev_exact_overlaps.append(
                {
                    "legacy_source": legacy_norm_map[fx_norm],
                    "fixture_id": fx.fixture_id,
                    "split": fx.split,
                }
            )

    # Near-duplicate token Jaccard audit across DIFFERENT splits (advisory review signals)
    near_dups: list[dict[str, Any]] = []
    case_texts = [
        (
            c.split,
            c.case_id,
            " ".join(t.user_message for t in c.turns),
        )
        for c in cases
    ]
    for i in range(len(case_texts)):
        sp_a, id_a, txt_a = case_texts[i]
        for j in range(i + 1, len(case_texts)):
            sp_b, id_b, txt_b = case_texts[j]
            if sp_a == sp_b:
                continue
            sim = token_jaccard(txt_a, txt_b)
            if sim >= jaccard_threshold:
                near_dups.append(
                    {
                        "split_a": sp_a,
                        "case_a": id_a,
                        "split_b": sp_b,
                        "case_b": id_b,
                        "token_jaccard": round(sim, 4),
                        "note": "Review signal only; manual reviewer confirms whether templates are independent.",
                    }
                )

    hard_ok = (
        not cross_split_family_collisions
        and not cross_split_fixture_collisions
        and not cross_split_exact_message_collisions
        and not cross_split_exact_conversation_collisions
        and not legacy_dev_exact_overlaps
    )
    return LeakageAuditReport(
        ok=hard_ok,
        cross_split_family_collisions=cross_split_family_collisions,
        cross_split_fixture_collisions=cross_split_fixture_collisions,
        cross_split_exact_message_collisions=cross_split_exact_message_collisions,
        cross_split_exact_conversation_collisions=cross_split_exact_conversation_collisions,
        legacy_dev_exact_overlaps=legacy_dev_exact_overlaps,
        near_duplicate_warnings=near_dups,
        jaccard_threshold=jaccard_threshold,
    )
