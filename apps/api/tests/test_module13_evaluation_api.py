"""Module 13 backend API tests: dataset cases, inspector detail, source access, and CSV export."""

from __future__ import annotations

import csv
import io
import json
import uuid
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import DocumentChunk
from app.evaluation.manifest import CANDIDATE_DATASET_VERSION
from app.retrieval.embeddings import SentenceTransformerEmbeddingService
from app.worker.document_worker import claim_next_job, execute_claimed_job
from tests.test_module12_experiment_runner import CapturingEvalAdapter, _register_and_client


def test_module13_dataset_cases_gates_inspector_sources_and_csv_export(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    adapter = CapturingEvalAdapter()
    client_a, csrf_a, _owner_a_id = _register_and_client(
        db_session_factory, adapter=adapter, username="m13_owner_a"
    )
    client_b, _csrf_b, _owner_b_id = _register_and_client(
        db_session_factory, adapter=adapter, username="m13_owner_b"
    )
    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "m13_uploads"),
    )

    # 1. Dataset catalog exposes runtime model/generation defaults without held-out leaks
    cat_res = client_a.get("/api/evaluation/datasets")
    assert cat_res.status_code == 200, cat_res.text
    cat = cat_res.json()
    assert cat["smoke_max_cases"] == 10
    assert cat["scorer_version"] == "eval-metrics-v1.0.0"
    assert cat["default_model"] in cat["supported_models"]
    assert "temperature" in cat["default_generation_config"]

    # 2. Dev cases endpoint returns non-sensitive metadata; held_out & unsealed validation blocked
    cases_res = client_a.get(f"/api/evaluation/datasets/{CANDIDATE_DATASET_VERSION}/cases?split=dev")
    assert cases_res.status_code == 200, cases_res.text
    cases_payload = cases_res.json()
    assert len(cases_payload["cases"]) == 30
    raw_cases_str = json.dumps(cases_payload)
    assert "expected_effective_state" not in raw_cases_str
    assert "expected_answer_facts" not in raw_cases_str

    held_out_res = client_a.get(
        f"/api/evaluation/datasets/{CANDIDATE_DATASET_VERSION}/cases?split=held_out_candidate"
    )
    assert held_out_res.status_code == 403
    assert held_out_res.json()["error"]["code"] == "RELEASE_GATE_BLOCKED"

    val_res = client_a.get(
        f"/api/evaluation/datasets/{CANDIDATE_DATASET_VERSION}/cases?split=validation"
    )
    assert val_res.status_code == 403
    assert val_res.json()["error"]["code"] == "RELEASE_GATE_BLOCKED"

    # 3. Create (with formula-like name to test CSV neutralization) & execute dev_tool_022 on aura + s1
    create_res = client_a.post(
        "/api/evaluation/experiments",
        json={
            "name": "=SUM(1,1) M13 Inspector Smoke",
            "mode": "development_smoke",
            "split": "dev",
            "systems": ["aura", "s1"],
            "case_ids": ["dev_tool_022"],
            "repetitions": 1,
            "execution_seed": 42,
            "warmup_enabled": False,
            "start_immediately": True,
        },
        headers={**csrf_a, "Idempotency-Key": "m13-api-test-1"},
    )
    assert create_res.status_code == 201, create_res.text
    exp_id = create_res.json()["id"]

    # Duplicate replay with same key returns same ID
    replay_res = client_a.post(
        "/api/evaluation/experiments",
        json={
            "name": "=SUM(1,1) M13 Inspector Smoke",
            "mode": "development_smoke",
            "split": "dev",
            "systems": ["aura", "s1"],
            "case_ids": ["dev_tool_022"],
            "repetitions": 1,
            "execution_seed": 42,
            "warmup_enabled": False,
            "start_immediately": True,
        },
        headers={**csrf_a, "Idempotency-Key": "m13-api-test-1"},
    )
    assert replay_res.status_code == 201
    assert replay_res.json()["id"] == exp_id
    assert replay_res.json()["idempotent_replay"] is True

    # Drain worker jobs
    emb = SentenceTransformerEmbeddingService(settings=settings)
    for _ in range(20):
        with db_session_factory() as db:
            claim = claim_next_job(db, worker_id="m13-test-worker", settings=settings)
        if claim is None:
            break
        out = execute_claimed_job(
            db_session_factory,
            claim=claim,
            settings=settings,
            embedding_service=emb,
            adapter_override=adapter,
        )
        assert out.processed is True
        assert out.outcome != "failed", out.detail

    detail_res = client_a.get(f"/api/evaluation/experiments/{exp_id}")
    assert detail_res.status_code == 200
    assert detail_res.json()["status"] == "completed"
    assert detail_res.json()["active_execution"] is None

    # 4. Results filtering by system_type, category, repetition, status, metric_failure
    res_aura = client_a.get(
        f"/api/evaluation/experiments/{exp_id}/results?system_type=aura&category=tool_and_answerability&repetition=1&status=completed"
    )
    assert res_aura.status_code == 200, res_aura.text
    items_aura = res_aura.json()["items"]
    assert len(items_aura) == 3
    assert all(it["primary_category"] == "tool_and_answerability" for it in items_aura)

    rag_turn = next(it for it in items_aura if it["turn_number"] == 3)
    crun_id = rag_turn["id"]

    # 5. CaseRun detail inspection returns user/assistant text, annotations, snapshot, model_calls
    inspect_res = client_a.get(f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}")
    assert inspect_res.status_code == 200, inspect_res.text
    insp = inspect_res.json()
    assert insp["user_message_text"]
    assert insp["assistant_message_text"]
    assert insp["evaluation_annotations"]["answerability"] == "answerable"
    assert len(insp["model_calls"]) >= 1

    # 6. Evaluation-scoped source access + strict security checks
    obs = rag_turn["results"]["observed_turn_run"]
    cited = obs["cited_source_ids"]
    assert len(cited) >= 1
    sid = cited[0]

    src_res = client_a.get(
        f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}/sources/{sid}"
    )
    assert src_res.status_code == 200, src_res.text
    src_data = src_res.json()
    assert src_data["source_id"] == sid
    assert "HarborGrid" in src_data["chunk_text"] or len(src_data["chunk_text"]) > 10
    assert "storage_uri" not in src_data

    # Non-member source ID is rejected even if formatted similarly
    bad_src = client_a.get(
        f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}/sources/doc:deadbeef:c99"
    )
    assert bad_src.status_code == 403
    assert bad_src.json()["error"]["code"] == "SOURCE_NOT_IN_CASE_RUN"

    # Cross-account access rejected (owner_b cannot inspect owner_a's experiment, turn, or source)
    assert client_b.get(f"/api/evaluation/experiments/{exp_id}").status_code == 404
    assert client_b.get(f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}").status_code == 404
    assert (
        client_b.get(
            f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}/sources/{sid}"
        ).status_code
        == 404
    )

    # Ordinary document endpoint still rejects owner_a (document belongs to isolated eval principal)
    ord_doc_res = client_a.get(
        f"/api/documents/{src_data['document_id']}/chunks/{src_data['chunk_id']}"
    )
    assert ord_doc_res.status_code == 404

    # Deleting the chunk yields "Source no longer available."
    with db_session_factory() as db:
        db.execute(
            delete(DocumentChunk).where(DocumentChunk.id == uuid.UUID(src_data["chunk_id"]))
        )
        db.commit()
    deleted_src_res = client_a.get(
        f"/api/evaluation/experiments/{exp_id}/case-runs/{crun_id}/sources/{sid}"
    )
    assert deleted_src_res.status_code == 404
    assert deleted_src_res.json()["error"]["code"] == "SOURCE_UNAVAILABLE"
    assert deleted_src_res.json()["error"]["message"] == "Source no longer available."

    # 7. CSV export preserves N/A, pending_human_review, units, versions, and neutralizes formula cells
    csv_res = client_a.get(
        f"/api/evaluation/experiments/{exp_id}/export.csv?denominator_view=conditional_completed_only"
    )
    assert csv_res.status_code == 200, csv_res.text
    rows = list(csv.DictReader(io.StringIO(csv_res.text)))
    assert len(rows) > 0
    assert rows[0]["experiment_name"].startswith("'=SUM(1,1)")
    assert rows[0]["export_scope"] == "whole_experiment"
    assert rows[0]["denominator_view"] == "conditional_completed_only"
    s1_state_rows = [
        r for r in rows if r["system_type"] == "s1" and r["metric_group"] == "structured_state"
    ]
    assert len(s1_state_rows) == 4
    assert all(r["value_status"] == "N/A" and r["value"] == "" for r in s1_state_rows)
    assert any(r["value_status"] == "pending_human_review" for r in rows)
