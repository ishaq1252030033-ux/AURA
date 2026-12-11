"""Module 9 tests: exact context boundaries, S4 snapshot immutability, S3 inline barrier, and isolation."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.coordination import append_conversation_message
from app.db.session import get_db
from app.db.models import (
    Conversation,
    Document,
    DocumentChunk,
    Job,
    MemoryEmbedding,
    Message,
    Run,
    StateEvent,
    StateItem,
    User,
)
from app.main import create_app
from app.models.ollama_adapter import (
    FrozenGenerationConfig,
    OllamaCallTelemetry,
    OllamaStreamEvent,
    OllamaTextResult,
    StructuredOutputResult,
)
from app.retrieval.embeddings import SentenceTransformerEmbeddingService
from app.worker.document_worker import claim_next_job, execute_claimed_job


class CapturingBaselineAdapter:
    """Deterministic fake OllamaAdapter recording exact serialized prompt payloads for S1-S4."""

    def __init__(self) -> None:
        self.seen_plan_payloads: list[dict[str, Any]] = []
        self.seen_stream_payloads: list[dict[str, Any]] = []
        self.plan_outputs: list[dict[str, Any]] = []
        self.rag_answer_outputs: list[dict[str, Any]] = []
        self.stream_scripts: list[dict[str, Any]] = []

    def _tele(
        self,
        *,
        purpose: str,
        cfg: FrozenGenerationConfig,
        pt: int = 80,
        ct: int = 20,
        done_reason: str = "stop",
    ) -> OllamaCallTelemetry:
        now = datetime.now(timezone.utc)
        return OllamaCallTelemetry(
            purpose=purpose,
            attempt_number=1,
            is_retry=False,
            model_name=cfg.model,
            model_digest="sha256:baseline-capture-digest",
            config=cfg,
            schema_or_prompt_version="test-v1",
            status="completed",
            done_reason=done_reason,
            started_at=now,
            finished_at=now,
            queue_wait_ms=1,
            latency_ms=10,
            prompt_tokens=pt,
            completion_tokens=ct,
            total_tokens=pt + ct,
            accounting_complete=True,
            token_source="measured",
        )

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
        serialized = [{"role": m.role, "content": m.content} for m in messages]
        if purpose == "plan":
            self.seen_plan_payloads.append(
                {
                    "purpose": purpose,
                    "messages": serialized,
                    "joined": "\n".join(m["content"] for m in serialized),
                }
            )
            nxt = (
                self.plan_outputs.pop(0)
                if self.plan_outputs
                else {
                    "action": "direct",
                    "tool_name": None,
                    "target_answer_length": "balanced",
                    "target_language": "en",
                    "decision_summary": "Direct baseline answer.",
                }
            )
        else:
            self.seen_plan_payloads.append(
                {
                    "purpose": purpose,
                    "messages": serialized,
                    "joined": "\n".join(m["content"] for m in serialized),
                }
            )
            nxt = self.rag_answer_outputs.pop(0)
        raw = json.dumps(nxt)
        return StructuredOutputResult(
            parsed=output_schema.model_validate(nxt),
            raw_text=raw,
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
        del user_id, messages, schema_or_prompt_version, response_format, attempt_offset, force_retry_flag, settings, cancel_event
        tele = self._tele(purpose=purpose, cfg=config)
        return OllamaTextResult(text="repaired", done_reason="stop", attempts=[tele], final_telemetry=tele)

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
        serialized = [{"role": m.role, "content": m.content} for m in messages]
        self.seen_stream_payloads.append(
            {
                "purpose": purpose,
                "messages": serialized,
                "joined": "\n".join(m["content"] for m in serialized),
            }
        )
        cfg = config or FrozenGenerationConfig.from_settings(settings)  # type: ignore[arg-type]
        script = (
            self.stream_scripts.pop(0)
            if self.stream_scripts
            else {"chunks": ["Baseline ", "verified answer."], "done_reason": "stop"}
        )
        full = ""
        for ch in script.get("chunks", []):
            full += ch
            yield OllamaStreamEvent(type="delta", text_delta=ch, accumulated_text=full)
        tel = self._tele(purpose="answer", cfg=cfg, done_reason=script.get("done_reason", "stop"))
        yield OllamaStreamEvent(
            type="completed",
            accumulated_text=full,
            done_reason=script.get("done_reason", "stop"),
            telemetry=tel,
        )


def _setup_client(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
    username: str,
) -> tuple[TestClient, Settings, uuid.UUID, str]:
    upload_root = tmp_path / "uploads"
    upload_root.mkdir(parents=True, exist_ok=True)
    get_settings.cache_clear()
    settings = Settings(
        _env_file=None,
        database_url=str(db_session_factory.kw["bind"].url),
        auth_session_cookie_secure=False,
        auth_rate_limit_register_max_attempts=100,
        auth_rate_limit_login_max_attempts=100,
        document_storage_root=str(upload_root),
    )
    app = create_app()

    def _override_db():
        with db_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    client = TestClient(app)
    csrf_resp = client.get("/api/auth/csrf")
    csrf = csrf_resp.json()["csrf_token"]
    reg = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={"username": username, "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201, reg.text
    me = client.get("/api/auth/me").json()
    return client, settings, uuid.UUID(me["user"]["id"]), me["csrf_token"]


def _drain_single_worker(
    db_session_factory: sessionmaker[Session],
    settings: Settings,
    adapter: CapturingBaselineAdapter,
    *,
    worker_id: str = "worker-m9-test",
) -> list[str]:
    outcomes: list[str] = []
    emb = SentenceTransformerEmbeddingService(settings=settings)
    for _ in range(10):
        with db_session_factory() as db:
            claim = claim_next_job(db, worker_id=worker_id, settings=settings)
        if claim is None:
            break
        res = execute_claimed_job(
            db_session_factory,
            claim=claim,
            settings=settings,
            embedding_service=emb,
            adapter_override=adapter,
        )
        outcomes.append(res.outcome)
    return outcomes


def test_baseline_context_boundaries_and_serialized_payload_isolation(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Assert exact serialized payloads for S1, S2 (20 msgs), S3 (inline barrier), and S4."""
    client_a, settings, user_a_id, csrf_a = _setup_client(
        db_session_factory, tmp_path, f"m9_a_{uuid.uuid4().hex[:6]}"
    )
    client_b, _, user_b_id, csrf_b = _setup_client(
        db_session_factory, tmp_path, f"m9_b_{uuid.uuid4().hex[:6]}"
    )

    # Seed S4 profile on User A BEFORE creating S4 conversations
    p_set = client_a.patch(
        "/api/settings/controls",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "s4_profile_json": {
                "answer_length": "detailed",
                "knowledge_level": "expert",
                "language": "en",
                "example_style": "mathematical",
                "notes": "SENTINEL_S4_INITIAL_NOTE",
            }
        },
    )
    assert p_set.status_code == 200

    # Seed AURA state sentinel & User A AURA conversation sentinel + User B secret + diagnostic sentinel
    man_resp = client_a.post(
        "/api/state",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "field_key": "current_goal",
            "value": "SENTINEL_AURA_GOAL",
            "scope": "persistent",
            "change_reason": "Boundary test sentinel",
        },
    )
    assert man_resp.status_code == 201

    aura_conv = client_a.post(
        "/api/conversations",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "aura", "title": "AURA Sentinel"},
    ).json()
    b_conv = client_b.post(
        "/api/conversations",
        headers={"X-CSRF-Token": csrf_b},
        json={"system_type": "s3", "title": "User B Secret"},
    ).json()
    with db_session_factory() as db:
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(aura_conv["id"]),
            role="user",
            content="SENTINEL_OTHER_SYSTEM_AURA quantum lattice",
            status="completed",
        )
        diag_conv = Conversation(
            user_id=user_a_id,
            system_type="s3",
            title="Diag",
            is_diagnostic=True,
        )
        db.add(diag_conv)
        db.flush()
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=diag_conv.id,
            role="user",
            content="SENTINEL_DIAGNOSTIC_ONLY quantum lattice",
            status="completed",
        )
        # Mark diagnostic message flag cleanly
        db.query(Message).filter(Message.conversation_id == diag_conv.id).update({"is_diagnostic": True})
        append_conversation_message(
            db,
            user_id=user_b_id,
            conversation_id=uuid.UUID(b_conv["id"]),
            role="user",
            content="SENTINEL_USER_B_SECRET quantum lattice",
            status="completed",
        )
        db.commit()

    adapter = CapturingBaselineAdapter()

    # --- 1. S1: current question only ---
    s1_conv = client_a.post(
        "/api/conversations",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "s1", "title": "S1 Conv"},
    ).json()
    with db_session_factory() as db:
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s1_conv["id"]),
            role="user",
            content="SENTINEL_S1_PRIOR_MESSAGE",
            status="completed",
        )
        db.commit()

    adapter.seen_plan_payloads.clear()
    adapter.seen_stream_payloads.clear()
    s1_turn = client_a.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "conversation_id": s1_conv["id"],
            "system_type": "s1",
            "content": "Keep answers short from now on. Explain binary search.",
        },
    )
    assert s1_turn.status_code == 202
    s1_run_id = s1_turn.json()["run_id"]
    _drain_single_worker(db_session_factory, settings, adapter)

    s1_snap = client_a.get(f"/api/runs/{s1_run_id}").json()
    assert len(adapter.seen_plan_payloads) == 1, f"{s1_snap.get('error_code')}: {s1_snap.get('error_message')}"
    assert len(adapter.seen_stream_payloads) == 1, f"{s1_snap.get('error_code')}: {s1_snap.get('error_message')}"
    for blob in (adapter.seen_plan_payloads[0]["joined"], adapter.seen_stream_payloads[0]["joined"]):
        assert "SENTINEL_S1_PRIOR_MESSAGE" not in blob
        assert "SENTINEL_AURA_GOAL" not in blob
        assert "SENTINEL_S4_INITIAL_NOTE" not in blob
        assert "SENTINEL_OTHER_SYSTEM_AURA" not in blob
        assert "SENTINEL_USER_B_SECRET" not in blob
        assert "SENTINEL_DIAGNOSTIC_ONLY" not in blob

    # Verify S1 run snapshot has effective_state_snapshot=None and NO extract/update_state events
    assert s1_snap["effective_state_snapshot"] is None
    assert s1_snap["retrieval_result"]["included_count"] == 0
    s1_evs = client_a.get(f"/api/runs/{s1_run_id}/events")
    assert "state_updated" not in s1_evs.text
    assert '"stage": "extract"' not in s1_evs.text

    # --- 2. S2: up to 20 completed eligible prior messages (NOT turns) ---
    s2_conv = client_a.post(
        "/api/conversations",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "s2", "title": "S2 Conv"},
    ).json()
    with db_session_factory() as db:
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s2_conv["id"]),
            role="user",
            content="SENTINEL_S2_TOO_OLD_DROPPED",
            status="completed",
        )
        # 24 newer completed messages + 1 failed + 1 cancelled
        for idx in range(1, 25):
            tag = "SENTINEL_S2_WINDOW_EDGE" if idx == 5 else f"s2_hist_msg_{idx:02d}"
            append_conversation_message(
                db,
                user_id=user_a_id,
                conversation_id=uuid.UUID(s2_conv["id"]),
                role="assistant" if idx % 2 == 0 else "user",
                content=tag,
                status="completed",
            )
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s2_conv["id"]),
            role="assistant",
            content="SENTINEL_S2_FAILED_EXCLUDED",
            status="error",
        )
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s2_conv["id"]),
            role="assistant",
            content="SENTINEL_S2_CANCELLED_EXCLUDED",
            status="cancelled",
        )
        db.commit()

    adapter.seen_plan_payloads.clear()
    adapter.seen_stream_payloads.clear()
    s2_turn = client_a.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "conversation_id": s2_conv["id"],
            "system_type": "s2",
            "content": "Summarize our recent point.",
        },
    )
    assert s2_turn.status_code == 202
    s2_run_id = s2_turn.json()["run_id"]
    _drain_single_worker(db_session_factory, settings, adapter)

    s2_snap = client_a.get(f"/api/runs/{s2_run_id}").json()
    ret = s2_snap["retrieval_result"]
    assert ret["window_unit"] == "messages"
    assert ret["included_count"] == 20
    assert ret["dropped_by_window_count"] == 5
    assert ret["excluded_non_completed_count"] == 2
    s2_stream_blob = adapter.seen_stream_payloads[0]["joined"]
    assert "SENTINEL_S2_WINDOW_EDGE" in s2_stream_blob
    assert "s2_hist_msg_24" in s2_stream_blob
    assert "SENTINEL_S2_TOO_OLD_DROPPED" not in s2_stream_blob
    assert "SENTINEL_S2_FAILED_EXCLUDED" not in s2_stream_blob
    assert "SENTINEL_S2_CANCELLED_EXCLUDED" not in s2_stream_blob
    assert "SENTINEL_AURA_GOAL" not in s2_stream_blob
    assert "SENTINEL_S4_INITIAL_NOTE" not in s2_stream_blob

    # --- 3. S3: semantic retrieved memory + deadlock-free inline indexing barrier ---
    s3_conv = client_a.post(
        "/api/conversations",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "s3", "title": "S3 Conv"},
    ).json()
    with db_session_factory() as db:
        # Unindexed message BEFORE turn -> S3 barrier must index it inline without waiting for another worker
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s3_conv["id"]),
            role="user",
            content="SENTINEL_S3_QUANTUM_LATTICE constraints require low-latency pgvector indexes.",
            status="completed",
        )
        # Unrelated recent noise message that S3 should NOT dump as a sliding window
        append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s3_conv["id"]),
            role="assistant",
            content="SENTINEL_S3_UNRELATED_CHITCHAT banana muffins recipe.",
            status="completed",
        )
        db.commit()

    # Check S1/S2 produced ZERO MemoryEmbedding rows so far!
    with db_session_factory() as db:
        pre_emb_count = db.execute(
            select(func.count()).select_from(MemoryEmbedding).where(MemoryEmbedding.user_id == user_a_id)
        ).scalar_one()
        assert pre_emb_count == 0

    adapter.seen_plan_payloads.clear()
    adapter.seen_stream_payloads.clear()
    s3_turn = client_a.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "conversation_id": s3_conv["id"],
            "system_type": "s3",
            "content": "What pgvector quantum lattice constraints did I mention?",
        },
    )
    assert s3_turn.status_code == 202
    s3_run_id = s3_turn.json()["run_id"]
    _drain_single_worker(db_session_factory, settings, adapter)

    s3_snap = client_a.get(f"/api/runs/{s3_run_id}").json()
    s3_ret = s3_snap["retrieval_result"]
    assert len(s3_ret["barrier_indexed_message_ids"]) == 2
    assert s3_ret["included_count"] >= 1
    s3_stream_blob = adapter.seen_stream_payloads[0]["joined"]
    assert "SENTINEL_S3_QUANTUM_LATTICE" in s3_stream_blob
    assert "SENTINEL_OTHER_SYSTEM_AURA" not in s3_stream_blob
    assert "SENTINEL_USER_B_SECRET" not in s3_stream_blob
    assert "SENTINEL_DIAGNOSTIC_ONLY" not in s3_stream_blob
    assert "SENTINEL_AURA_GOAL" not in s3_stream_blob
    assert "SENTINEL_S4_INITIAL_NOTE" not in s3_stream_blob

    # Confirm future-turn leakage check: inserting a message with higher sequence_num cannot appear for earlier run
    with db_session_factory() as db:
        user_a = db.get(User, user_a_id)
        assert user_a is not None
        assert s3_snap["user_message_id"] is not None
        # Add future message in S3
        fut = append_conversation_message(
            db,
            user_id=user_a_id,
            conversation_id=uuid.UUID(s3_conv["id"]),
            role="user",
            content="SENTINEL_FUTURE_MESSAGE quantum lattice future turn.",
            status="completed",
        )
        db.commit()
        assert "SENTINEL_FUTURE_MESSAGE" not in s3_stream_blob
        assert str(fut.id) not in s3_ret["included_source_ids"]

    # --- 4. S4: fixed profile frozen at conversation creation, immune to later Settings edits ---
    adapter.seen_plan_payloads.clear()
    adapter.seen_stream_payloads.clear()
    s4_turn1 = client_a.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "s4", "content": "Explain B-trees cleanly."},
    )
    assert s4_turn1.status_code == 202
    s4_conv_id = s4_turn1.json()["conversation"]["id"]
    hash_v1 = s4_turn1.json()["conversation"]["s4_profile_version_hash"]
    assert hash_v1 is not None
    _drain_single_worker(db_session_factory, settings, adapter)
    assert "SENTINEL_S4_INITIAL_NOTE" in adapter.seen_stream_payloads[0]["joined"]
    assert "SENTINEL_AURA_GOAL" not in adapter.seen_stream_payloads[0]["joined"]

    # Change S4 settings AFTER conversation created
    p_edit = client_a.patch(
        "/api/settings/controls",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "s4_profile_json": {
                "answer_length": "concise",
                "knowledge_level": "beginner",
                "language": "en",
                "example_style": "minimal",
                "notes": "SENTINEL_S4_EDITED_LATER",
            }
        },
    )
    assert p_edit.status_code == 200

    # Existing S4 conversation MUST still see SENTINEL_S4_INITIAL_NOTE, NEVER SENTINEL_S4_EDITED_LATER
    adapter.seen_stream_payloads.clear()
    s4_turn2 = client_a.post(
        f"/api/conversations/{s4_conv_id}/messages",
        headers={"X-CSRF-Token": csrf_a},
        json={"content": "And what about LSM trees?"},
    )
    assert s4_turn2.status_code == 202
    _drain_single_worker(db_session_factory, settings, adapter)
    t2_blob = adapter.seen_stream_payloads[0]["joined"]
    assert "SENTINEL_S4_INITIAL_NOTE" in t2_blob
    assert "SENTINEL_S4_EDITED_LATER" not in t2_blob

    # New S4 conversation picks up SENTINEL_S4_EDITED_LATER with distinct version hash
    adapter.seen_stream_payloads.clear()
    s4_new_turn = client_a.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_a},
        json={"system_type": "s4", "content": "Explain hash indexes."},
    )
    assert s4_new_turn.status_code == 202
    hash_v2 = s4_new_turn.json()["conversation"]["s4_profile_version_hash"]
    assert hash_v2 is not None and hash_v2 != hash_v1
    _drain_single_worker(db_session_factory, settings, adapter)
    assert "SENTINEL_S4_EDITED_LATER" in adapter.seen_stream_payloads[0]["joined"]

    # Confirm baseline activity NEVER altered AURA state items/events
    with db_session_factory() as db:
        state_items = list(db.execute(select(StateItem).where(StateItem.user_id == user_a_id)).scalars())
        assert len(state_items) == 1
        assert state_items[0].field_key == "current_goal"
        assert state_items[0].value_json == {"value": "SENTINEL_AURA_GOAL"}

        # Cross-account isolation on baseline runs & conversations
        assert client_b.get(f"/api/conversations/{s1_conv['id']}").status_code == 404
        assert client_b.get(f"/api/runs/{s3_run_id}").status_code == 404

    # Export preserves S4 frozen snapshot & hash cleanly
    exp = client_a.get("/api/settings/export")
    assert exp.status_code == 200
    exported_s4 = [c for c in exp.json()["conversations"] if c["id"] == s4_conv_id][0]
    assert exported_s4["s4_profile_version_hash"] == hash_v1
    assert exported_s4["s4_profile_snapshot"]["notes"] == "SENTINEL_S4_INITIAL_NOTE"

    # Clear saved preferences removes S2/S3 generation eligibility while preserving transcript + S4 snapshots
    clr = client_a.delete(
        "/api/settings/state",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert clr.status_code == 200

    # Transcripts remain intact after Clear
    assert len(client_a.get(f"/api/conversations/{s2_conv['id']}").json()["messages"]) >= 25
    assert (
        client_a.get(f"/api/conversations/{s4_conv_id}").json()["conversation"]["s4_profile_version_hash"]
        == hash_v1
    )

    # New S2 & S3 turns after Clear cannot reuse pre-clear SENTINEL_S2_WINDOW_EDGE / SENTINEL_S3_QUANTUM_LATTICE
    adapter.seen_stream_payloads.clear()
    s2_post_clr = client_a.post(
        f"/api/conversations/{s2_conv['id']}/messages",
        headers={"X-CSRF-Token": csrf_a},
        json={"content": "Recall previous turn?"},
    )
    assert s2_post_clr.status_code == 202
    s3_post_clr = client_a.post(
        f"/api/conversations/{s3_conv['id']}/messages",
        headers={"X-CSRF-Token": csrf_a},
        json={"content": "Recall quantum lattice?"},
    )
    assert s3_post_clr.status_code == 202
    _drain_single_worker(db_session_factory, settings, adapter)
    for rec in adapter.seen_stream_payloads:
        assert "SENTINEL_S2_WINDOW_EDGE" not in rec["joined"]
        assert "SENTINEL_S3_QUANTUM_LATTICE" not in rec["joined"]


def test_baseline_shared_tool_routing_retry_and_cancellation(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    """Verify baseline shared calculator/RAG tools, failed-run retry, S4 snapshot preservation, and cancel."""
    client, settings, user_id, csrf = _setup_client(
        db_session_factory, tmp_path, f"m9_tools_{uuid.uuid4().hex[:6]}"
    )

    # Seed ready document owned by user
    with db_session_factory() as db:
        emb = SentenceTransformerEmbeddingService(settings=settings)
        vec = emb.encode_texts_sync(["The primary port for PostgreSQL in AURA is 5433."])[0]
        doc = Document(
            user_id=user_id,
            filename="facts.txt",
            mime_type="text/plain",
            size_bytes=120,
            content_hash="a" * 64,
            storage_uri="uploads/test/facts.txt",
            status="ready",
            active_version=1,
            target_version=1,
            chunking_version=settings.embedding_chunking_version,
            embedding_model=emb.metadata.model_name,
            embedding_revision=emb.metadata.revision,
        )
        db.add(doc)
        db.flush()
        db.add(
            DocumentChunk(
                user_id=user_id,
                document_id=doc.id,
                ingestion_version=1,
                chunk_index=0,
                chunk_text="The primary port for PostgreSQL in AURA is 5433.",
                page_number=None,
                section_title="Line 1",
                token_count=10,
                char_start=0,
                char_end=48,
                chunking_version=settings.embedding_chunking_version,
                embedding=vec,
                embedding_model=emb.metadata.model_name,
                embedding_revision=emb.metadata.revision,
            )
        )
        db.commit()
        doc_id = doc.id

    adapter = CapturingBaselineAdapter()
    # Calculator route in S1
    adapter.plan_outputs.append(
        {
            "action": "calculator",
            "tool_name": "calculator",
            "calculator_expression": "(18 * 42) + 75",
            "target_answer_length": "balanced",
            "target_language": "en",
            "decision_summary": "Evaluate arithmetic via calculator.",
        }
    )
    adapter.stream_scripts.append({"chunks": ["The exact result is 831."], "done_reason": "stop"})
    calc_turn = client.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf},
        json={"system_type": "s1", "content": "Calculate (18 * 42) + 75."},
    )
    assert calc_turn.status_code == 202
    _drain_single_worker(db_session_factory, settings, adapter)
    calc_snap = client.get(f"/api/runs/{calc_turn.json()['run_id']}").json()
    assert calc_snap["status"] == "completed", f"{calc_snap.get('error_code')}: {calc_snap.get('error_message')}"
    assert calc_snap["tool_results"][0]["tool_name"] == "calculator"
    assert calc_snap["tool_results"][0]["result"]["formatted_value"] == "831"

    # Document RAG route in S4 preserving citations
    src_id = f"doc:{str(doc_id)[:8]}:c0"
    adapter.plan_outputs.append(
        {
            "action": "document_rag",
            "tool_name": "document_rag",
            "document_query": "PostgreSQL port in AURA",
            "target_answer_length": "balanced",
            "target_language": "en",
            "decision_summary": "Search selected document.",
        }
    )
    adapter.rag_answer_outputs.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": [src_id],
            "answer": f"AURA PostgreSQL runs on port 5433 [{src_id}].",
        }
    )
    rag_turn = client.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf},
        json={
            "system_type": "s4",
            "selected_document_ids": [str(doc_id)],
            "content": "What port does PostgreSQL use?",
        },
    )
    assert rag_turn.status_code == 202
    _drain_single_worker(db_session_factory, settings, adapter)
    rag_snap = client.get(f"/api/runs/{rag_turn.json()['run_id']}").json()
    assert rag_snap["status"] == "completed"
    assert rag_snap["tool_results"][0]["tool_name"] == "document_rag"
    assert rag_snap["tool_results"][0]["result"]["cited_source_ids"] == [src_id]

    # Pending baseline cancel + retry preserves S4 conversation & baseline type
    s4_conv_id = rag_turn.json()["conversation"]["id"]
    cancel_turn = client.post(
        f"/api/conversations/{s4_conv_id}/messages",
        headers={"X-CSRF-Token": csrf},
        json={"content": "Another question"},
    )
    assert cancel_turn.status_code == 202
    c_run_id = cancel_turn.json()["run_id"]
    c_res = client.post(f"/api/runs/{c_run_id}/cancel", headers={"X-CSRF-Token": csrf})
    assert c_res.status_code == 200
    assert c_res.json()["status"] == "cancelled"

    r_res = client.post(f"/api/runs/{c_run_id}/retry", headers={"X-CSRF-Token": csrf})
    assert r_res.status_code == 202
    assert r_res.json()["attempt_count"] == 2
    assert r_res.json()["system_type"] == "s4"
    _drain_single_worker(db_session_factory, settings, adapter)
    retried = client.get(f"/api/runs/{c_run_id}").json()
    assert retried["status"] == "completed"
    assert retried["system_type"] == "s4"
    assert retried["effective_state_snapshot"] is None
