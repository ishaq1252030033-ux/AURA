"""Real PostgreSQL + pgvector + SentenceTransformers integration tests for Module 7 embeddings & memory retrieval."""

from __future__ import annotations

import asyncio
import math
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import (
    Conversation,
    Experiment,
    MemoryEmbedding,
    Message,
    StateItem,
    User,
)
from app.retrieval.chunking import ChunkingPolicy, ChunkUnitInput, chunk_document_units, chunk_message_text
from app.retrieval.config import RetrievalConfig
from app.retrieval.embeddings import get_embedding_service
from app.retrieval.memory import index_message_for_memory, reindex_user_messages, search_conversation_memory
from app.services.account_controls import clear_saved_preferences
from app.services.state_manager import StateUpdateCandidate, apply_state_update_batch, forget_preference


def _create_user(db: Session, name: str, settings: Settings) -> User:
    u = User(
        username=name,
        password_hash=hash_password("MemoryTestPass123!", settings),
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def test_embedding_dimension_revision_and_token_chunking_limits() -> None:
    settings = Settings(_env_file=None)
    svc = get_embedding_service(settings)
    meta = svc.metadata

    assert meta.model_name == "sentence-transformers/all-MiniLM-L6-v2"
    assert meta.revision == "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    assert meta.dimension == 384
    assert meta.max_seq_length == 256
    assert meta.num_special_tokens == 2
    assert meta.device == "cpu"
    assert meta.normalized is True

    vecs = asyncio.run(
        svc.encode_texts_async(
            [
                "PostgreSQL pgvector extension runs on port 5433.",
                "Argon2id hashes passwords without truncation.",
            ]
        )
    )
    assert len(vecs) == 2
    for v in vecs:
        assert len(v) == 384
        assert abs(math.sqrt(sum(x * x for x in v)) - 1.0) < 1e-4

    # Long text covering ~650 tokens must produce multiple chunks each <= 256 incl special tokens
    long_doc = " ".join(f"architecture_token_{i} pgvector retrieval protocol" for i in range(240))
    policy = ChunkingPolicy.from_settings(settings)
    units = [ChunkUnitInput(text=long_doc, page_number=2, printed_page_label="ii", section_title="Page 2")]
    chunks = chunk_document_units(
        owner_scope_id=uuid.uuid4(),
        version_tag="v1",
        units=units,
        embedding_service=svc,
        policy=policy,
    )
    assert len(chunks) >= 3
    for idx, ch in enumerate(chunks):
        assert ch.chunk_index == idx
        assert ch.page_number == 2
        assert ch.metadata["printed_page_label"] == "ii"
        full_tokens = svc.count_tokens(ch.chunk_text, include_special=True)
        assert full_tokens <= meta.max_seq_length
    # Verify end of document text is preserved (zero silent truncation)
    assert "architecture_token_239" in chunks[-1].chunk_text

    # Oversized chunk direct call raises instead of silently truncating
    try:
        svc.encode_texts_sync([long_doc])
        raise AssertionError("Expected ValueError for oversized unchunked text")
    except ValueError as exc:
        assert "exceeding model max_seq_length" in str(exc)


def test_memory_retrieval_isolation_future_exclusion_dedup_and_erasure(
    db_session_factory: sessionmaker[Session],
) -> None:
    settings = Settings(_env_file=None)
    svc = get_embedding_service(settings)

    with db_session_factory() as db:
        u1 = _create_user(db, f"mem_u1_{uuid.uuid4().hex[:6]}", settings)
        u2 = _create_user(db, f"mem_u2_{uuid.uuid4().hex[:6]}", settings)

        c_s3 = Conversation(user_id=u1.id, system_type="s3", title="S3 thread", is_diagnostic=False)
        c_aura = Conversation(user_id=u1.id, system_type="aura", title="AURA thread", is_diagnostic=False)
        c_diag = Conversation(user_id=u1.id, system_type="s3", title="Diag thread", is_diagnostic=True)
        c_u2 = Conversation(user_id=u2.id, system_type="s3", title="U2 thread", is_diagnostic=False)
        exp1 = Experiment(
            user_id=u1.id,
            name="exp1",
            config_hash="a" * 64,
            dataset_version="v1",
            dataset_hash="b" * 64,
            prompt_bundle_version="p1",
            model_name="qwen2.5:1.5b",
            generation_config={},
            systems_config={},
        )
        db.add_all([c_s3, c_aura, c_diag, c_u2, exp1])
        db.flush()

        # Long multi-chunk S3 message (turn 1) mentioning distinct tail keyword at the end
        long_tail = (
            " ".join(f"filler_context_{i}" for i in range(180))
            + " Note that our pgvector development database runs cleanly on port 5433."
        )
        t_base = datetime.now(timezone.utc) - timedelta(minutes=10)
        m1 = Message(
            user_id=u1.id,
            conversation_id=c_s3.id,
            role="user",
            content=long_tail,
            sequence_num=1,
            created_at=t_base,
        )
        m2_future = Message(
            user_id=u1.id,
            conversation_id=c_s3.id,
            role="user",
            content="Future turn mention: secret canary port 5499 for postgres.",
            sequence_num=2,
            created_at=t_base + timedelta(minutes=1),
        )
        m_aura = Message(
            user_id=u1.id,
            conversation_id=c_aura.id,
            role="user",
            content="AURA isolated memory: pgvector cosine operator is <=> on port 5433.",
            sequence_num=1,
            created_at=t_base,
        )
        m_diag = Message(
            user_id=u1.id,
            conversation_id=c_diag.id,
            role="user",
            content="Diagnostic only memory: pgvector diagnostic port 5433 trace.",
            sequence_num=1,
            is_diagnostic=True,
            created_at=t_base,
        )
        m_exp = Message(
            user_id=u1.id,
            conversation_id=c_s3.id,
            role="user",
            content="Experiment case B only: pgvector port 5433 config.",
            sequence_num=3,
            created_at=t_base + timedelta(minutes=2),
        )
        m_u2 = Message(
            user_id=u2.id,
            conversation_id=c_u2.id,
            role="user",
            content="User2 private fact: pgvector runs on port 5433.",
            sequence_num=1,
            created_at=t_base,
        )
        db.add_all([m1, m2_future, m_aura, m_diag, m_exp, m_u2])
        db.commit()

        async def _run_checks() -> None:
            r1 = await index_message_for_memory(
                db, user=u1, conversation=c_s3, message=m1, settings=settings, embedding_service=svc
            )
            assert len(r1) >= 2  # Multi-chunked long message
            await index_message_for_memory(
                db, user=u1, conversation=c_s3, message=m2_future, settings=settings, embedding_service=svc
            )
            await index_message_for_memory(
                db, user=u1, conversation=c_aura, message=m_aura, settings=settings, embedding_service=svc
            )
            # Normal indexing skips diagnostic conversations/messages
            r_diag_skip = await index_message_for_memory(
                db, user=u1, conversation=c_diag, message=m_diag, settings=settings, embedding_service=svc
            )
            assert r_diag_skip == []
            # Explicit isolated diagnostic indexing allowed ONLY with allow_diagnostic=True
            r_diag_ok = await index_message_for_memory(
                db,
                user=u1,
                conversation=c_diag,
                message=m_diag,
                settings=settings,
                embedding_service=svc,
                allow_diagnostic=True,
            )
            assert len(r_diag_ok) == 1
            # Experiment/case isolation
            await index_message_for_memory(
                db,
                user=u1,
                conversation=c_s3,
                message=m_exp,
                settings=settings,
                experiment_id=exp1.id,
                case_id="case-B",
                embedding_service=svc,
            )
            await index_message_for_memory(
                db, user=u2, conversation=c_u2, message=m_u2, settings=settings, embedding_service=svc
            )

            cfg = RetrievalConfig.from_settings(settings, top_k=5, min_similarity=0.20)
            # Search s3 at sequence_num=2 -> m1 MUST be returned (tail port 5433 preserved + deduped to 1 row!),
            # while m2_future (seq=2), m_aura, m_diag, m_exp, and m_u2 are ALL excluded!
            res = await search_conversation_memory(
                db,
                user=u1,
                query="Which port does pgvector development database run on?",
                system_type="s3",
                settings=settings,
                conversation_id=c_s3.id,
                before_sequence_num=2,
                config=cfg,
                embedding_service=svc,
            )
            assert res.insufficient_evidence is False
            assert [item.source_message_id for item in res.items] == [m1.id]
            assert "5433" in res.items[0].excerpt

            # Below-threshold / unrelated query returns empty & insufficient_evidence=True
            empty_res = await search_conversation_memory(
                db,
                user=u1,
                query="traditional baroque harpsichord tuning temperament",
                system_type="s3",
                settings=settings,
                conversation_id=c_s3.id,
                before_sequence_num=2,
                config=RetrievalConfig.from_settings(settings, top_k=3, min_similarity=0.55),
                embedding_service=svc,
            )
            assert empty_res.insufficient_evidence is True
            assert empty_res.items == []

            # User 2 never sees User 1's vectors
            u2_res = await search_conversation_memory(
                db,
                user=u2,
                query="Which port does pgvector development database run on?",
                system_type="s3",
                settings=settings,
                conversation_id=c_u2.id,
                config=cfg,
                embedding_service=svc,
            )
            assert [item.source_message_id for item in u2_res.items] == [m_u2.id]

            # Controlled diagnostic isolation
            diag_only = await search_conversation_memory(
                db,
                user=u1,
                query="pgvector diagnostic port",
                system_type="s3",
                settings=settings,
                conversation_id=c_diag.id,
                config=cfg,
                embedding_service=svc,
                allow_diagnostic=True,
            )
            assert any(i.source_message_id == m_diag.id for i in diag_only.items)

            # Experiment namespace sees ONLY matching case-B
            exp_res = await search_conversation_memory(
                db,
                user=u1,
                query="Experiment case B pgvector",
                system_type="s3",
                settings=settings,
                experiment_id=exp1.id,
                case_id="case-B",
                config=cfg,
                embedding_service=svc,
            )
            assert [i.source_message_id for i in exp_res.items] == [m_exp.id]

            # Retention disabled prevents both writes & reads
            u1.memory_retention_enabled = False
            db.commit()
            disabled_res = await search_conversation_memory(
                db,
                user=u1,
                query="pgvector port 5433",
                system_type="s3",
                settings=settings,
                config=cfg,
                embedding_service=svc,
            )
            assert disabled_res.insufficient_evidence is True
            assert disabled_res.items == []
            m_no_ret = Message(
                user_id=u1.id,
                conversation_id=c_s3.id,
                role="user",
                content="Should not be embedded when retention disabled.",
                sequence_num=4,
            )
            db.add(m_no_ret)
            db.commit()
            assert (
                await index_message_for_memory(
                    db, user=u1, conversation=c_s3, message=m_no_ret, settings=settings, embedding_service=svc
                )
                == []
            )
            u1.memory_retention_enabled = True
            db.commit()

            # Forget a state key & verify reindex never restores it
            batch = apply_state_update_batch(
                db,
                user_id=u1.id,
                candidates=[
                    StateUpdateCandidate(
                        field_key="language",
                        value="es",
                        scope="persistent",
                        origin="explicit",
                        source_message_id=m_aura.id,
                        conversation_id=c_aura.id,
                        source_sequence_num=1,
                        source_created_at=t_base,
                        expected_memory_generation=u1.memory_generation,
                        confidence=0.95,
                        reason="Test lang",
                    )
                ],
            )
            assert batch.applied_count == 1
            item_row = db.execute(select(StateItem).where(StateItem.user_id == u1.id)).scalar_one()
            forget_preference(db, user_id=u1.id, state_item_id=item_row.id)
            reindexed_cnt = await reindex_user_messages(db, user=u1, settings=settings, embedding_service=svc)
            assert reindexed_cnt >= 1
            active_lang = db.execute(
                select(StateItem).where(StateItem.user_id == u1.id, StateItem.active_status == "active")
            ).scalar_one_or_none()
            assert active_lang is None

            # Clear saved preferences erases memory_embeddings AND blocks reindexing of old messages
            clear_saved_preferences(db, user_id=u1.id, now=datetime.now(timezone.utc) + timedelta(minutes=1))
            db.refresh(u1)
            assert (
                await reindex_user_messages(db, user=u1, settings=settings, embedding_service=svc)
                == 0
            )
            assert (
                db.execute(
                    select(MemoryEmbedding).where(MemoryEmbedding.user_id == u1.id)
                ).scalars().all()
                == []
            )

        asyncio.run(_run_checks())
