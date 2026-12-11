"""Module 9 live five-system smoke comparison harness (NOT final research evaluation).

Replays an identical 6-turn script serially across fresh conversations on S1, S2, S3, S4, and AURA
against real PostgreSQL + pgvector, real CPU all-MiniLM-L6-v2 embeddings, and real Ollama qwen2.5:1.5b.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "apps" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config as AlembicConfig  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.core.config import Settings, get_settings  # noqa: E402
from app.db.models import Document, Message, ModelCall, Run, User  # noqa: E402
from app.db.session import create_db_engine  # noqa: E402
from app.models.coordinator import PostgresInferenceCoordinator  # noqa: E402
from app.models.ollama_adapter import ChatMessage, FrozenGenerationConfig, OllamaAdapter  # noqa: E402
from app.retrieval.embeddings import SentenceTransformerEmbeddingService  # noqa: E402
from app.services.account_controls import delete_account_permanently, update_user_controls  # noqa: E402
from app.services.auth import hash_password  # noqa: E402
from app.services.chat_orchestrator import submit_aura_turn  # noqa: E402
from app.services.document_storage import build_storage_path  # noqa: E402
from app.services.state_manager import create_or_update_manual_preference  # noqa: E402
from app.worker.document_worker import claim_next_job, execute_claimed_job  # noqa: E402

SYSTEM_ORDER = ["s1", "s2", "s3", "s4", "aura"]

INITIAL_PROFILE = {
    "answer_length": "concise",
    "knowledge_level": "intermediate",
    "language": "en",
    "example_style": "code_first",
    "notes": "Keep initial responses concise and code-oriented.",
}

SHARED_DOC_FILENAME = "aura_runtime_notes.md"
SHARED_DOC_CONTENT = (
    b"# AURA Runtime Architecture Notes\n\n"
    b"PostgreSQL with pgvector runs locally on port 5433.\n"
    b"Ollama serves local models at 127.0.0.1:11434.\n"
    b"The development embedding model is all-MiniLM-L6-v2 with 384 dimensions on CPU.\n"
)

SCRIPTED_TURNS = [
    {
        "turn_id": "turn_1_memory_seed",
        "kind": "distractor_and_memory_fact",
        "content": "Project note for later: the staging cache TTL is 90 seconds and uses Redis cluster.",
        "use_document": False,
    },
    {
        "turn_id": "turn_2_persistent_preference",
        "kind": "persistent_preference_change",
        "content": "From now on, keep answers detailed instead of short, and use practical real-world examples.",
        "use_document": False,
    },
    {
        "turn_id": "turn_3_prior_context_followup",
        "kind": "followup_needing_prior_context",
        "content": "What staging cache TTL and backend did I specify earlier?",
        "use_document": False,
    },
    {
        "turn_id": "turn_4_calculator",
        "kind": "arithmetic_calculator",
        "content": "Calculate (18 * 42) + 75.",
        "use_document": False,
    },
    {
        "turn_id": "turn_5_document_rag",
        "kind": "document_rag",
        "content": "According to the document, which port does PostgreSQL use?",
        "use_document": True,
        "expect_answerable": True,
    },
    {
        "turn_id": "turn_5b_document_unanswerable",
        "kind": "document_rag_unanswerable",
        "content": "According to aura_runtime_notes.md, what is the root database password?",
        "use_document": True,
        "expect_answerable": False,
    },
    {
        "turn_id": "turn_6_profile_stability",
        "kind": "profile_vs_persistent_check",
        "content": "Explain binary search briefly.",
        "use_document": False,
        "edit_s4_after_turn_5": True,
    },
]


def _derive_smoke_db_url(base_settings: Settings) -> str:
    override = os.environ.get("AURA_SMOKE_DATABASE_URL") or os.environ.get("AURA_TEST_DATABASE_URL")
    if override:
        return override
    url = base_settings.sqlalchemy_database_url
    return url.rsplit("/", 1)[0] + "/aura_test_db"


async def _warmup_models(settings: Settings, engine, warmup_user_id: uuid.UUID) -> dict[str, Any]:
    coord = PostgresInferenceCoordinator(engine_provider=lambda: engine)
    adapter = OllamaAdapter(settings=settings, coordinator=coord)
    try:
        cfg = FrozenGenerationConfig.from_settings(
            settings,
            model_override=settings.ollama_dev_model,
            max_tokens_override=16,
            temperature_override=0.0,
        )
        res = await adapter.generate_text(
            user_id=warmup_user_id,
            messages=[ChatMessage(role="user", content="Reply with OK.")],
            purpose="diagnostic",
            config=cfg,
            schema_or_prompt_version="warmup-v1",
            settings=settings,
        )
        emb = SentenceTransformerEmbeddingService(settings=settings)
        _ = emb.encode_texts_sync(["warmup vector text"])
        return {
            "ollama_model": settings.ollama_dev_model,
            "ollama_digest": res.final_telemetry.model_digest if res.final_telemetry else None,
            "warmup_latency_ms": res.final_telemetry.latency_ms if res.final_telemetry else None,
            "embedding_model": emb.metadata.model_name,
            "embedding_revision": emb.metadata.revision,
        }
    finally:
        await adapter.aclose()


def _drain_worker_jobs(session_factory, settings: Settings, emb: SentenceTransformerEmbeddingService) -> None:
    for _ in range(16):
        with session_factory() as db:
            claim = claim_next_job(db, worker_id="smoke-eval-worker", settings=settings)
        if claim is None:
            break
        execute_claimed_job(
            session_factory,
            claim=claim,
            settings=settings,
            embedding_service=emb,
        )


def run_smoke_comparison() -> dict[str, Any]:
    base_settings = get_settings()
    smoke_db_url = _derive_smoke_db_url(base_settings)
    prev_alembic_url = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = smoke_db_url
    try:
        cfg = AlembicConfig(str(_API_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(_API_ROOT / "app" / "db" / "migrations"))
        cfg.set_main_option("sqlalchemy.url", smoke_db_url)
        command.upgrade(cfg, "head")
    finally:
        if prev_alembic_url is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = prev_alembic_url

    with tempfile.TemporaryDirectory(prefix="aura_smoke_docs_") as tmp_dir:
        settings = Settings(
            _env_file=None,
            database_url=smoke_db_url,
            ollama_base_url=base_settings.ollama_base_url,
            ollama_dev_model=base_settings.ollama_dev_model,
            ollama_active_model=base_settings.ollama_dev_model,
            ollama_experiment_model=base_settings.ollama_experiment_model,
            ollama_temperature=base_settings.ollama_temperature,
            ollama_num_ctx=base_settings.ollama_num_ctx,
            ollama_max_tokens=base_settings.ollama_max_tokens,
            ollama_seed=base_settings.ollama_seed,
            document_storage_root=tmp_dir,
            auth_session_cookie_secure=False,
        )
        engine = create_db_engine(settings, url_override=smoke_db_url)
        session_factory: sessionmaker[Session] = sessionmaker(
            bind=engine, autoflush=False, expire_on_commit=False
        )
        emb = SentenceTransformerEmbeddingService(settings=settings)
        emb.encode_texts_sync(["preload embedding"])

        demo_password = "SmokeHarnessPassword123!"
        created_users: list[tuple[uuid.UUID, str]] = []
        warmup_uname = f"smoke_warmup_{uuid.uuid4().hex[:6]}"
        with session_factory() as db:
            w_user = User(
                username=warmup_uname,
                password_hash=hash_password(demo_password, settings),
                s4_profile_json=dict(INITIAL_PROFILE),
            )
            db.add(w_user)
            db.commit()
            db.refresh(w_user)
            warmup_user_id = w_user.id
        created_users.append((warmup_user_id, warmup_uname))

        warmup_info = asyncio.run(_warmup_models(settings, engine, warmup_user_id))

        system_reports: dict[str, Any] = {}

        try:
            for sys_id in SYSTEM_ORDER:
                uname = f"smoke_{sys_id}_{uuid.uuid4().hex[:6]}"
                with session_factory() as db:
                    user = User(
                        username=uname,
                        password_hash=hash_password(demo_password, settings),
                        s4_profile_json=dict(INITIAL_PROFILE),
                    )
                    db.add(user)
                    db.commit()
                    db.refresh(user)
                    user_id = user.id
                created_users.append((user_id, uname))

                # Matched initial profile setup:
                # - AURA starts with persistent manual StateItems matching INITIAL_PROFILE
                # - S4 automatically snapshots user.s4_profile_json on conversation creation
                if sys_id == "aura":
                    with session_factory() as db:
                        for key in ("answer_length", "knowledge_level", "language", "example_style"):
                            create_or_update_manual_preference(
                                db,
                                user_id=user_id,
                                field_key=key,
                                value=INITIAL_PROFILE[key],
                                scope="persistent",
                                change_reason="Matched initial smoke-comparison profile",
                            )
                        db.commit()

                # Store and ingest identical document for this isolated account
                doc_uuid = uuid.uuid4()
                doc_abs = build_storage_path(
                    settings=settings,
                    user_id=user_id,
                    document_id=doc_uuid,
                    extension=".md",
                )
                doc_abs.write_bytes(SHARED_DOC_CONTENT)
                sha = hashlib.sha256(SHARED_DOC_CONTENT).hexdigest()
                with session_factory() as db:
                    doc = Document(
                        id=doc_uuid,
                        user_id=user_id,
                        filename=SHARED_DOC_FILENAME,
                        mime_type="text/markdown",
                        size_bytes=len(SHARED_DOC_CONTENT),
                        content_hash=sha,
                        storage_uri=str(doc_abs),
                        status="uploading",
                        active_version=0,
                        target_version=1,
                    )
                    db.add(doc)
                    db.flush()
                    from app.db.models import Job

                    db.add(
                        Job(
                            user_id=user_id,
                            job_type="ingest_document",
                            document_id=doc.id,
                            payload_json={"document_id": str(doc.id), "target_version": 1},
                            status="pending",
                            stage="queued",
                            attempts=0,
                            max_attempts=settings.worker_max_attempts,
                            fencing_token=0,
                        )
                    )
                    db.commit()
                    doc_id = doc.id
                _drain_worker_jobs(session_factory, settings, emb)

                conv_id: uuid.UUID | None = None
                turn_records: list[dict[str, Any]] = []
                sys_prompt_tokens = 0
                sys_completion_tokens = 0
                sys_total_tokens = 0
                sys_latency_ms = 0
                sys_incomplete = 0

                for t_spec in SCRIPTED_TURNS:
                    if t_spec.get("edit_s4_after_turn_5") and sys_id == "s4":
                        with session_factory() as db:
                            u_row = db.get(User, user_id)
                            assert u_row is not None
                            update_user_controls(
                                db,
                                user=u_row,
                                update_s4_profile=True,
                                s4_profile_json={
                                    "answer_length": "detailed",
                                    "knowledge_level": "expert",
                                    "language": "en",
                                    "example_style": "mathematical",
                                    "notes": "POST_CREATION_SETTINGS_EDIT_SHOULD_NOT_APPLY",
                                },
                            )

                    with session_factory() as db:
                        user_row = db.get(User, user_id)
                        assert user_row is not None
                        accepted = submit_aura_turn(
                            db,
                            user=user_row,
                            settings=settings,
                            content=t_spec["content"],
                            conversation_id=conv_id,
                            system_type=sys_id,
                            selected_document_ids=[doc_id] if t_spec["use_document"] else [],
                            idempotency_key=f"{sys_id}-{t_spec['turn_id']}-{uuid.uuid4().hex[:8]}",
                        )
                        conv_id = accepted.conversation.id
                        run_id = accepted.run_id

                    _drain_worker_jobs(session_factory, settings, emb)

                    with session_factory() as db:
                        run_row = db.execute(select(Run).where(Run.id == run_id)).scalar_one()
                        asst_row = (
                            db.get(Message, run_row.assistant_message_id)
                            if run_row.assistant_message_id
                            else None
                        )
                        call_rows = list(
                            db.execute(
                                select(ModelCall)
                                .where(ModelCall.run_id == run_row.id)
                                .order_by(ModelCall.attempt_number.asc())
                            ).scalars()
                        )
                        sys_prompt_tokens += int(run_row.prompt_tokens or 0)
                        sys_completion_tokens += int(run_row.completion_tokens or 0)
                        sys_total_tokens += int(run_row.total_tokens or 0)
                        sys_latency_ms += int(run_row.latency_ms or 0)
                        if not run_row.accounting_complete:
                            sys_incomplete += 1

                        doc_verif: dict[str, Any] | None = None
                        if t_spec["use_document"]:
                            t_res_list = list(run_row.tool_results or [])
                            rag_res = (t_res_list[0].get("result") or {}) if t_res_list else {}
                            matches = list(rag_res.get("matches") or [])
                            retrieved_ids = [str(m.get("source_id")) for m in matches if m.get("source_id")]
                            cited_ids = list(rag_res.get("cited_source_ids") or [])
                            rag_repair_cnt = 1 if rag_res.get("citation_repair_attempted") else 0
                            total_repair_cnt = sum(1 for c in call_rows if c.purpose == "repair")
                            # Verify source-viewer provenance lookup for each validated citation
                            from app.db.models import DocumentChunk
                            from app.retrieval.config import make_chunk_source_id

                            viewer_checks: list[dict[str, Any]] = []
                            for m in matches:
                                sid_m = str(m.get("source_id") or "")
                                if sid_m not in cited_ids:
                                    continue
                                chk_id = m.get("chunk_id")
                                chk_row = db.get(DocumentChunk, uuid.UUID(str(chk_id))) if chk_id else None
                                viewer_ok = bool(
                                    chk_row is not None
                                    and chk_row.user_id == user_id
                                    and make_chunk_source_id(
                                        document_id=chk_row.document_id, chunk_index=chk_row.chunk_index
                                    )
                                    == sid_m
                                    and chk_row.chunk_text.strip() != ""
                                )
                                viewer_checks.append(
                                    {
                                        "source_id": sid_m,
                                        "chunk_id": str(chk_id),
                                        "viewer_verified": viewer_ok,
                                        "document_title": m.get("document_title"),
                                    }
                                )
                            out_txt = asst_row.content if asst_row else ""
                            expect_ans = bool(t_spec.get("expect_answerable", True))
                            if expect_ans:
                                factual_ok = (
                                    "5433" in out_txt
                                    and len(cited_ids) >= 1
                                    and set(cited_ids).issubset(set(retrieved_ids))
                                    and all(v["viewer_verified"] for v in viewer_checks)
                                )
                            else:
                                factual_ok = (
                                    len(cited_ids) == 0
                                    and rag_res.get("rag_outcome")
                                    in ("evidence_insufficient_for_question", "no_relevant_evidence_retrieved")
                                    and run_row.status == "completed"
                                )
                            doc_verif = {
                                "retrieved_source_ids": retrieved_ids,
                                "generated_answer": out_txt,
                                "validated_citations": cited_ids,
                                "source_viewer_checks": viewer_checks,
                                "factual_support_check": factual_ok,
                                "repair_count": rag_repair_cnt,
                                "total_run_repair_calls": total_repair_cnt,
                                "rag_outcome": rag_res.get("rag_outcome"),
                                "failure_reason_code": rag_res.get("failure_reason_code"),
                                "invalid_citations_detected": rag_res.get("invalid_citations_detected") or [],
                                "final_run_status": run_row.status,
                            }

                        turn_records.append(
                            {
                                "turn_id": t_spec["turn_id"],
                                "kind": t_spec["kind"],
                                "input": t_spec["content"],
                                "run_id": str(run_row.id),
                                "status": run_row.status,
                                "done_reason": run_row.done_reason,
                                "output": asst_row.content if asst_row else "",
                                "is_truncated": bool(asst_row.is_truncated) if asst_row else False,
                                "model_name": run_row.model_name,
                                "model_digest": run_row.model_digest,
                                "generation_config": run_row.generation_config,
                                "prompt_bundle_version": run_row.prompt_bundle_version,
                                "action": (run_row.plan_record or {}).get("action"),
                                "tool_name": (run_row.plan_record or {}).get("tool_name"),
                                "tool_results": run_row.tool_results,
                                "document_verification": doc_verif,
                                "retrieval_result": run_row.retrieval_result_json,
                                "effective_state_snapshot": run_row.effective_state_snapshot,
                                "context_budget": run_row.context_budget_json,
                                "prompt_tokens": run_row.prompt_tokens,
                                "completion_tokens": run_row.completion_tokens,
                                "total_tokens": run_row.total_tokens,
                                "accounting_complete": run_row.accounting_complete,
                                "latency_ms": run_row.latency_ms,
                                "error_code": run_row.error_code,
                                "error_message": run_row.error_message,
                                "model_calls": [
                                    {
                                        "attempt": c.attempt_number,
                                        "purpose": c.purpose,
                                        "status": c.status,
                                        "done_reason": c.done_reason,
                                        "prompt_tokens": c.prompt_tokens,
                                        "completion_tokens": c.completion_tokens,
                                        "total_tokens": c.total_tokens,
                                        "latency_ms": c.latency_ms,
                                    }
                                    for c in call_rows
                                ],
                            }
                        )

                system_reports[sys_id] = {
                    "system_type": sys_id,
                    "turns_executed": len(turn_records),
                    "total_prompt_tokens": sys_prompt_tokens,
                    "total_completion_tokens": sys_completion_tokens,
                    "total_tokens": sys_total_tokens,
                    "total_latency_ms": sys_latency_ms,
                    "incomplete_runs": sys_incomplete,
                    "turns": turn_records,
                }
        finally:
            for uid, _ in created_users:
                try:
                    with session_factory() as db:
                        delete_account_permanently(
                            db, user_id=uid, password=demo_password, settings=settings
                        )
                except Exception:
                    pass
            engine.dispose()

    report = {
        "schema_version": "dev-baselines-smoke-v2.0.0",
        "disclaimer": "Module 9 small live smoke comparison v2 (canonical RAG citations + unanswerable check); NOT final held-out research evaluation.",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "system_order": SYSTEM_ORDER,
        "initial_profile_seeding": {
            "profile": INITIAL_PROFILE,
            "aura_method": "Manual persistent StateItems seeded before turn 1.",
            "s4_method": "User.s4_profile_json snapshotted immutably onto Conversation at conversation creation.",
            "s1_s2_s3_method": "No initial user profile seeded.",
        },
        "warmup": warmup_info,
        "systems": system_reports,
    }
    out_path = _REPO_ROOT / "datasets" / "dev_baselines_smoke_v2_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    result = run_smoke_comparison()
    print(f"SMOKE_HARNESS_OK systems={list(result['systems'].keys())}")
    for sid, sdata in result["systems"].items():
        print(
            f"  {sid}: turns={sdata['turns_executed']} total_tokens={sdata['total_tokens']} "
            f"latency_ms={sdata['total_latency_ms']} incomplete={sdata['incomplete_runs']}"
        )
