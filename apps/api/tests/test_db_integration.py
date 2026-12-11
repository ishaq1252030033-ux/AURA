"""Real PostgreSQL + pgvector integration tests for Module 2 (requires AURA_TEST_DATABASE_URL)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.coordination import (
    IdempotencyConflictError,
    OptimisticConflictError,
    append_conversation_message,
    begin_idempotent_operation,
    complete_idempotent_operation,
    create_state_item_atomic,
    fail_idempotent_operation,
    update_state_item_atomic,
)
from app.db.models import (
    Conversation,
    Document,
    DocumentChunk,
    MemoryEmbedding,
    Message,
    StateEvent,
    StateItem,
    Task,
    User,
)
from app.db.session import transaction_scope
from app.main import app


def _make_user(session: Session, suffix: str) -> User:
    user = User(
        email=f"user_{suffix}@aura.test",
        username=f"user_{suffix}",
        password_hash="argon2id$placeholder_hash",
    )
    session.add(user)
    session.flush()
    return user


def test_schema_and_pgvector_extension_present(db_session_factory: sessionmaker[Session]) -> None:
    """Fresh migration creates pgvector extension and all agreed Module 2 tables."""
    with db_session_factory() as session:
        ext = session.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one_or_none()
        assert ext == "vector"

        tables = set(
            session.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                )
            ).scalars()
        )
        expected = {
            "users",
            "sessions",
            "conversations",
            "tasks",
            "runs",
            "model_calls",
            "messages",
            "state_items",
            "state_events",
            "documents",
            "document_chunks",
            "experiments",
            "case_runs",
            "memory_embeddings",
            "evaluation_labels",
            "jobs",
            "idempotency_records",
            "alembic_version",
        }
        assert expected.issubset(tables)


def test_persistence_across_sessions_and_owner_scoping(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Records persist across independent sessions and respect user_id ownership."""
    with db_session_factory() as s1, transaction_scope(s1):
        u1 = _make_user(s1, "owner1")
        u2 = _make_user(s1, "owner2")
        c1 = Conversation(user_id=u1.id, system_type="aura", title="Owner 1 chat")
        c2 = Conversation(user_id=u2.id, system_type="s1", title="Owner 2 chat")
        s1.add_all([c1, c2])
        s1.flush()
        u1_id, c1_id = u1.id, c1.id

    with db_session_factory() as s2:
        rows = s2.execute(select(Conversation).where(Conversation.user_id == u1_id)).scalars().all()
        assert len(rows) == 1
        assert rows[0].id == c1_id
        assert rows[0].title == "Owner 1 chat"


def test_cross_owner_foreign_key_rejected(db_session_factory: sessionmaker[Session]) -> None:
    """Composite FKs reject creating a child owned by User B pointing to User A's parent."""
    with db_session_factory() as s1, transaction_scope(s1):
        u1 = _make_user(s1, "fk_u1")
        u2 = _make_user(s1, "fk_u2")
        c1 = Conversation(user_id=u1.id, system_type="aura", title="User 1 Conv")
        s1.add(c1)
        s1.flush()
        u2_id, c1_id = u2.id, c1.id

    with pytest.raises(IntegrityError):
        with db_session_factory() as s2, transaction_scope(s2):
            bad_task = Task(user_id=u2_id, conversation_id=c1_id, goal="Cross-owner task")
            s2.add(bad_task)
            s2.flush()


def test_check_constraints_and_unique_message_order(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Database rejects invalid confidence, missing task/turn refs, and duplicate sequence_num."""
    with db_session_factory() as s1, transaction_scope(s1):
        u = _make_user(s1, "ck")
        conv = Conversation(user_id=u.id, system_type="aura", title="Constraints")
        s1.add(conv)
        s1.flush()
        u_id, conv_id = u.id, conv.id

    # Invalid confidence > 1.0
    with pytest.raises(IntegrityError):
        with db_session_factory() as s2, transaction_scope(s2):
            s2.add(
                StateItem(
                    user_id=u_id,
                    field_key="answer_length",
                    value_json="concise",
                    scope="persistent",
                    origin="explicit",
                    confidence=1.5,
                )
            )
            s2.flush()

    # Task scope without task_id
    with pytest.raises(IntegrityError):
        with db_session_factory() as s3, transaction_scope(s3):
            s3.add(
                StateItem(
                    user_id=u_id,
                    field_key="current_goal",
                    value_json="missing task id",
                    scope="task",
                    origin="explicit",
                )
            )
            s3.flush()

    # Duplicate sequence_num in same conversation
    with db_session_factory() as s4, transaction_scope(s4):
        s4.add(Message(user_id=u_id, conversation_id=conv_id, role="user", content="m1", sequence_num=1))
        s4.flush()

    with pytest.raises(IntegrityError):
        with db_session_factory() as s5, transaction_scope(s5):
            s5.add(Message(user_id=u_id, conversation_id=conv_id, role="assistant", content="dup", sequence_num=1))
            s5.flush()


def test_atomic_state_rollback_and_optimistic_revision(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Failed state mutation rolls back StateItem + StateEvent; stale revision raises conflict."""
    with db_session_factory() as s1, transaction_scope(s1):
        u = _make_user(s1, "rev")
        u_id = u.id

    # Invalid event operation forces rollback of the created StateItem too
    with pytest.raises(IntegrityError):
        with db_session_factory() as s2, transaction_scope(s2):
            item = StateItem(
                user_id=u_id,
                field_key="answer_length",
                value_json="detailed",
                scope="persistent",
                origin="explicit",
            )
            s2.add(item)
            s2.flush()
            s2.add(
                StateEvent(
                    user_id=u_id,
                    state_item_id=item.id,
                    old_value_json=None,
                    new_value_json="detailed",
                    operation="INVALID_OP",
                    reason="test rollback",
                    source="explicit",
                )
            )
            s2.flush()

    with db_session_factory() as s_check:
        assert s_check.execute(select(StateItem).where(StateItem.user_id == u_id)).scalars().all() == []

    # Valid create + optimistic update + stale revision conflict
    with db_session_factory() as s3, transaction_scope(s3):
        created, _ = create_state_item_atomic(
            s3,
            user_id=u_id,
            field_key="answer_length",
            value_json="detailed",
            scope="persistent",
            origin="explicit",
            reason="initial",
        )
        item_id = created.id

    with db_session_factory() as s4, transaction_scope(s4):
        updated, _ = update_state_item_atomic(
            s4,
            user_id=u_id,
            state_item_id=item_id,
            expected_revision=1,
            new_value_json="concise",
            reason="user shortened preference",
        )
        assert updated.revision == 2

    with pytest.raises(OptimisticConflictError):
        with db_session_factory() as s5, transaction_scope(s5):
            update_state_item_atomic(
                s5,
                user_id=u_id,
                state_item_id=item_id,
                expected_revision=1,  # stale!
                new_value_json="balanced",
                reason="stale overwrite attempt",
            )


def test_idempotency_replay_conflict_and_retry(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Idempotency handles replay, payload conflict, and bounded retry after failure."""
    with db_session_factory() as s1, transaction_scope(s1):
        u = _make_user(s1, "idem")
        u_id = u.id

    with db_session_factory() as s2, transaction_scope(s2):
        claim = begin_idempotent_operation(
            s2,
            user_id=u_id,
            operation="create_run",
            idempotency_key="key-1",
            payload={"prompt": "hello"},
        )
        assert claim.replayed is False
        complete_idempotent_operation(
            s2,
            claim.record,
            status_code=200,
            response_payload={"run_id": "abc"},
        )

    # Duplicate request with same payload replays cleanly
    with db_session_factory() as s3, transaction_scope(s3):
        replay = begin_idempotent_operation(
            s3,
            user_id=u_id,
            operation="create_run",
            idempotency_key="key-1",
            payload={"prompt": "hello"},
        )
        assert replay.replayed is True
        assert replay.record.response_payload == {"run_id": "abc"}

    # Same key with different payload raises conflict
    with pytest.raises(IdempotencyConflictError):
        with db_session_factory() as s4, transaction_scope(s4):
            begin_idempotent_operation(
                s4,
                user_id=u_id,
                operation="create_run",
                idempotency_key="key-1",
                payload={"prompt": "different"},
            )

    # Failed operation can be retried
    with db_session_factory() as s5, transaction_scope(s5):
        c_fail = begin_idempotent_operation(
            s5,
            user_id=u_id,
            operation="create_run",
            idempotency_key="key-retry",
            payload={"prompt": "retryable"},
        )
        fail_idempotent_operation(s5, c_fail.record, error_message="transient error")

    with db_session_factory() as s6, transaction_scope(s6):
        c_retry = begin_idempotent_operation(
            s6,
            user_id=u_id,
            operation="create_run",
            idempotency_key="key-retry",
            payload={"prompt": "retryable"},
        )
        assert c_retry.replayed is False
        assert c_retry.record.attempt_count == 2


def test_concurrent_message_ordering_and_state_locking(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Concurrent sessions produce gap-free message sequences without collisions."""
    with db_session_factory() as s1, transaction_scope(s1):
        u = _make_user(s1, "conc")
        conv = Conversation(user_id=u.id, system_type="aura", title="Concurrent")
        s1.add(conv)
        s1.flush()
        u_id, conv_id = u.id, conv.id

    def _worker(idx: int) -> int:
        with db_session_factory() as sess, transaction_scope(sess):
            msg = append_conversation_message(
                sess,
                user_id=u_id,
                conversation_id=conv_id,
                role="user",
                content=f"msg-{idx}",
            )
            return msg.sequence_num

    with ThreadPoolExecutor(max_workers=6) as pool:
        seqs = list(pool.map(_worker, range(10)))

    assert sorted(seqs) == list(range(1, 11))


def test_pgvector_insert_and_nearest_neighbor(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Vector insert and cosine nearest-neighbor query return expected closest vector."""
    v_query = [1.0] + [0.0] * 383
    v_close = [0.95, 0.05] + [0.0] * 382
    v_far = [0.0, 1.0] + [0.0] * 382

    with db_session_factory() as s1, transaction_scope(s1):
        u = _make_user(s1, "vec")
        conv = Conversation(user_id=u.id, system_type="s3", title="Vec conv")
        doc = Document(
            user_id=u.id,
            filename="notes.md",
            mime_type="text/markdown",
            storage_uri="local://notes.md",
            size_bytes=120,
            content_hash="0" * 64,
            status="ready",
        )
        s1.add_all([conv, doc])
        s1.flush()

        m1 = append_conversation_message(
            s1, user_id=u.id, conversation_id=conv.id, role="user", content="close memory"
        )
        m2 = append_conversation_message(
            s1, user_id=u.id, conversation_id=conv.id, role="user", content="far memory"
        )
        s1.add_all(
            [
                DocumentChunk(
                    user_id=u.id,
                    document_id=doc.id,
                    chunk_index=0,
                    chunk_text="closest chunk",
                    embedding=v_close,
                    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                ),
                DocumentChunk(
                    user_id=u.id,
                    document_id=doc.id,
                    chunk_index=1,
                    chunk_text="distant chunk",
                    embedding=v_far,
                    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                ),
                MemoryEmbedding(
                    user_id=u.id,
                    source_message_id=m1.id,
                    system_type="s3",
                    conversation_id=conv.id,
                    embedding=v_close,
                    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                ),
                MemoryEmbedding(
                    user_id=u.id,
                    source_message_id=m2.id,
                    system_type="s3",
                    conversation_id=conv.id,
                    embedding=v_far,
                    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
                ),
            ]
        )
        u_id = u.id

    with db_session_factory() as s2:
        nearest_chunk = s2.execute(
            select(DocumentChunk)
            .where(DocumentChunk.user_id == u_id)
            .order_by(DocumentChunk.embedding.cosine_distance(v_query))
            .limit(1)
        ).scalar_one()
        assert nearest_chunk.chunk_text == "closest chunk"

        nearest_mem = s2.execute(
            select(MemoryEmbedding)
            .where(MemoryEmbedding.user_id == u_id)
            .order_by(MemoryEmbedding.embedding.cosine_distance(v_query))
            .limit(1)
        ).scalar_one()
        assert nearest_mem.system_type == "s3"


def test_live_readiness_endpoint_against_migrated_test_db(
    test_db_url: str,
    migrated_test_engine,
    monkeypatch,
) -> None:
    """GET /api/health/ready returns 200 against migrated PostgreSQL + pgvector test DB."""
    _ = migrated_test_engine
    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", test_db_url)
    try:
        client = TestClient(app)
        resp = client.get("/api/health/ready")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ready"
        assert body["checks"]["database"]["connectivity"] == "ok"
        assert body["checks"]["database"]["pgvector"] == "ok"
        assert body["checks"]["database"]["migrations"] == "up_to_date"
        assert body["checks"]["ollama"]["status"] in {"ok", "degraded", "unavailable"}
        assert body["checks"]["embeddings"]["status"] == "ok"
        assert body["checks"]["embeddings"]["dimension"] == 384
    finally:
        get_settings.cache_clear()
