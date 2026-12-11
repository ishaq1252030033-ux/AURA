"""Documented CLI for AURA Module 11 dataset validation, leakage audits, review checks, and release sealing."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.evaluation.review import (
    export_review_templates,
    seal_dataset_release,
    validate_reviews_against_cases,
)
from app.evaluation.validation import (
    DEFAULT_DATASET_DIR,
    DEFAULT_DATASETS_ROOT,
    DEFAULT_FIXTURES_DIR,
    audit_dataset_leakage,
    load_benchmark_cases,
    validate_dataset_and_evidence,
)

DEFAULT_REVIEWS_DIR = DEFAULT_DATASETS_ROOT / "reviews"
DEFAULT_RELEASES_DIR = DEFAULT_DATASETS_ROOT / "releases"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation",
        description="AURA Module 11 Research Dataset, Leakage Audit, Evidence & Review CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("validate", "summary", "validate-evidence"):
        p = sub.add_parser(cmd_name)
        p.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
        p.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)

    p_leak = sub.add_parser("leakage-audit")
    p_leak.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    p_leak.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    p_leak.add_argument("--datasets-root", type=Path, default=DEFAULT_DATASETS_ROOT)
    p_leak.add_argument("--threshold", type=float, default=0.72)

    p_exp = sub.add_parser("export-review-template")
    p_exp.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    p_exp.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    p_exp.add_argument(
        "--out-csv", type=Path, default=DEFAULT_REVIEWS_DIR / "m11_v1_review_template.csv"
    )
    p_exp.add_argument(
        "--out-jsonl", type=Path, default=DEFAULT_REVIEWS_DIR / "m11_v1_review_template.jsonl"
    )

    p_rev = sub.add_parser("validate-reviews")
    p_rev.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    p_rev.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    p_rev.add_argument(
        "--reviews", type=Path, default=DEFAULT_REVIEWS_DIR / "m11_v1_review_template.jsonl"
    )

    p_seal = sub.add_parser("seal-release")
    p_seal.add_argument("--release-version", required=True)
    p_seal.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    p_seal.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    p_seal.add_argument(
        "--reviews", type=Path, default=DEFAULT_REVIEWS_DIR / "m11_v1_review_template.jsonl"
    )
    p_seal.add_argument("--releases-dir", type=Path, default=DEFAULT_RELEASES_DIR)

    p_exp_run = sub.add_parser("run-experiment")
    p_exp_run.add_argument("--owner-username", required=True)
    p_exp_run.add_argument("--name", required=True)
    p_exp_run.add_argument("--mode", choices=["development_smoke", "validation", "research"], default="development_smoke")
    p_exp_run.add_argument("--split", choices=["dev", "validation", "held_out_candidate"], default="dev")
    p_exp_run.add_argument("--systems", nargs="+", default=["aura", "s1", "s2", "s3", "s4"])
    p_exp_run.add_argument("--case-ids", nargs="*", default=None)
    p_exp_run.add_argument("--max-cases", type=int, default=None)
    p_exp_run.add_argument("--repetitions", type=int, default=1)
    p_exp_run.add_argument("--seed", type=int, default=42)
    p_exp_run.add_argument("--model-name", default=None)
    p_exp_run.add_argument("--release-version", default=None)
    p_exp_run.add_argument("--no-warmup", action="store_true")
    p_exp_run.add_argument("--execute-inline", action="store_true")
    p_exp_run.add_argument("--out-export", type=Path, default=None)

    p_exp_stat = sub.add_parser("experiment-status")
    p_exp_stat.add_argument("--owner-username", required=True)
    p_exp_stat.add_argument("--experiment-id", required=True)

    p_exp_cancel = sub.add_parser("cancel-experiment")
    p_exp_cancel.add_argument("--owner-username", required=True)
    p_exp_cancel.add_argument("--experiment-id", required=True)

    p_exp_res = sub.add_parser("resume-experiment")
    p_exp_res.add_argument("--owner-username", required=True)
    p_exp_res.add_argument("--experiment-id", required=True)
    p_exp_res.add_argument("--execute-inline", action="store_true")

    p_exp_export = sub.add_parser("export-experiment")
    p_exp_export.add_argument("--owner-username", required=True)
    p_exp_export.add_argument("--experiment-id", required=True)
    p_exp_export.add_argument("--out", type=Path, default=None)

    p_ar_packet = sub.add_parser("export-answer-review-packet")
    p_ar_packet.add_argument("--owner-username", required=True)
    p_ar_packet.add_argument("--experiment-id", required=True)
    p_ar_packet.add_argument("--out-packet", type=Path, default=None)
    p_ar_packet.add_argument("--out-csv", type=Path, default=None)
    p_ar_packet.add_argument("--include-owner-mapping", action="store_true")
    p_ar_packet.add_argument("--role", choices=["reviewer", "adjudicator"], default="reviewer")

    p_ar_imp = sub.add_parser("import-answer-reviews")
    p_ar_imp.add_argument("--owner-username", required=True)
    p_ar_imp.add_argument("--experiment-id", required=True)
    p_ar_imp.add_argument("--file", type=Path, required=True)
    p_ar_imp.add_argument("--allow-synthetic-test", action="store_true")

    p_ar_stat = sub.add_parser("answer-review-status")
    p_ar_stat.add_argument("--owner-username", required=True)
    p_ar_stat.add_argument("--experiment-id", required=True)

    args = parser.parse_args(argv)

    if args.command == "validate":
        _, _, rep = validate_dataset_and_evidence(
            dataset_dir=args.dataset_dir, fixtures_dir=args.fixtures_dir
        )
        print(json.dumps(rep.to_dict(), indent=2))
        return 0 if rep.ok else 1

    if args.command == "summary":
        _, _, rep = validate_dataset_and_evidence(
            dataset_dir=args.dataset_dir, fixtures_dir=args.fixtures_dir
        )
        print(
            json.dumps(
                {
                    "ok": rep.ok,
                    "cases_loaded": rep.cases_loaded,
                    "total_turns": rep.total_turns,
                    "fixtures_loaded": rep.fixtures_loaded,
                    "counts_by_split": rep.counts_by_split,
                    "turns_by_split": rep.turns_by_split,
                    "counts_by_category": rep.counts_by_category,
                    "split_category_matrix": rep.split_category_matrix,
                    "file_hashes": rep.file_hashes,
                    "errors": rep.errors,
                },
                indent=2,
            )
        )
        return 0 if rep.ok else 1

    if args.command == "validate-evidence":
        cases, fixtures, rep = validate_dataset_and_evidence(
            dataset_dir=args.dataset_dir, fixtures_dir=args.fixtures_dir
        )
        evidence_checks = sum(len(t.expected_document_evidence) for c in cases for t in c.turns)
        memory_refs = sum(len(t.relevant_memory_turn_ids) for c in cases for t in c.turns)
        unanswerable = sum(1 for c in cases for t in c.turns if t.answerability == "unanswerable")
        print(
            json.dumps(
                {
                    "ok": rep.ok,
                    "fixtures_loaded": len(fixtures),
                    "document_evidence_passages_checked": evidence_checks,
                    "memory_turn_references_checked": memory_refs,
                    "unanswerable_turns_checked": unanswerable,
                    "errors": rep.errors,
                },
                indent=2,
            )
        )
        return 0 if rep.ok else 1

    if args.command == "leakage-audit":
        cases, fixtures, rep = validate_dataset_and_evidence(
            dataset_dir=args.dataset_dir, fixtures_dir=args.fixtures_dir
        )
        if not rep.ok:
            print(json.dumps({"ok": False, "validation_errors": rep.errors}, indent=2))
            return 1
        leak = audit_dataset_leakage(
            cases,
            fixtures,
            datasets_root=args.datasets_root,
            jaccard_threshold=args.threshold,
        )
        print(json.dumps(leak.to_dict(), indent=2))
        return 0 if leak.ok else 1

    if args.command == "export-review-template":
        count = export_review_templates(
            dataset_dir=args.dataset_dir,
            fixtures_dir=args.fixtures_dir,
            out_csv=args.out_csv,
            out_jsonl=args.out_jsonl,
        )
        print(
            json.dumps(
                {
                    "exported_cases": count,
                    "csv": str(args.out_csv),
                    "jsonl": str(args.out_jsonl),
                },
                indent=2,
            )
        )
        return 0

    if args.command == "validate-reviews":
        cases, _, rep = validate_dataset_and_evidence(
            dataset_dir=args.dataset_dir, fixtures_dir=args.fixtures_dir
        )
        if not rep.ok:
            print(json.dumps({"ok": False, "validation_errors": rep.errors}, indent=2))
            return 1
        rev = validate_reviews_against_cases(cases, args.reviews)
        print(json.dumps(rev.to_dict(), indent=2))
        return 0 if rev.ok else 1

    if args.command == "seal-release":
        try:
            payload = seal_dataset_release(
                release_version=args.release_version,
                dataset_dir=args.dataset_dir,
                fixtures_dir=args.fixtures_dir,
                review_path=args.reviews,
                release_dir=args.releases_dir,
            )
            print(json.dumps(payload, indent=2))
            return 0
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
            return 1

    if args.command in (
        "run-experiment",
        "experiment-status",
        "cancel-experiment",
        "resume-experiment",
        "export-experiment",
        "export-answer-review-packet",
        "import-answer-reviews",
        "answer-review-status",
    ):
        import asyncio
        import uuid
        from sqlalchemy import func, select
        from sqlalchemy.orm import sessionmaker
        from app.core.config import get_settings
        from app.db.models import Experiment, User
        from app.db.session import create_db_engine
        from app.evaluation.runner import (
            cancel_experiment,
            create_experiment,
            execute_next_experiment_step,
            export_experiment_report,
            resume_experiment,
            start_experiment,
        )
        from app.models.coordinator import PostgresInferenceCoordinator
        from app.models.ollama_adapter import OllamaAdapter

        settings = get_settings()
        engine = create_db_engine(settings)
        sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

        def _find_owner(db) -> User:
            u = db.execute(
                select(User).where(
                    func.lower(User.username) == args.owner_username.strip().lower(),
                    User.is_active.is_(True),
                    User.is_evaluation_principal.is_(False),
                )
            ).scalar_one_or_none()
            if u is None:
                raise SystemExit(f"Owner account '{args.owner_username}' not found.")
            return u

        try:
            if args.command == "run-experiment":
                with sf() as db:
                    owner = _find_owner(db)
                    exp, _ = create_experiment(
                        db,
                        owner_user=owner,
                        name=args.name,
                        mode=args.mode,
                        split=args.split,
                        systems=args.systems,
                        repetitions=args.repetitions,
                        execution_seed=args.seed,
                        case_ids=args.case_ids or None,
                        max_cases=args.max_cases,
                        model_name=args.model_name,
                        dataset_release_version=args.release_version,
                        warmup_enabled=not args.no_warmup,
                        settings=settings,
                    )
                    exp = start_experiment(
                        db, owner_user_id=owner.id, experiment_id=exp.id, settings=settings
                    )
                    exp_id = exp.id
                    owner_id = owner.id

                if args.execute_inline:
                    async def _drain() -> None:
                        coord = PostgresInferenceCoordinator(engine_provider=lambda: engine)
                        adapter = OllamaAdapter(settings=settings, coordinator=coord)
                        try:
                            resolved_digest = await adapter.resolve_model_digest(
                                args.model_name or settings.ollama_active_model,
                                settings=settings,
                            )
                            with sf() as udb:
                                er = udb.get(Experiment, exp_id)
                                if er is not None and resolved_digest:
                                    er.model_digest = resolved_digest
                                    if er.manifest_json is not None:
                                        er.manifest_json = {**er.manifest_json, "model_digest": resolved_digest}
                                    udb.commit()
                        except Exception:
                            pass
                        try:
                            while True:
                                step = await execute_next_experiment_step(
                                    sf,
                                    experiment_id=exp_id,
                                    owner_user_id=owner_id,
                                    settings=settings,
                                    adapter=adapter,
                                )
                                if not step.get("more_pending"):
                                    break
                        finally:
                            await adapter.aclose()

                    asyncio.run(_drain())

                with sf() as db:
                    report = export_experiment_report(db, owner_user_id=owner_id, experiment_id=exp_id)
                    if args.out_export is not None:
                        args.out_export.parent.mkdir(parents=True, exist_ok=True)
                        args.out_export.write_text(json.dumps(report, indent=2), encoding="utf-8")
                    print(
                        json.dumps(
                            {
                                "experiment": report["experiment"],
                                "summary": report["summary"],
                            },
                            indent=2,
                        )
                    )
                return 0

            with sf() as db:
                owner = _find_owner(db)
                exp_uuid = uuid.UUID(args.experiment_id)
                if args.command == "experiment-status":
                    exp = db.execute(
                        select(Experiment).where(Experiment.id == exp_uuid, Experiment.user_id == owner.id)
                    ).scalar_one_or_none()
                    if exp is None:
                        return 1
                    print(json.dumps({"id": str(exp.id), "status": exp.status, "summary": exp.summary_json}, indent=2))
                    return 0
                if args.command == "cancel-experiment":
                    exp = cancel_experiment(db, owner_user_id=owner.id, experiment_id=exp_uuid)
                    print(json.dumps({"id": str(exp.id), "status": exp.status, "summary": exp.summary_json}, indent=2))
                    return 0
                if args.command == "resume-experiment":
                    exp = resume_experiment(db, owner_user_id=owner.id, experiment_id=exp_uuid, settings=settings)
                    if args.execute_inline:
                        async def _drain_resume() -> None:
                            coord = PostgresInferenceCoordinator(engine_provider=lambda: engine)
                            adapter = OllamaAdapter(settings=settings, coordinator=coord)
                            try:
                                while True:
                                    step = await execute_next_experiment_step(
                                        sf,
                                        experiment_id=exp.id,
                                        owner_user_id=owner.id,
                                        settings=settings,
                                        adapter=adapter,
                                    )
                                    if not step.get("more_pending"):
                                        break
                            finally:
                                await adapter.aclose()

                        asyncio.run(_drain_resume())
                    exp_ref = db.get(Experiment, exp.id)
                    print(json.dumps({"id": str(exp.id), "status": exp_ref.status if exp_ref else exp.status}, indent=2))
                    return 0
                if args.command == "export-experiment":
                    report = export_experiment_report(db, owner_user_id=owner.id, experiment_id=exp_uuid)
                    text_out = json.dumps(report, indent=2)
                    if args.out is not None:
                        args.out.parent.mkdir(parents=True, exist_ok=True)
                        args.out.write_text(text_out, encoding="utf-8")
                    else:
                        print(text_out)
                    return 0
                if args.command == "export-answer-review-packet":
                    from app.evaluation.answer_review import (
                        build_answer_review_packet,
                        render_blank_reviewer_csv,
                    )
                    from app.evaluation.manifest import CANDIDATE_DATASET_VERSION

                    exp = db.execute(
                        select(Experiment).where(Experiment.id == exp_uuid, Experiment.user_id == owner.id)
                    ).scalar_one_or_none()
                    if exp is None:
                        print(json.dumps({"ok": False, "error": "Experiment not found."}), file=sys.stderr)
                        return 1
                    ver = exp.dataset_release_version or exp.dataset_version
                    ds_dir = DEFAULT_DATASET_DIR
                    if ver != CANDIDATE_DATASET_VERSION:
                        rel_dir = DEFAULT_DATASETS_ROOT / "releases" / ver / "dataset"
                        if rel_dir.is_dir():
                            ds_dir = rel_dir
                    all_cases, _, _ = load_benchmark_cases(ds_dir)
                    selected_cases = [
                        c for c in all_cases if c.case_id in set((exp.manifest_json or {}).get("selected_case_ids") or [])
                    ]
                    packet = build_answer_review_packet(
                        db,
                        exp=exp,
                        owner_user_id=owner.id,
                        selected_cases=selected_cases,
                        include_owner_mapping=bool(args.include_owner_mapping),
                    )
                    if args.out_csv is not None:
                        args.out_csv.parent.mkdir(parents=True, exist_ok=True)
                        args.out_csv.write_text(
                            render_blank_reviewer_csv(packet, role=args.role),
                            encoding="utf-8",
                        )
                    packet_text = json.dumps(packet, indent=2)
                    if args.out_packet is not None:
                        args.out_packet.parent.mkdir(parents=True, exist_ok=True)
                        args.out_packet.write_text(packet_text, encoding="utf-8")
                    else:
                        print(packet_text)
                    return 0
                if args.command == "import-answer-reviews":
                    from app.evaluation.answer_review import (
                        import_answer_reviews,
                        parse_answer_review_upload,
                    )

                    exp = db.execute(
                        select(Experiment).where(Experiment.id == exp_uuid, Experiment.user_id == owner.id)
                    ).scalar_one_or_none()
                    if exp is None:
                        print(json.dumps({"ok": False, "error": "Experiment not found."}), file=sys.stderr)
                        return 1
                    raw_bytes = args.file.read_bytes()
                    rows = parse_answer_review_upload(raw_bytes, filename=args.file.name)
                    res = import_answer_reviews(
                        db,
                        exp=exp,
                        owner_user_id=owner.id,
                        raw_items=rows,
                        allow_synthetic_test=bool(args.allow_synthetic_test),
                    )
                    print(json.dumps(res, indent=2))
                    return 0
                if args.command == "answer-review-status":
                    from app.evaluation.answer_review import summarize_experiment_human_reviews

                    exp = db.execute(
                        select(Experiment).where(Experiment.id == exp_uuid, Experiment.user_id == owner.id)
                    ).scalar_one_or_none()
                    if exp is None:
                        print(json.dumps({"ok": False, "error": "Experiment not found."}), file=sys.stderr)
                        return 1
                    summary = summarize_experiment_human_reviews(db, exp=exp)
                    print(json.dumps(summary, indent=2))
                    return 0
        finally:
            engine.dispose()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
