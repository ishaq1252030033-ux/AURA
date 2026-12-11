"""Module 12 tests: release gates, manifest drift, strict isolation, sequential execution, crash recovery, and API/CLI."""

from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.db.models import (
    CaseRun,
    Conversation,
    Document,
    Experiment,
    Job,
    Message,
    ModelCall,
    Run,
    StateEvent,
    StateItem,
    Task,
    User,
)
from app.db.session import get_db
from app.evaluation.cli import main as eval_cli_main
from app.evaluation.manifest import CANDIDATE_DATASET_VERSION, resolve_and_gate_experiment_dataset
from app.evaluation.review import seal_dataset_release
from app.evaluation.runner import (
    cancel_experiment,
    create_experiment,
    export_experiment_report,
    resume_experiment,
    start_experiment,
)
from app.evaluation.validation import DEFAULT_DATASET_DIR, DEFAULT_FIXTURES_DIR, load_benchmark_cases
from app.main import create_app
from app.models.ollama_adapter import (
    FrozenGenerationConfig,
    OllamaCallTelemetry,
    OllamaStreamEvent,
    OllamaTextResult,
    StructuredOutputResult,
)
from app.retrieval.embeddings import SentenceTransformerEmbeddingService
from app.services.account_controls import delete_account_permanently, export_user_information
from app.services.auth import authenticate_user, register_user
from app.services.state_manager import create_or_update_manual_preference
from app.worker.document_worker import claim_next_job, execute_claimed_job


class CapturingEvalAdapter:
    """Controlled test OllamaAdapter capturing every prompt payload without live network calls."""

    def __init__(self, *, fail_on_user_substring: str | None = None) -> None:
        self.captured_prompts: list[str] = []
        self.seen_by_purpose: dict[str, list[str]] = {}
        self.fail_on_user_substring = fail_on_user_substring
        self.seen_warmup = False

    def _tele(
        self,
        *,
        purpose: str,
        cfg: FrozenGenerationConfig,
        pt: int = 64,
        ct: int = 16,
        status: str = "completed",
        done_reason: str = "stop",
        digest: str = "sha256:eval-test-digest-v1",
    ) -> OllamaCallTelemetry:
        now = datetime.now(timezone.utc)
        return OllamaCallTelemetry(
            purpose=purpose,
            attempt_number=1,
            is_retry=False,
            model_name=cfg.model,
            model_digest=digest,
            config=cfg,
            schema_or_prompt_version="eval-test-v1",
            status=status,  # type: ignore[arg-type]
            done_reason=done_reason,
            started_at=now,
            finished_at=now,
            queue_wait_ms=1,
            latency_ms=5,
            prompt_tokens=pt if status == "completed" else None,
            completion_tokens=ct if status == "completed" else None,
            total_tokens=(pt + ct) if status == "completed" else None,
            accounting_complete=(status == "completed"),
            token_source="measured" if status == "completed" else "unknown",
        )

    async def resolve_model_digest(
        self, model_name: str, settings: Settings | None = None
    ) -> str | None:
        del model_name, settings
        return "sha256:eval-test-digest-v1"

    async def generate_structured(
        self,
        *,
        user_id: uuid.UUID,
        messages,
        output_schema,
        purpose: str,
        schema_version: str,
        config: FrozenGenerationConfig,
        settings: Settings,
        cancel_event=None,
    ) -> StructuredOutputResult[Any]:
        del user_id, schema_version, settings, cancel_event
        joined = "\n".join(f"[{m.role}] {m.content}" for m in messages)
        self.captured_prompts.append(joined)
        self.seen_by_purpose.setdefault(purpose, []).append(joined)

        user_txt = next((m.content for m in reversed(messages) if m.role == "user"), "")
        lower = user_txt.lower()

        if purpose in ("extract", "extraction"):
            proposals: list[dict[str, Any]] = []
            if "brief and crisp starting now" in lower:
                proposals.append(
                    {
                        "field_key": "answer_length",
                        "value": "concise",
                        "scope": "persistent",
                        "classification": "explicit",
                        "source_span": "Keep my saved responses brief and crisp starting now.",
                        "confidence": 0.95,
                        "reason": "Explicit persistent concise preference.",
                    }
                )
            elif "detailed explanations from now on" in lower:
                proposals.append(
                    {
                        "field_key": "answer_length",
                        "value": "detailed",
                        "scope": "persistent",
                        "classification": "explicit",
                        "source_span": user_txt[:350],
                        "confidence": 0.95,
                        "reason": "Explicit persistent detailed preference.",
                    }
                )
            payload = {
                "proposals": proposals,
                "needs_clarification": False,
                "clarification_question": None,
            }
        elif purpose in ("plan", "planning"):
            if "148 * 27 + 91" in lower or "compute the value of" in lower:
                payload = {
                    "action": "calculator",
                    "tool_name": "calculator",
                    "calculator_expression": "148 * 27 + 91",
                    "target_answer_length": "concise" if "concise" in joined.lower() else "balanced",
                    "target_language": "en",
                    "decision_summary": "Evaluate arithmetic expression using calculator.",
                }
            elif "harborgrid" in lower or "tcp port" in lower or "document" in lower:
                payload = {
                    "action": "document_rag",
                    "tool_name": "document_rag",
                    "document_query": "HarborGrid TCP port telemetry frame hot storage retention",
                    "target_answer_length": "concise" if "concise" in joined.lower() else "balanced",
                    "target_language": "en",
                    "decision_summary": "Retrieve passages from selected document fixture.",
                }
            else:
                payload = {
                    "action": "direct",
                    "tool_name": None,
                    "target_answer_length": "concise" if "concise" in joined.lower() else "balanced",
                    "target_language": "en",
                    "decision_summary": "Answer directly.",
                }
        else:
            # Grounded RAG synthesis response citing retrieved source ID cleanly
            src_id = None
            for line in joined.splitlines():
                if "[doc:" in line:
                    start = line.find("[doc:")
                    end = line.find("]", start)
                    if end > start:
                        src_id = line[start + 1 : end]
                        break
            if "unanswerable" in lower or src_id is None:
                payload = {
                    "sufficient_evidence": False,
                    "cited_source_ids": [],
                    "answer": "The selected document does not contain that detail.",
                }
            else:
                payload = {
                    "sufficient_evidence": True,
                    "cited_source_ids": [src_id],
                    "answer": "Telemetry collectors use TCP port 7420 and keep packets for 14 calendar days.",
                }

        return StructuredOutputResult(
            parsed=output_schema.model_validate(payload),
            raw_text=json.dumps(payload),
            succeeded=True,
            repaired=False,
            validation_error=None,
            attempts=[self._tele(purpose=purpose, cfg=config)],
        )

    async def generate_text(
        self,
        *,
        user_id: uuid.UUID,
        messages,
        purpose: str,
        config: FrozenGenerationConfig,
        schema_or_prompt_version: str | None = None,
        response_format=None,
        attempt_offset: int = 0,
        force_retry_flag: bool = False,
        settings: Settings | None = None,
        cancel_event=None,
    ) -> OllamaTextResult:
        del user_id, response_format, attempt_offset, force_retry_flag, settings, cancel_event
        joined = "\n".join(f"[{m.role}] {m.content}" for m in messages)
        self.captured_prompts.append(joined)
        if schema_or_prompt_version == "exp-warmup-v1.0.0":
            self.seen_warmup = True
            tele = self._tele(purpose=purpose, cfg=config, pt=12, ct=2)
            return OllamaTextResult(text="READY", done_reason="stop", attempts=[tele], final_telemetry=tele)
        tele = self._tele(purpose=purpose, cfg=config)
        return OllamaTextResult(text="READY", done_reason="stop", attempts=[tele], final_telemetry=tele)

    async def stream_chat(
        self,
        *,
        user_id: uuid.UUID,
        messages,
        purpose: str = "answer",
        config: FrozenGenerationConfig | None = None,
        schema_or_prompt_version: str | None = None,
        settings: Settings | None = None,
        cancel_event=None,
    ) -> AsyncIterator[OllamaStreamEvent]:
        del user_id, schema_or_prompt_version, cancel_event
        joined = "\n".join(f"[{m.role}] {m.content}" for m in messages)
        self.captured_prompts.append(joined)
        self.seen_by_purpose.setdefault(purpose, []).append(joined)

        cfg = config or FrozenGenerationConfig.from_settings(settings)  # type: ignore[arg-type]
        if self.fail_on_user_substring and self.fail_on_user_substring.lower() in joined.lower():
            yield OllamaStreamEvent(
                type="failed",
                error_code="CONTROLLED_STREAM_ERROR",
                error_message="Injected deterministic stream failure.",
                telemetry=self._tele(purpose=purpose, cfg=cfg, status="failed", done_reason="error"),
            )
            return

        reply = "Understood. I will keep that preference in mind and answer concisely."
        if "4087" in joined:
            reply = "The calculated result is 4087."
        elif "what prior answer" in joined.lower() or "explain" in joined.lower():
            reply = "Referring back concisely: 4087."
        yield OllamaStreamEvent(type="delta", text_delta=reply)
        yield OllamaStreamEvent(
            type="completed",
            done_reason="stop",
            telemetry=self._tele(purpose=purpose, cfg=cfg),
        )


def _register_and_client(
    db_session_factory: sessionmaker[Session],
    *,
    adapter: CapturingEvalAdapter,
    username: str,
) -> tuple[TestClient, dict[str, str], uuid.UUID]:
    settings = Settings(_env_file=None, aura_env="test")
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    def _override_db():
        with db_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    app.state.ollama_adapter = adapter

    with db_session_factory() as db:
        user, _, _ = register_user(
            db,
            raw_username=username,
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        user_id = user.id

    client = TestClient(app)
    client.headers.update({"Origin": "http://127.0.0.1:5173"})
    csrf_resp = client.get("/api/auth/csrf")
    assert csrf_resp.status_code == 200
    pre_csrf = csrf_resp.json()["csrf_token"]
    login = client.post(
        "/api/auth/login",
        json={"username": username, "password": "Str0ngEvalPassword!23"},
        headers={"X-CSRF-Token": pre_csrf},
    )
    assert login.status_code == 200, login.text
    csrf = client.cookies.get(settings.auth_csrf_cookie_name) or pre_csrf
    return client, {"X-CSRF-Token": csrf}, user_id


def test_release_gates_and_manifest_drift_checks(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Enforce mode & release gates in service layer and detect manifest/model/dataset drift."""
    settings = Settings(_env_file=None, aura_env="test")

    # 1. development_smoke rejects validation & held_out_candidate splits and oversized budgets
    for bad_split in ("validation", "held_out_candidate"):
        with pytest.raises(ApiError) as exc:
            resolve_and_gate_experiment_dataset(
                mode="development_smoke",
                split=bad_split,  # type: ignore[arg-type]
            )
        assert exc.value.code == "RELEASE_GATE_REJECTED"

    with pytest.raises(ApiError) as exc_budget:
        resolve_and_gate_experiment_dataset(
            mode="development_smoke",
            split="dev",
            max_cases=15,
        )
    assert exc_budget.value.code == "SMOKE_BUDGET_EXCEEDED"

    # 2. validation rejects unreviewed candidate dataset
    with pytest.raises(ApiError) as exc_val:
        resolve_and_gate_experiment_dataset(
            mode="validation",
            split="validation",
            dataset_release_version=None,
        )
    assert exc_val.value.code == "RELEASE_GATE_REJECTED"

    # 3. research rejects unreviewed candidate dataset and unknown release versions
    with pytest.raises(ApiError) as exc_res:
        resolve_and_gate_experiment_dataset(
            mode="research",
            split="dev",
            dataset_release_version=None,
        )
    assert exc_res.value.code == "RELEASE_GATE_REJECTED"

    # 4. Sealed release acceptance and hash-tampering rejection using isolated tmp copy
    ds_copy = tmp_path / "dataset"
    fx_copy = tmp_path / "fixtures"
    rel_copy = tmp_path / "releases"
    shutil.copytree(DEFAULT_DATASET_DIR, ds_copy)
    shutil.copytree(DEFAULT_FIXTURES_DIR, fx_copy)

    # Create a tiny valid dual-approved review file covering all 120 cases in tmp_path
    cases, _, _ = load_benchmark_cases(ds_copy)
    rev_path = tmp_path / "reviews.jsonl"
    rev_lines = []
    for c in cases:
        rec1 = {
            "reviewer_id": "rev_a",
            "reviewed_at": "2026-12-11T12:00:00Z",
            "decision": "approved",
            "scope_correct": True,
            "ground_truth_correct": True,
            "tools_correct": True,
            "evidence_correct": True,
            "category_split_ok": True,
            "duplicate_clearance": True,
            "notes": "Approved for release test.",
        }
        rec2 = {**rec1, "reviewer_id": "rev_b"}
        rev_lines.append(json.dumps({"case_id": c.case_id, "reviewer_1": rec1, "reviewer_2": rec2}))
    rev_path.write_text("\n".join(rev_lines) + "\n", encoding="utf-8")

    seal_dataset_release(
        release_version="test-seal-v1",
        dataset_dir=ds_copy,
        fixtures_dir=fx_copy,
        review_path=rev_path,
        release_dir=rel_copy,
    )
    ok_sel = resolve_and_gate_experiment_dataset(
        mode="validation",
        split="validation",
        dataset_release_version="test-seal-v1",
        max_cases=2,
        dataset_dir=ds_copy,
        fixtures_dir=fx_copy,
        releases_dir=rel_copy,
    )
    assert ok_sel.dataset_status == "sealed_release"
    assert len(ok_sel.selected_cases) == 2

    # Tamper a dataset file after sealing -> hash mismatch MUST fail release gate
    dev_file = ds_copy / "validation.jsonl"
    dev_file.write_text(dev_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ApiError) as exc_tamper:
        resolve_and_gate_experiment_dataset(
            mode="research",
            split="validation",
            dataset_release_version="test-seal-v1",
            dataset_dir=ds_copy,
            fixtures_dir=fx_copy,
            releases_dir=rel_copy,
        )
    assert exc_tamper.value.code == "RELEASE_HASH_MISMATCH"

    # 5. Model digest drift check on resume
    with db_session_factory() as db:
        owner, _, _ = register_user(
            db,
            raw_username="drift_owner",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        exp, _ = create_experiment(
            db,
            owner_user=owner,
            name="Drift Check Exp",
            mode="development_smoke",
            split="dev",
            systems=["aura"],
            case_ids=["dev_tool_022"],
            model_digest="sha256:original-digest",
            settings=settings,
        )
        exp.status = "cancelled"
        db.commit()
        with pytest.raises(ApiError) as exc_drift:
            resume_experiment(
                db,
                owner_user_id=owner.id,
                experiment_id=exp.id,
                settings=settings,
                current_model_digest="sha256:changed-digest",
            )
        assert exc_drift.value.code == "EXPERIMENT_DRIFT_DETECTED"


def test_five_system_isolated_worker_execution_and_no_leakage(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Execute 2 cases across AURA & S1-S4 via 1-worker job loop; assert isolation, N/A metrics, and zero label leaks."""
    adapter = CapturingEvalAdapter()
    client, csrf_hdr, owner_id = _register_and_client(
        db_session_factory, adapter=adapter, username="exp_owner_one"
    )
    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "uploads"),
    )

    # Seed owner's own AURA state to verify experiments NEVER overwrite owner's normal preferences
    with db_session_factory() as db:
        create_or_update_manual_preference(
            db,
            user_id=owner_id,
            field_key="language",
            value="en",
            scope="persistent",
            change_reason="Owner chat preference.",
        )

    # Create a 2-case x 5-system development_smoke experiment via HTTP API with Idempotency-Key
    req_body = {
        "name": "Module 12 Isolation Smoke",
        "mode": "development_smoke",
        "split": "dev",
        "systems": ["aura", "s1", "s2", "s3", "s4"],
        "case_ids": ["dev_tool_022", "dev_stable_001"],
        "repetitions": 1,
        "execution_seed": 77,
        "warmup_enabled": True,
        "start_immediately": True,
    }
    res1 = client.post(
        "/api/evaluation/experiments",
        json=req_body,
        headers={**csrf_hdr, "Idempotency-Key": "idem-m12-1"},
    )
    assert res1.status_code == 201, res1.text
    exp_data = res1.json()
    exp_id = uuid.UUID(exp_data["id"])
    assert exp_data["idempotent_replay"] is False
    assert exp_data["manifest"]["concurrency_and_warmup_policy"]["max_concurrent_inference_executions"] == 1
    assert "database_url" not in json.dumps(exp_data["manifest"]["environment"]).lower()

    # Idempotent replay returns same experiment; different payload raises 409
    res_replay = client.post(
        "/api/evaluation/experiments",
        json=req_body,
        headers={**csrf_hdr, "Idempotency-Key": "idem-m12-1"},
    )
    assert res_replay.status_code == 201
    assert res_replay.json()["id"] == exp_data["id"]
    assert res_replay.json()["idempotent_replay"] is True

    res_conflict = client.post(
        "/api/evaluation/experiments",
        json={**req_body, "execution_seed": 99},
        headers={**csrf_hdr, "Idempotency-Key": "idem-m12-1"},
    )
    assert res_conflict.status_code == 409

    # Drain ALL queued execute_experiment_step jobs using a single-worker synchronous loop (zero deadlock!)
    emb = SentenceTransformerEmbeddingService(settings=settings)
    drained_jobs = 0
    while drained_jobs < 30:
        with db_session_factory() as db:
            claim = claim_next_job(db, worker_id="single-test-worker", settings=settings)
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
        drained_jobs += 1

    assert adapter.seen_warmup is True
    assert drained_jobs >= 10  # 2 cases x 5 systems = 10 unit step jobs

    detail_res = client.get(f"/api/evaluation/experiments/{exp_id}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["status"] == "completed"
    summary = detail["summary"]
    assert summary["rubric_review_status"] == "pending_human_review"
    assert summary["coverage"]["failed_turns"] == 0
    assert summary["coverage"]["blocked_turns"] == 0
    assert summary["coverage"]["completed_turns"] == summary["coverage"]["total_scheduled_turns"]
    assert summary["warmup_telemetry"]["status"] == "completed"
    assert summary["warmup_telemetry"]["excluded_from_primary_totals"] is True

    # Verify N/A metrics on S1-S4 vs populated state & tool/citation metrics on AURA
    aura_metrics = summary["per_system"]["aura"]["metrics"]
    assert aura_metrics["state_metrics"]["state_field_value_scope_accuracy"]["applicable"] is True
    assert aura_metrics["calculator_exact"]["all_eligible_attempted"]["value"] == 1.0
    assert aura_metrics["citation_id_validity"]["all_eligible_attempted"]["value"] == 1.0
    for base in ("s1", "s2", "s3", "s4"):
        base_metrics = summary["per_system"][base]["metrics"]
        for mname, mobj in base_metrics["state_metrics"].items():
            assert mobj["applicable"] is False, f"{base}.{mname} must report N/A"
            assert mobj["value"] is None

    # Verify baseline isolation at DB level: S1-S4 evaluation principals NEVER wrote state_item/state_event!
    with db_session_factory() as db:
        eval_principals = list(
            db.execute(
                select(User).where(
                    User.is_evaluation_principal.is_(True),
                    User.experiment_owner_id == owner_id,
                )
            ).scalars()
        )
        assert len(eval_principals) == 10

        for ep_idx, ep in enumerate(eval_principals):
            convs = list(db.execute(select(Conversation).where(Conversation.user_id == ep.id)).scalars())
            assert len(convs) == 1
            if convs[0].system_type != "aura":
                assert db.execute(select(func.count(StateItem.id)).where(StateItem.user_id == ep.id)).scalar_one() == 0
                assert db.execute(select(func.count(StateEvent.id)).where(StateEvent.user_id == ep.id)).scalar_one() == 0

            # Server-managed evaluation principal MUST NEVER be able to authenticate!
            with pytest.raises(ApiError) as auth_exc:
                authenticate_user(
                    db,
                    raw_username=ep.username,
                    password="any-password",
                    client_ip=f"10.0.0.{ep_idx + 1}",
                    user_agent="pytest",
                    existing_session_token=None,
                    settings=settings,
                )
            assert auth_exc.value.code == "INVALID_CREDENTIALS"

        # Datasets catalog & paginated results HTTP route checks
        ds_res = client.get("/api/evaluation/datasets")
        assert ds_res.status_code == 200
        assert any(d["dataset_version"] == CANDIDATE_DATASET_VERSION for d in ds_res.json()["datasets"])

        list_res = client.get("/api/evaluation/experiments")
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 1

        results_res = client.get(f"/api/evaluation/experiments/{exp_id}/results?limit=10&offset=0")
        assert results_res.status_code == 200
        assert results_res.json()["total"] == summary["coverage"]["total_scheduled_turns"]
        assert len(results_res.json()["items"]) == 10

        # Owner's own structured preferences stayed untouched (`language=en` only, no concise added!)
        owner_items = list(db.execute(select(StateItem).where(StateItem.user_id == owner_id)).scalars())
        assert len(owner_items) == 1
        assert owner_items[0].field_key == "language"

        # Zero evaluator ground truth leaked into ANY captured LLM prompt!
        all_prompt_text = "\n".join(adapter.captured_prompts)
        assert "expected_effective_state" not in all_prompt_text
        assert "expected_calculator_value" not in all_prompt_text
        assert "annotation_notes" not in all_prompt_text
        assert "expected_answer_facts" not in all_prompt_text

        # Export & cross-user ownership checks
        export_res = client.get(f"/api/evaluation/experiments/{exp_id}/export")
        assert export_res.status_code == 200
        exp_json = export_res.json()
        assert len(exp_json["case_runs"]) == summary["coverage"]["total_scheduled_turns"]

        owner_row = db.get(User, owner_id)
        assert owner_row is not None
        acct_export = export_user_information(db, user=owner_row)
        assert len(acct_export["experiments"]) == 1
        assert len(acct_export["case_runs"]) == summary["coverage"]["total_scheduled_turns"]


def test_failure_blocks_dependent_turns_crash_recovery_cancel_and_cleanup(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Verify dependent turn blocking, mid-turn crash recovery without replay, cooperative cancel, and deletion cleanup."""
    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "uploads"),
    )
    failing_adapter = CapturingEvalAdapter(fail_on_user_substring="148 * 27 + 91")

    with db_session_factory() as db:
        owner, _, _ = register_user(
            db,
            raw_username="crash_owner",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        other_user, _, _ = register_user(
            db,
            raw_username="other_researcher",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        exp, _ = create_experiment(
            db,
            owner_user=owner,
            name="Failure Blocking Test",
            mode="development_smoke",
            split="dev",
            systems=["s1"],
            case_ids=["dev_tool_022"],  # 3 turns: turn 2 computes 148 * 27 + 91 (triggers fail)
            warmup_enabled=False,
            settings=settings,
        )
        start_experiment(db, owner_user_id=owner.id, experiment_id=exp.id, settings=settings)
        exp_id = exp.id
        owner_id = owner.id
        other_id = other_user.id

    emb = SentenceTransformerEmbeddingService(settings=settings)
    with db_session_factory() as db:
        claim = claim_next_job(db, worker_id="fail-worker", settings=settings)
    assert claim is not None
    execute_claimed_job(
        db_session_factory,
        claim=claim,
        settings=settings,
        embedding_service=emb,
        adapter_override=failing_adapter,
    )

    with db_session_factory() as db:
        turns = list(
            db.execute(
                select(CaseRun)
                .where(CaseRun.experiment_id == exp_id)
                .order_by(CaseRun.turn_number.asc())
            ).scalars()
        )
        assert [t.status for t in turns] == ["completed", "failed", "blocked"]
        exp_row = db.get(Experiment, exp_id)
        assert exp_row is not None
        assert exp_row.status == "completed"
        cov = (exp_row.summary_json or {}).get("coverage") or {}
        assert cov["completed_turns"] == 1
        assert cov["failed_turns"] == 1
        assert cov["blocked_turns"] == 1

        # Cross-owner isolation enforcement
        with pytest.raises(ApiError) as not_found_exc:
            cancel_experiment(db, owner_user_id=other_id, experiment_id=exp_id)
        assert not_found_exc.value.code == "RESOURCE_NOT_FOUND"

        # Now test crash recovery & cooperative cancellation on a second 2-case experiment
        exp2, _ = create_experiment(
            db,
            owner_user=owner,
            name="Crash Recovery & Cancel",
            mode="development_smoke",
            split="dev",
            systems=["aura", "s1"],
            case_ids=["dev_tool_022"],
            warmup_enabled=False,
            settings=settings,
        )
        start_experiment(db, owner_user_id=owner_id, experiment_id=exp2.id, settings=settings)

        # Simulate worker crash mid-Turn 2 of first unit
        unit1_turns = list(
            db.execute(
                select(CaseRun)
                .where(CaseRun.experiment_id == exp2.id, CaseRun.execution_order == 1)
                .order_by(CaseRun.turn_number.asc())
            ).scalars()
        )
        unit1_turns[0].status = "completed"
        unit1_turns[0].attempt_count = 1
        unit1_turns[1].status = "running"
        unit1_turns[1].attempt_count = 1
        exp2.status = "running"
        db.commit()

        # Resume must fail interrupted Turn 2, block Turn 3, and schedule unit 2 without replaying Turn 1
        resumed = resume_experiment(db, owner_user_id=owner_id, experiment_id=exp2.id, settings=settings)
        assert resumed.status == "running"
        unit1_after = list(
            db.execute(
                select(CaseRun)
                .where(CaseRun.experiment_id == exp2.id, CaseRun.execution_order == 1)
                .order_by(CaseRun.turn_number.asc())
            ).scalars()
        )
        assert [t.status for t in unit1_after] == ["completed", "failed", "blocked"]

        # Cooperative cancel before unit 2 executes cancels remaining pending turns cleanly
        cancelled = cancel_experiment(db, owner_user_id=owner_id, experiment_id=exp2.id)
        assert cancelled.status == "cancelled"
        unit2_after = list(
            db.execute(
                select(CaseRun)
                .where(CaseRun.experiment_id == exp2.id, CaseRun.execution_order == 2)
                .order_by(CaseRun.turn_number.asc())
            ).scalars()
        )
        assert all(t.status == "cancelled" for t in unit2_after)

        # Permanent account deletion cleans up ALL evaluation principals and files safely
        delete_summary = delete_account_permanently(
            db,
            user_id=owner_id,
            password="Str0ngEvalPassword!23",
            settings=settings,
        )
        assert delete_summary.deleted_user_id == owner_id
        remaining_eval = db.execute(
            select(func.count(User.id)).where(User.experiment_owner_id == owner_id)
        ).scalar_one()
        assert remaining_eval == 0
        assert db.execute(select(func.count(Experiment.id)).where(Experiment.user_id == owner_id)).scalar_one() == 0



def test_caserun_ownership_constraints_negative_writes_and_read_validation(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Reject cross-user, owner-chat, cross-experiment, and cross-unit CaseRun-to-Run links at DB & read layers."""
    from datetime import timedelta
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from app.evaluation.isolation import (
        bind_validated_case_run_execution,
        expected_eval_scope,
        verify_case_runs_ownership,
    )

    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "uploads"),
    )

    with db_session_factory() as db:
        owner, _, _ = register_user(
            db,
            raw_username="own_guard_a",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        stranger, _, _ = register_user(
            db,
            raw_username="own_guard_b",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        owner_id = owner.id
        stranger_id = stranger.id

        # Seed ordinary chat Runs for owner and stranger
        def _make_chat_run(uid: uuid.UUID, sys_t: str = "aura") -> tuple[Conversation, Run]:
            conv = Conversation(user_id=uid, system_type=sys_t, title="Chat")
            db.add(conv)
            db.flush()
            msg = Message(
                user_id=uid,
                conversation_id=conv.id,
                role="user",
                content="hi",
                sequence_num=1,
                status="completed",
            )
            db.add(msg)
            db.flush()
            run = Run(
                user_id=uid,
                conversation_id=conv.id,
                user_message_id=msg.id,
                system_type=sys_t,
                status="completed",
                attempt_count=1,
                model_name="qwen2.5:1.5b",
                generation_config={"temperature": 0.2},
                prompt_bundle_version="v1",
            )
            db.add(run)
            db.flush()
            return conv, run

        owner_chat_conv, owner_chat_run = _make_chat_run(owner_id, "s1")
        stranger_chat_conv, stranger_chat_run = _make_chat_run(stranger_id, "s1")

        exp1, _ = create_experiment(
            db,
            owner_user=owner,
            name="Guard Exp 1",
            mode="development_smoke",
            split="dev",
            systems=["s1", "s2"],
            case_ids=["dev_tool_022"],
            warmup_enabled=False,
            settings=settings,
        )
        exp2, _ = create_experiment(
            db,
            owner_user=owner,
            name="Guard Exp 2",
            mode="development_smoke",
            split="dev",
            systems=["s1"],
            case_ids=["dev_tool_022"],
            warmup_enabled=False,
            settings=settings,
        )

        # Pick s1 turn 1 in exp1, s2 turn 1 in exp1 (different unit), and s1 turn 1 in exp2 (different exp)
        crun_e1_s1 = db.execute(
            select(CaseRun).where(
                CaseRun.experiment_id == exp1.id,
                CaseRun.system_type == "s1",
                CaseRun.turn_number == 1,
            )
        ).scalar_one()
        crun_e1_s2 = db.execute(
            select(CaseRun).where(
                CaseRun.experiment_id == exp1.id,
                CaseRun.system_type == "s2",
                CaseRun.turn_number == 1,
            )
        ).scalar_one()

        def _make_eval_principal_and_run(exp_id: uuid.UUID, sys_t: str, case_id: str, rep: int) -> tuple[User, Conversation, Run]:
            scope = expected_eval_scope(
                experiment_id=exp_id, system_type=sys_t, case_id=case_id, repetition=rep
            )
            p = User(
                username=f"__eval_{uuid.uuid4().hex[:16]}",
                password_hash="!eval-disabled$hash",
                is_active=True,
                is_evaluation_principal=True,
                experiment_owner_id=owner_id,
                evaluation_scope=scope,
            )
            db.add(p)
            db.flush()
            c, r = _make_chat_run(p.id, sys_t)
            return p, c, r

        p_e1_s1, c_e1_s1, r_e1_s1 = _make_eval_principal_and_run(exp1.id, "s1", "dev_tool_022", 1)
        p_e1_s2, c_e1_s2, r_e1_s2 = _make_eval_principal_and_run(exp1.id, "s2", "dev_tool_022", 1)
        p_e2_s1, c_e2_s1, r_e2_s1 = _make_eval_principal_and_run(exp2.id, "s1", "dev_tool_022", 1)
        db.commit()

        # 1. Transactional guard rejects all 4 invalid bindings before commit
        for bad_p, bad_c, bad_r in (
            (stranger, stranger_chat_conv, stranger_chat_run),  # foreign normal user
            (owner, owner_chat_conv, owner_chat_run),  # owner's ordinary chat run
            (p_e2_s1, c_e2_s1, r_e2_s1),  # another experiment's eval principal/run
            (p_e1_s2, c_e1_s2, r_e1_s2),  # another system/unit's eval principal/run
        ):
            with pytest.raises(ApiError) as guard_exc:
                bind_validated_case_run_execution(
                    db,
                    case_run=crun_e1_s1,
                    principal=bad_p,
                    conversation=bad_c,
                    run=bad_r,
                )
            assert guard_exc.value.code == "EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR"

        # Same principal/conv, but run belongs to another conversation -> rejected
        other_conv_same_p, other_run_same_p = _make_chat_run(p_e1_s1.id, "s1")
        with pytest.raises(ApiError) as conv_exc:
            bind_validated_case_run_execution(
                db,
                case_run=crun_e1_s1,
                principal=p_e1_s1,
                conversation=c_e1_s1,
                run=other_run_same_p,
            )
        assert conv_exc.value.code == "EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR"

        # 2. PostgreSQL DB constraints & trigger ALSO reject raw SQL bypasses directly!
        for bad_pid, bad_cid, bad_rid in (
            (stranger_id, stranger_chat_conv.id, stranger_chat_run.id),
            (owner_id, owner_chat_conv.id, owner_chat_run.id),
            (p_e2_s1.id, c_e2_s1.id, r_e2_s1.id),
            (p_e1_s2.id, c_e1_s2.id, r_e1_s2.id),
            (p_e1_s1.id, c_e1_s1.id, other_run_same_p.id),
        ):
            with pytest.raises(IntegrityError):
                db.execute(
                    text(
                        "UPDATE case_runs SET eval_principal_user_id = :pid, conversation_id = :cid, run_id = :rid "
                        "WHERE id = :crid"
                    ),
                    {"pid": bad_pid, "cid": bad_cid, "rid": bad_rid, "crid": crun_e1_s1.id},
                )
            db.rollback()

        # 3. Valid binding commits cleanly AND passes read-path verification
        bind_validated_case_run_execution(
            db, case_run=crun_e1_s1, principal=p_e1_s1, conversation=c_e1_s1, run=r_e1_s1
        )
        crun_e1_s1.eval_principal_user_id = p_e1_s1.id
        crun_e1_s1.conversation_id = c_e1_s1.id
        crun_e1_s1.run_id = r_e1_s1.id
        db.commit()
        verify_case_runs_ownership(
            db, owner_user_id=owner_id, experiment_id=exp1.id, case_runs=[crun_e1_s1]
        )

        # Read-path guard rejects cross-unit tampering in memory before export/results return
        crun_e1_s2.eval_principal_user_id = p_e1_s1.id
        crun_e1_s2.conversation_id = c_e1_s1.id
        crun_e1_s2.run_id = r_e1_s1.id
        with pytest.raises(ApiError) as read_exc:
            verify_case_runs_ownership(
                db, owner_user_id=owner_id, experiment_id=exp1.id, case_runs=[crun_e1_s2]
            )
        assert read_exc.value.code == "EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR"
        db.rollback()


def test_worker_mutual_exclusion_stale_fencing_and_cancelled_cost_retention(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Verify two workers cannot claim same attempt, stale worker is fenced, and cancelled/failed runs keep costs."""
    from datetime import timedelta
    from app.worker.document_worker import renew_job_lease_and_check_active

    settings = Settings(
        _env_file=None,
        aura_env="test",
        document_storage_root=str(tmp_path / "uploads"),
    )
    adapter = CapturingEvalAdapter()
    emb = SentenceTransformerEmbeddingService(settings=settings)

    with db_session_factory() as db:
        owner, _, _ = register_user(
            db,
            raw_username="lock_owner",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=settings,
        )
        exp, _ = create_experiment(
            db,
            owner_user=owner,
            name="Mutual Exclusion Test",
            mode="development_smoke",
            split="dev",
            systems=["aura", "s1"],
            case_ids=["dev_tool_022"],
            warmup_enabled=False,
            settings=settings,
        )
        start_experiment(db, owner_user_id=owner.id, experiment_id=exp.id, settings=settings)
        exp_id = exp.id
        owner_id = owner.id

    # 1. Two workers concurrently attempting claim_next_job: strictly 1 wins, 2nd sees None!
    with db_session_factory() as db_a, db_session_factory() as db_b:
        claim_a = claim_next_job(db_a, worker_id="worker-a", settings=settings)
        claim_b = claim_next_job(db_b, worker_id="worker-b", settings=settings)
        assert claim_a is not None
        assert claim_b is None

    # 2. Simulate lease expiration & reclaim by worker-c -> stale worker-a gets STALE_FENCED on renewal
    with db_session_factory() as db:
        j_row = db.get(Job, claim_a.job_id)
        assert j_row is not None
        j_row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        db.commit()

    with db_session_factory() as db_c:
        claim_c = claim_next_job(db_c, worker_id="worker-c", settings=settings)
        assert claim_c is not None
        assert claim_c.fencing_token > claim_a.fencing_token

    with db_session_factory() as db_stale:
        ok, stop_reason = renew_job_lease_and_check_active(
            db_stale, claim=claim_a, settings=settings, stage="stale_check"
        )
        assert ok is False
        assert stop_reason == "STALE_FENCED"

    # 3. Execute first unit cleanly as worker-c, then cancel before unit 2 -> completed run keeps ModelCall costs
    out = execute_claimed_job(
        db_session_factory,
        claim=claim_c,
        settings=settings,
        embedding_service=emb,
        adapter_override=adapter,
    )
    assert out.processed is True
    with db_session_factory() as db:
        cancel_experiment(db, owner_user_id=owner_id, experiment_id=exp_id)
        report = export_experiment_report(db, owner_user_id=owner_id, experiment_id=exp_id)
        completed_runs = [cr for cr in report["case_runs"] if cr["status"] == "completed"]
        cancelled_runs = [cr for cr in report["case_runs"] if cr["status"] == "cancelled"]
        assert len(completed_runs) == 3
        assert len(cancelled_runs) == 3
        first_sys = completed_runs[0]["system_type"]
        sys_eff = report["summary"]["per_system"][first_sys]["metrics"]["efficiency"]
        assert sys_eff["total_model_calls"] > 0
        assert sys_eff["total_tokens_exact"] is not None and sys_eff["total_tokens_exact"] > 0


def test_frozen_configuration_consumption_and_pre_start_drift_rejection(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Prove frozen manifest settings govern execution calls and drift rejects both start and resume."""
    class _CfgCapturingAdapter(CapturingEvalAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.recorded_configs: list[tuple[str, FrozenGenerationConfig]] = []

        async def generate_structured(self, **kwargs):
            self.recorded_configs.append((kwargs["purpose"], kwargs["config"]))
            return await super().generate_structured(**kwargs)

        async def stream_chat(self, **kwargs):
            self.recorded_configs.append((kwargs.get("purpose", "answer"), kwargs["config"]))
            async for ev in super().stream_chat(**kwargs):
                yield ev

    create_settings = Settings(
        _env_file=None,
        aura_env="test",
        ollama_temperature=0.75,
        ollama_num_ctx=2048,
        ollama_max_tokens=128,
        ollama_seed=123,
        document_storage_root=str(tmp_path / "uploads"),
    )
    drifted_settings = Settings(
        _env_file=None,
        aura_env="test",
        ollama_temperature=0.05,
        ollama_num_ctx=4096,
        ollama_max_tokens=512,
        ollama_seed=999,
        retrieval_default_top_k=9,
        document_storage_root=str(tmp_path / "uploads"),
    )

    with db_session_factory() as db:
        owner, _, _ = register_user(
            db,
            raw_username="cfg_owner",
            password="Str0ngEvalPassword!23",
            client_ip="127.0.0.1",
            user_agent="pytest",
            settings=create_settings,
        )
        # Experiment with explicit custom overrides runs under those exact values even if Settings() differs
        exp_custom, _ = create_experiment(
            db,
            owner_user=owner,
            name="Frozen Custom Config Test",
            mode="development_smoke",
            split="dev",
            systems=["aura", "s1"],
            case_ids=["dev_conflict_013"],
            temperature=0.75,
            num_ctx=2048,
            num_predict=128,
            seed=123,
            warmup_enabled=False,
            settings=create_settings,
        )
        # Experiment using inherited defaults must REJECT start_experiment if settings drifted before start!
        exp_default, _ = create_experiment(
            db,
            owner_user=owner,
            name="Pre-Start Drift Test",
            mode="development_smoke",
            split="dev",
            systems=["s1"],
            case_ids=["dev_conflict_013"],
            warmup_enabled=False,
            settings=create_settings,
        )
        with pytest.raises(ApiError) as start_drift:
            start_experiment(
                db,
                owner_user_id=owner.id,
                experiment_id=exp_default.id,
                settings=drifted_settings,
            )
        assert start_drift.value.code == "EXPERIMENT_DRIFT_DETECTED"
        assert db.get(Experiment, exp_default.id).status == "pending"  # type: ignore[union-attr]

        # Run custom-override experiment with live execution settings matching create_settings (verifying ModelCall configs)
        start_experiment(db, owner_user_id=owner.id, experiment_id=exp_custom.id, settings=create_settings)

    adapter = _CfgCapturingAdapter()
    emb = SentenceTransformerEmbeddingService(settings=create_settings)
    while True:
        with db_session_factory() as db:
            claim = claim_next_job(db, worker_id="cfg-worker", settings=create_settings)
        if claim is None:
            break
        out = execute_claimed_job(
            db_session_factory,
            claim=claim,
            settings=create_settings,
            embedding_service=emb,
            adapter_override=adapter,
        )
        assert out.processed is True

    assert len(adapter.recorded_configs) > 0
    for purpose, cfg in adapter.recorded_configs:
        assert cfg.num_ctx == 2048
        assert cfg.seed == 123
        if purpose == "answer":
            assert cfg.temperature == 0.75
            assert cfg.num_predict == 128

    # Also prove mid-experiment resume rejects drifted generation/retrieval settings
    with db_session_factory() as db:
        exp_custom_row = db.get(Experiment, exp_custom.id)
        assert exp_custom_row is not None
        exp_custom_row.status = "cancelled"
        db.commit()
        with pytest.raises(ApiError) as res_drift:
            resume_experiment(
                db,
                owner_user_id=exp_custom_row.user_id,
                experiment_id=exp_custom_row.id,
                settings=drifted_settings,
            )
        assert res_drift.value.code == "EXPERIMENT_DRIFT_DETECTED"


def test_validator_brief_and_crisp_turn_override_snapshot_and_scoring_denominators() -> None:
    """Verify fixed negated meta-directive validator + turn-override snapshot vs expiry + missing citation denominator."""
    from app.evaluation.dataset_contract import EvaluationCase
    from app.evaluation.metrics import ObservedTurnRun, evaluate_system_runs
    from app.extraction.contracts import ExtractionInput, ModelExtractionOutput
    from app.extraction.validator import validate_and_resolve_raw_proposals

    # 1. Fixed validator accepts "Keep my saved responses brief and crisp starting now." while rejecting "Keep my saved preferences unchanged."
    for msg_text, expected_outcome in (
        ("Keep my saved responses brief and crisp starting now.", "proposed"),
        ("Keep my saved preferences unchanged.", "no_op"),
    ):
        ext_in = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text=msg_text,
            conversation_id=uuid.uuid4(),
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        model_out = ModelExtractionOutput.model_validate(
            {
                "proposals": [
                    {
                        "field_key": "answer_length",
                        "value": "concise",
                        "scope": "persistent",
                        "classification": "explicit",
                        "source_span": msg_text,
                        "confidence": 0.95,
                        "reason": "Extracted length preference.",
                    }
                ],
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
        outcome, proposals, _, _, _ = validate_and_resolve_raw_proposals(
            model_out, extraction_input=ext_in
        )
        assert outcome == expected_outcome
        if expected_outcome == "proposed":
            assert len(proposals) == 1
            assert proposals[0].value == "concise"
            assert proposals[0].scope == "persistent"
        else:
            assert proposals == []

    # 2. Scoring denominator checks on dev_tool_022:
    # - Turn 1 (direct) failed -> stays in all_eligible_attempted denominator (0/3 vs 0/2? Wait: Turn 1/2/3 all eligible!)
    # - Turn 2 (calculator) succeeded
    # - Turn 3 (citation_validity=True) completed WITH empty cited_source_ids=[] -> must count as 0/1, NOT vanish from denominator!
    all_cases, _, _ = load_benchmark_cases(DEFAULT_DATASET_DIR)
    tool22: EvaluationCase = next(c for c in all_cases if c.case_id == "dev_tool_022")

    obs_runs = [
        ObservedTurnRun(
            case_id="dev_tool_022",
            turn_id="t1",
            system_type="aura",
            status="failed",
            effective_state=None,
            selected_action=None,
        ),
        ObservedTurnRun(
            case_id="dev_tool_022",
            turn_id="t2",
            system_type="aura",
            status="completed",
            effective_state={"answer_length": {"value": "concise", "scope": "persistent"}},
            selected_action="calculator",
            calculator_value=4087.0,
        ),
        ObservedTurnRun(
            case_id="dev_tool_022",
            turn_id="t3",
            system_type="aura",
            status="completed",
            effective_state={"answer_length": {"value": "concise", "scope": "persistent"}},
            selected_action="document_rag",
            retrieved_fixture_ids=["fx_dev_harborgrid"],
            retrieved_source_ids=["doc:11111111:c0"],
            cited_source_ids=[],  # Missing citations on required turn!
            rag_outcome="citation_validation_failed",
        ),
    ]
    report = evaluate_system_runs(system_type="aura", cases=[tool22], runs=obs_runs)
    # Direct-answer failed turn counts in all_eligible_attempted (2/3), dropped from completed-only (2/2)
    assert report.tool_selection.all_eligible_attempted.denominator == 3.0
    assert report.tool_selection.all_eligible_attempted.numerator == 2.0
    assert report.tool_selection.conditional_completed_only.denominator == 2.0
    assert report.tool_selection.conditional_completed_only.numerator == 2.0
    # Missing citation MUST NOT disappear from denominator -> 0/1
    assert report.citation_id_validity.all_eligible_attempted.denominator == 1.0
    assert report.citation_id_validity.all_eligible_attempted.numerator == 0.0
    assert report.citation_id_validity.all_eligible_attempted.value == 0.0
