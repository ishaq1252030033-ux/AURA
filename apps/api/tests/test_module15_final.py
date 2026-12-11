"""Module 15 verification tests: AURA ablations, blinded answer-review workflow, and cleanup."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import CaseRun, EvaluationLabel, Experiment, ModelCall, StateEvent, StateItem, User
from app.evaluation.ablations import ABLATION_SPEC_VERSION, ABLATION_VARIANTS
from app.evaluation.answer_review import ANSWER_REVIEW_RUBRIC_VERSION, sanitize_csv_cell
from app.evaluation.cli import main as eval_cli_main
from app.evaluation.isolation import build_eval_principal_username
from app.evaluation.manifest import CANDIDATE_DATASET_VERSION
from app.retrieval.embeddings import SentenceTransformerEmbeddingService
from app.services.account_controls import delete_account_permanently
from app.services.state_manager import (
    StateUpdateCandidate,
    apply_state_update_batch,
    forget_preference,
    resolve_effective_state,
)
from app.worker.document_worker import claim_next_job, execute_claimed_job
from tests.test_module12_experiment_runner import CapturingEvalAdapter, _register_and_client


def _drain_worker_jobs(
    db_session_factory: sessionmaker[Session],
    *,
    adapter: CapturingEvalAdapter,
    settings: Settings,
    max_steps: int = 80,
) -> int:
    embedder = SentenceTransformerEmbeddingService(settings=settings)
    processed = 0
    for _ in range(max_steps):
        with db_session_factory() as db:
            claim = claim_next_job(db, worker_id="m15-test-worker", settings=settings)
        if claim is None:
            break
        out = execute_claimed_job(
            db_session_factory,
            claim=claim,
            settings=settings,
            embedding_service=embedder,
            adapter_override=adapter,
        )
        assert out.processed is True
        assert out.outcome != "failed", out.detail
        processed += 1
    return processed


def test_module15_ablation_variants_real_runner_and_isolation(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Verify all three AURA ablations execute, isolate state/memory, and differ only on intended axis."""
    adapter = CapturingEvalAdapter()
    client, csrf, owner_id_str = _register_and_client(
        db_session_factory, adapter=adapter, username="m15_ablation_owner"
    )
    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "m15_uploads"),
    )

    # 1. Dataset catalog exposes explicit ablation specs
    cat = client.get("/api/evaluation/datasets").json()
    ablation_ids = [item["system_type"] for item in cat["ablation_variants"]]
    assert ablation_ids == list(ABLATION_VARIANTS)

    # 2. Verify username helper stays <=64 chars and unique for long ablation names
    u1 = build_eval_principal_username(
        experiment_id=uuid.uuid4(),
        case_id="very_long_case_identifier_for_testing_ablation_bounds",
        system_type="aura_no_conflict_resolution",
        repetition=1,
    )
    assert len(u1) <= 64
    assert u1.startswith("__eval_")

    # 3. Create dev smoke experiment covering aura + all 3 ablations on dev_state_006 (explicit override + reversion)
    create_res = client.post(
        "/api/evaluation/experiments",
        json={
            "name": "M15 Ablation Parity Check",
            "mode": "development_smoke",
            "split": "dev",
            "systems": [
                "aura",
                "aura_no_update",
                "aura_no_conflict_resolution",
                "aura_no_state_planning",
            ],
            "case_ids": ["dev_stable_001"],
            "repetitions": 1,
            "execution_seed": 7,
            "warmup_enabled": False,
            "start_immediately": True,
        },
        headers={**csrf, "Idempotency-Key": "m15-ablation-exp-1"},
    )
    assert create_res.status_code == 201, create_res.text
    exp = create_res.json()
    exp_id = exp["id"]
    assert exp["manifest"]["ablation_config"]["ablation_spec_version"] == ABLATION_SPEC_VERSION
    assert set(exp["manifest"]["ablation_config"]["variants"].keys()) == set(ABLATION_VARIANTS)

    processed = _drain_worker_jobs(db_session_factory, adapter=adapter, settings=settings, max_steps=120)
    assert processed > 0

    detail = client.get(f"/api/evaluation/experiments/{exp_id}").json()
    assert detail["status"] == "completed"
    per_sys = detail["summary"]["per_system"]
    for sys_k in (
        "aura",
        "aura_no_update",
        "aura_no_conflict_resolution",
        "aura_no_state_planning",
    ):
        assert per_sys[sys_k]["coverage"]["completed_turns"] == per_sys[sys_k]["coverage"]["scheduled_turns"]
        # Ablations retain structured state metric applicability (not N/A)
        sm = per_sys[sys_k]["metrics"]["state_metrics"]["state_field_value_scope_accuracy"]
        assert sm["applicable"] is True

    # Inspect CaseRuns & ModelCalls per ablation axis
    with db_session_factory() as db:
        exp_uuid = uuid.UUID(exp_id)
        for sys_k in ("aura_no_update", "aura_no_conflict_resolution", "aura_no_state_planning"):
            cruns = list(
                db.execute(
                    select(CaseRun).where(
                        CaseRun.experiment_id == exp_uuid,
                        CaseRun.system_type == sys_k,
                    )
                ).scalars()
            )
            assert cruns
            run_ids = [cr.run_id for cr in cruns if cr.run_id is not None]
            calls = list(
                db.execute(select(ModelCall).where(ModelCall.run_id.in_(run_ids))).scalars()
            )
            purposes = {c.purpose for c in calls}
            if sys_k == "aura_no_update":
                # Zero extraction calls for aura_no_update; answer/planning run cleanly
                assert "extraction" not in purposes
                assert "extract" not in purposes
                # No user-message-derived state events created beyond seeded initial setup
                principal_ids = {cr.eval_principal_user_id for cr in cruns if cr.eval_principal_user_id}
                assert len(principal_ids) == 1
                pid = next(iter(principal_ids))
                msg_events = list(
                    db.execute(
                        select(StateEvent).where(
                            StateEvent.user_id == pid,
                            StateEvent.reason_code == "extracted_update",
                        )
                    ).scalars()
                )
                assert msg_events == []
            else:
                # Both conflict_resolution ablation & no_state_planning ablation still run planning/answering
                assert any(p in purposes for p in ("answer", "respond"))

    # Verify aura_no_state_planning omitted saved state from at least one planner prompt while preserving it in responder prompt
    plan_prompts = adapter.seen_by_purpose.get("planning", []) + adapter.seen_by_purpose.get("plan", [])
    answer_prompts = adapter.seen_by_purpose.get("answer", []) + adapter.seen_by_purpose.get("respond", [])
    assert len(plan_prompts) >= 1 and len(answer_prompts) >= 1
    # aura gets saved effective_preferences in plan prompt; aura_no_state_planning gets empty effective_preferences: {}
    assert any("concise" in p and "code_first" in p for p in plan_prompts)
    assert any('"effective_preferences": {}' in p for p in plan_prompts)
    assert any("concise" in p.lower() and "code_first" in p.lower() for p in answer_prompts)

    # 3b. Manifest drift check catches altered ablation_config before resume
    with db_session_factory() as db:
        import pytest
        from app.core.errors import ApiError
        from app.evaluation.manifest import verify_manifest_for_resume

        erow = db.get(Experiment, uuid.UUID(exp_id))
        assert erow is not None
        tampered_manifest = dict(erow.manifest_json or {})
        tampered_manifest["ablation_config"] = {"tampered": True}
        with pytest.raises(ApiError) as exc_info:
            verify_manifest_for_resume(
                manifest=tampered_manifest,
                settings=settings,
                current_model_digest="sha256:eval-test-digest-v1",
            )
        assert "ablation_config" in exc_info.value.message or "ablation_config" in str(
            exc_info.value.details
        )

    # 4. Deterministic state-manager unit check for flat_last_write_wins + forgetting barrier preservation
    with db_session_factory() as db:
        from app.db.models import Conversation, Message

        owner_uuid = owner_id_str if isinstance(owner_id_str, uuid.UUID) else uuid.UUID(str(owner_id_str))
        conv = Conversation(
            user_id=owner_uuid,
            system_type="aura_no_conflict_resolution",
            title="LWW test",
        )
        db.add(conv)
        db.flush()
        msg = Message(
            conversation_id=conv.id,
            user_id=owner_uuid,
            role="user",
            content="Make this detailed for a quick moment.",
            sequence_num=1,
            state_extraction_eligible=True,
            is_diagnostic=False,
        )
        db.add(msg)
        db.commit()

        # Seed explicit persistent concise
        r1 = apply_state_update_batch(
            db,
            user_id=owner_uuid,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    source_sequence_num=1,
                    confidence=1.0,
                    reason="test_seed",
                )
            ],
            conflict_resolution_mode="precedence",
        )
        assert r1.applied_count == 1
        # Flat LWW mode: a turn-scoped or inferred update overwrites persistent value without precedence protection
        r2 = apply_state_update_batch(
            db,
            user_id=owner_uuid,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="detailed",
                    scope="turn",
                    origin="inferred",
                    conversation_id=conv.id,
                    turn_id=msg.id,
                    source_sequence_num=2,
                    confidence=0.6,
                    reason="lww_override",
                )
            ],
            conflict_resolution_mode="flat_last_write_wins",
        )
        assert r2.superseded_count == 1
        eff = resolve_effective_state(db, user_id=owner_uuid)
        assert eff.resolved["answer_length"].value == "detailed"
        assert eff.resolved["answer_length"].scope == "persistent"

        # Forgetting barrier still blocks stale-generation delayed updates even in flat_last_write_wins mode
        forget_preference(db, user_id=owner_uuid, field_key="answer_length")
        # Trigger barrier increment again (key_generation becomes 2) so expected_key_generation=1 is stale
        apply_state_update_batch(
            db,
            user_id=owner_uuid,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    source_sequence_num=3,
                    confidence=1.0,
                    reason="reseed_before_forget",
                )
            ],
            conflict_resolution_mode="flat_last_write_wins",
        )
        forget_preference(db, user_id=owner_uuid, field_key="answer_length")
        stale = apply_state_update_batch(
            db,
            user_id=owner_uuid,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="balanced",
                    scope="persistent",
                    origin="explicit",
                    source_sequence_num=4,
                    confidence=1.0,
                    reason="delayed_pre_forget",
                    expected_memory_generation=1,
                    expected_key_generation=1,
                )
            ],
            conflict_resolution_mode="flat_last_write_wins",
        )
        assert stale.applied_count == 0
        assert stale.rejected_count == 1


def test_module15_answer_review_blinding_validation_adjudication_and_cleanup(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Verify full blinded answer-review lifecycle, failure rejections, adjudication, and deletion cascade."""
    adapter = CapturingEvalAdapter()
    client_a, csrf_a, owner_a_id = _register_and_client(
        db_session_factory, adapter=adapter, username="m15_rev_owner_a"
    )
    client_b, csrf_b, _owner_b_id = _register_and_client(
        db_session_factory, adapter=adapter, username="m15_rev_owner_b"
    )
    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "m15_rev_uploads"),
    )

    # Create & run small 2-system experiment on 1 dev case
    create_res = client_a.post(
        "/api/evaluation/experiments",
        json={
            "name": "M15 Review Lifecycle Smoke",
            "mode": "development_smoke",
            "split": "dev",
            "systems": ["aura", "s1"],
            "case_ids": ["dev_stable_001"],
            "repetitions": 1,
            "execution_seed": 19,
            "warmup_enabled": False,
            "start_immediately": True,
        },
        headers={**csrf_a, "Idempotency-Key": "m15-rev-exp-1"},
    )
    assert create_res.status_code == 201, create_res.text
    exp_id = create_res.json()["id"]
    _drain_worker_jobs(db_session_factory, adapter=adapter, settings=settings, max_steps=100)

    # Unreviewed baseline state check: pending_human_review and rubric_summary is None
    det0 = client_a.get(f"/api/evaluation/experiments/{exp_id}").json()
    assert det0["summary"]["rubric_review_status"] == "pending_human_review"
    assert det0["summary"]["per_system"]["aura"]["metrics"]["rubric_summary"] is None

    # Cross-owner access blocked cleanly
    assert client_b.get(f"/api/evaluation/experiments/{exp_id}/answer-reviews").status_code == 404
    assert client_b.get(f"/api/evaluation/experiments/{exp_id}/answer-reviews/packet").status_code == 404

    # Export blinded packet (default omits system_type & owner_system_mapping)
    pkt_res = client_a.get(f"/api/evaluation/experiments/{exp_id}/answer-reviews/packet?format=json")
    assert pkt_res.status_code == 200
    packet = pkt_res.json()
    assert "system-label blinding" in packet["blinding_notice"].lower()
    assert "owner_system_mapping" not in packet
    items = packet["items"]
    assert len(items) > 0
    assert "system_type" not in json.dumps(items)
    assert all("applicable_user_instructions" in it and "actual_response_text" in it for it in items)

    # Export blank CSV & confirm formula neutralization helper works
    csv_res = client_a.get(f"/api/evaluation/experiments/{exp_id}/answer-reviews/packet?format=csv")
    assert csv_res.status_code == 200
    parsed_rows = list(csv.DictReader(io.StringIO(csv_res.text)))
    assert len(parsed_rows) == len(items)
    assert sanitize_csv_cell("=HYPERLINK(\"http://evil\")").startswith("'=")

    first = items[0]
    second = items[1]
    manifest_hash = packet["manifest_config_hash"]

    # Reject stale hash
    stale_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import",
        json={
            "allow_synthetic_test": True,
            "judgments": [
                {
                    "opaque_response_id": first["opaque_response_id"],
                    "response_content_sha256": "0" * 64,
                    "manifest_config_hash": manifest_hash,
                    "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                    "role": "reviewer",
                    "reviewer_id": "human-alice",
                    "reviewed_at": "2026-12-12T00:00:00Z",
                    "revision": 1,
                    "verdict": "correct",
                    "is_synthetic_test": True,
                }
            ],
        },
        headers=csrf_a,
    )
    assert stale_res.status_code == 409
    assert stale_res.json()["error"]["code"] == "STALE_RESPONSE_HASH"

    # Reject synthetic test label without allow_synthetic_test opt-in
    gate_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import",
        json={
            "allow_synthetic_test": False,
            "judgments": [
                {
                    "opaque_response_id": first["opaque_response_id"],
                    "response_content_sha256": first["response_content_sha256"],
                    "manifest_config_hash": manifest_hash,
                    "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                    "role": "reviewer",
                    "reviewer_id": "human-alice",
                    "reviewed_at": "2026-12-12T00:00:00Z",
                    "revision": 1,
                    "verdict": "correct",
                    "is_synthetic_test": True,
                }
            ],
        },
        headers=csrf_a,
    )
    assert gate_res.status_code == 422
    assert gate_res.json()["error"]["code"] == "SYNTHETIC_TEST_NOT_PERMITTED"

    # Import Agreement on item[0] (two independent reviewers agree on 'correct')
    # and Disagreement on item[1] (alice='correct', bob='incorrect') via JSONL file upload!
    jsonl_lines = [
        json.dumps(
            {
                "opaque_response_id": first["opaque_response_id"],
                "response_content_sha256": first["response_content_sha256"],
                "manifest_config_hash": manifest_hash,
                "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                "role": "reviewer",
                "reviewer_id": "human-alice",
                "reviewed_at": "2026-12-12T00:01:00Z",
                "revision": 1,
                "verdict": "correct",
                "preference_adhered": True,
                "notes": "=SUM(A1) formula test comment",
                "is_synthetic_test": True,
            }
        ),
        json.dumps(
            {
                "opaque_response_id": first["opaque_response_id"],
                "response_content_sha256": first["response_content_sha256"],
                "manifest_config_hash": manifest_hash,
                "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                "role": "reviewer",
                "reviewer_id": "human-bob",
                "reviewed_at": "2026-12-12T00:02:00Z",
                "revision": 1,
                "verdict": "correct",
                "preference_adhered": True,
                "notes": "Confirmed concise adherence",
                "is_synthetic_test": True,
            }
        ),
        json.dumps(
            {
                "opaque_response_id": second["opaque_response_id"],
                "response_content_sha256": second["response_content_sha256"],
                "manifest_config_hash": manifest_hash,
                "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                "role": "reviewer",
                "reviewer_id": "human-alice",
                "reviewed_at": "2026-12-12T00:03:00Z",
                "revision": 1,
                "verdict": "correct",
                "preference_adhered": True,
                "notes": "Alice score",
                "is_synthetic_test": True,
            }
        ),
        json.dumps(
            {
                "opaque_response_id": second["opaque_response_id"],
                "response_content_sha256": second["response_content_sha256"],
                "manifest_config_hash": manifest_hash,
                "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                "role": "reviewer",
                "reviewer_id": "human-bob",
                "reviewed_at": "2026-12-12T00:04:00Z",
                "revision": 1,
                "verdict": "incorrect",
                "preference_adhered": False,
                "notes": "Bob disagrees",
                "is_synthetic_test": True,
            }
        ),
    ]
    up_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import-file",
        files={"file": ("reviews.jsonl", ("\n".join(jsonl_lines)).encode("utf-8"), "application/x-ndjson")},
        data={"allow_synthetic_test": "true"},
        headers=csrf_a,
    )
    assert up_res.status_code == 200, up_res.text
    up_body = up_res.json()
    assert up_body["imported_count"] == 4
    assert up_body["rubric_review_status"] == "disagreements_pending"
    assert up_body["disagreement_count"] == 1
    assert up_body["disagreements_pending_adjudication_count"] == 1
    assert up_body["adjudicated_count"] == 1
    assert up_body["pending_count"] == len(items) - 1
    assert up_body["contains_synthetic_test_labels"] is True

    # Conflicting same-revision resubmission rejected
    conflict_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import",
        json={
            "allow_synthetic_test": True,
            "judgments": [
                {
                    "opaque_response_id": first["opaque_response_id"],
                    "response_content_sha256": first["response_content_sha256"],
                    "manifest_config_hash": manifest_hash,
                    "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                    "role": "reviewer",
                    "reviewer_id": "human-alice",
                    "reviewed_at": "2026-12-12T00:05:00Z",
                    "revision": 1,
                    "verdict": "incorrect",
                    "is_synthetic_test": True,
                }
            ],
        },
        headers=csrf_a,
    )
    assert conflict_res.status_code == 409
    assert conflict_res.json()["error"]["code"] == "CONFLICTING_REVIEW_REVISION"

    # Non-independent adjudicator rejected (human-alice already reviewed second)
    non_ind_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import",
        json={
            "allow_synthetic_test": True,
            "judgments": [
                {
                    "opaque_response_id": second["opaque_response_id"],
                    "response_content_sha256": second["response_content_sha256"],
                    "manifest_config_hash": manifest_hash,
                    "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                    "role": "adjudicator",
                    "reviewer_id": "human-alice",
                    "reviewed_at": "2026-12-12T00:06:00Z",
                    "revision": 1,
                    "verdict": "partially_correct",
                    "is_synthetic_test": True,
                }
            ],
        },
        headers=csrf_a,
    )
    assert non_ind_res.status_code == 422
    assert non_ind_res.json()["error"]["code"] == "ADJUDICATOR_NOT_INDEPENDENT"

    # Valid independent adjudication by human-carol resolves disagreement
    adj_res = client_a.post(
        f"/api/evaluation/experiments/{exp_id}/answer-reviews/import",
        json={
            "allow_synthetic_test": True,
            "judgments": [
                {
                    "opaque_response_id": second["opaque_response_id"],
                    "response_content_sha256": second["response_content_sha256"],
                    "manifest_config_hash": manifest_hash,
                    "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                    "role": "adjudicator",
                    "reviewer_id": "human-carol",
                    "reviewed_at": "2026-12-12T00:07:00Z",
                    "revision": 1,
                    "verdict": "partially_correct",
                    "preference_adhered": True,
                    "notes": "Resolved via third independent adjudicator",
                    "is_synthetic_test": True,
                }
            ],
        },
        headers=csrf_a,
    )
    assert adj_res.status_code == 200, adj_res.text
    adj_body = adj_res.json()
    assert adj_body["disagreements_pending_adjudication_count"] == 0
    assert adj_body["adjudicated_count"] == 2
    assert adj_body["pending_count"] == len(items) - 2

    # Summary JSON & CSV export reflect exact partial review denominators cleanly
    det1 = client_a.get(f"/api/evaluation/experiments/{exp_id}").json()
    hr = det1["summary"]["human_review_summary"]
    assert hr["adjudicated_count"] == 2
    assert hr["pending_count"] == len(items) - 2
    assert hr["contains_synthetic_test_labels"] is True

    csv_sum = client_a.get(f"/api/evaluation/experiments/{exp_id}/export.csv")
    assert csv_sum.status_code == 200
    assert "human_answer_quality_rubric" in csv_sum.text

    # CLI answer-review commands against test DB URL
    import os
    from contextlib import redirect_stdout
    from app.core.config import get_settings as _get_settings

    cli_pkt = tmp_path / "cli_packet.json"
    cli_csv = tmp_path / "cli_template.csv"
    test_db_env = os.environ["AURA_TEST_DATABASE_URL"]
    old_db_env = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_db_env
    _get_settings.cache_clear()
    try:
        rc_pkt = eval_cli_main(
            [
                "export-answer-review-packet",
                "--owner-username",
                "m15_rev_owner_a",
                "--experiment-id",
                exp_id,
                "--out-packet",
                str(cli_pkt),
                "--out-csv",
                str(cli_csv),
            ]
        )
        assert rc_pkt == 0
        assert cli_pkt.is_file() and cli_csv.is_file()

        if len(items) >= 3:
            third = items[2]
            cli_jsonl = tmp_path / "cli_reviews.jsonl"
            cli_jsonl.write_text(
                json.dumps(
                    {
                        "opaque_response_id": third["opaque_response_id"],
                        "response_content_sha256": third["response_content_sha256"],
                        "manifest_config_hash": manifest_hash,
                        "rubric_version": ANSWER_REVIEW_RUBRIC_VERSION,
                        "role": "reviewer",
                        "reviewer_id": "human-alice",
                        "reviewed_at": "2026-12-12T00:08:00Z",
                        "revision": 1,
                        "verdict": "correct",
                        "is_synthetic_test": True,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            rc_imp = eval_cli_main(
                [
                    "import-answer-reviews",
                    "--owner-username",
                    "m15_rev_owner_a",
                    "--experiment-id",
                    exp_id,
                    "--file",
                    str(cli_jsonl),
                    "--allow-synthetic-test",
                ]
            )
            assert rc_imp == 0

        buf_status = io.StringIO()
        with redirect_stdout(buf_status):
            rc_stat = eval_cli_main(
                [
                    "answer-review-status",
                    "--owner-username",
                    "m15_rev_owner_a",
                    "--experiment-id",
                    exp_id,
                ]
            )
        assert rc_stat == 0
        cli_status_json = json.loads(buf_status.getvalue())
        assert cli_status_json["adjudicated_count"] == 2
        assert cli_status_json["contains_synthetic_test_labels"] is True
    finally:
        if old_db_env is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_db_env
        _get_settings.cache_clear()

    # Account deletion cleans up EvaluationLabel, CaseRun, Experiment, and principals cleanly
    with db_session_factory() as db:
        lbl_count_before = db.execute(
            select(func.count(EvaluationLabel.id)).where(
                EvaluationLabel.experiment_id == uuid.UUID(exp_id)
            )
        ).scalar_one()
        assert lbl_count_before == 6

        delete_account_permanently(
            db,
            user_id=owner_a_id if isinstance(owner_a_id, uuid.UUID) else uuid.UUID(str(owner_a_id)),
            password="Str0ngEvalPassword!23",
            settings=settings,
        )
        assert (
            db.execute(
                select(func.count(EvaluationLabel.id)).where(
                    EvaluationLabel.experiment_id == uuid.UUID(exp_id)
                )
            ).scalar_one()
            == 0
        )
        assert (
            db.execute(select(func.count(Experiment.id)).where(Experiment.id == uuid.UUID(exp_id))).scalar_one()
            == 0
        )
