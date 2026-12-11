"""Eligible conversation-memory indexing, reindexing, and isolated pgvector search."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Conversation, MemoryEmbedding, Message, User
from app.retrieval.chunking import ChunkingPolicy, chunk_message_text
from app.retrieval.config import RetrievalConfig, cosine_distance_to_similarity
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service
from app.services.memory_eligibility import (
    evaluate_user_capture_eligibility,
    filter_eligible_memory_embeddings_query,
    filter_eligible_messages_for_memory_query,
)

SystemNamespace = Literal[
    "aura",
    "s1",
    "s2",
    "s3",
    "s4",
    "aura_no_update",
    "aura_no_conflict_resolution",
    "aura_no_state_planning",
]


class RetrievedMemoryItem(BaseModel):
    """Typed conversation-memory search hit with exact provenance and similarity."""

    model_config = ConfigDict(extra="forbid")

    memory_chunk_id: uuid.UUID
    source_message_id: uuid.UUID
    conversation_id: uuid.UUID
    system_type: str
    role: str
    sequence_num: int
    chunk_index: int
    excerpt: str
    token_count: int
    source_created_at: datetime
    cosine_similarity: float
    cosine_distance: float
    embedding_model: str
    embedding_revision: str
    chunking_version: str


class MemorySearchResult(BaseModel):
    """Result envelope returned by `search_conversation_memory`."""

    model_config = ConfigDict(extra="forbid")

    query: str
    items: list[RetrievedMemoryItem]
    total_tokens_returned: int
    insufficient_evidence: bool
    reason: str | None = None
    retrieval_config: RetrievalConfig


async def index_message_for_memory(
    db: Session,
    *,
    user: User,
    conversation: Conversation,
    message: Message,
    settings: Settings,
    experiment_id: uuid.UUID | None = None,
    case_id: str | None = None,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    allow_diagnostic: bool = False,
) -> list[MemoryEmbedding]:
    """Index an eligible conversation message into `memory_embeddings` cleanly."""
    if message.user_id != user.id or conversation.user_id != user.id:
        raise ValueError("Owner mismatch during memory indexing.")
    if message.status != "completed" or not message.content.strip():
        return []
    if not allow_diagnostic and (conversation.is_diagnostic or message.is_diagnostic):
        return []

    elig = evaluate_user_capture_eligibility(user)
    if not elig.can_write_memory_embedding:
        return []
    if not message.state_extraction_eligible:
        return []
    if user.preferences_cleared_at is not None and message.created_at <= user.preferences_cleared_at:
        return []

    service = embedding_service or get_embedding_service(settings)
    meta = service.metadata
    policy = ChunkingPolicy.from_settings(settings)

    chunks = chunk_message_text(
        message_id=message.id,
        text=message.content,
        embedding_service=service,
        policy=policy,
    )
    if not chunks:
        return []

    # Encode off the event loop before taking a short DB write transaction.
    vectors = await service.encode_texts_async([c.chunk_text for c in chunks])

    # Re-verify user state & eligibility inside DB before committing vectors.
    fresh_user = db.execute(select(User).where(User.id == user.id)).scalar_one_or_none()
    fresh_msg = db.execute(
        select(Message).where(Message.id == message.id, Message.user_id == user.id)
    ).scalar_one_or_none()
    if fresh_user is None or fresh_msg is None or not fresh_msg.state_extraction_eligible:
        return []
    if not evaluate_user_capture_eligibility(fresh_user).can_write_memory_embedding:
        return []
    if (
        fresh_user.preferences_cleared_at is not None
        and fresh_msg.created_at <= fresh_user.preferences_cleared_at
    ):
        return []

    db.execute(
        delete(MemoryEmbedding).where(
            MemoryEmbedding.user_id == user.id,
            MemoryEmbedding.source_message_id == message.id,
        )
    )

    is_diag_flag = bool(conversation.is_diagnostic or message.is_diagnostic)
    created_rows: list[MemoryEmbedding] = []
    for chunk, vec in zip(chunks, vectors, strict=True):
        row = MemoryEmbedding(
            id=chunk.chunk_id,
            user_id=user.id,
            source_message_id=message.id,
            system_type=conversation.system_type,
            conversation_id=conversation.id,
            experiment_id=experiment_id,
            case_id=case_id,
            chunk_index=chunk.chunk_index,
            chunk_text=chunk.chunk_text,
            token_count=chunk.token_count,
            chunking_version=chunk.chunking_version,
            memory_generation=fresh_user.memory_generation,
            is_diagnostic=is_diag_flag,
            embedding=vec,
            embedding_model=meta.model_name,
            embedding_revision=meta.revision,
            is_eligible=True,
            deleted_at=None,
        )
        db.add(row)
        created_rows.append(row)

    db.commit()
    return created_rows


async def reindex_user_messages(
    db: Session,
    *,
    user: User,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
) -> int:
    """Reindex only still-eligible user messages cleanly when model revision or chunking changes."""
    elig = evaluate_user_capture_eligibility(user)
    if not elig.can_write_memory_embedding:
        return 0

    stmt = filter_eligible_messages_for_memory_query(
        select(Message, Conversation)
        .join(
            Conversation,
            (Conversation.id == Message.conversation_id) & (Conversation.user_id == Message.user_id),
        )
        .where(
            Message.status == "completed",
            Conversation.is_diagnostic.is_(False),
            Message.is_diagnostic.is_(False),
        )
        .order_by(Message.created_at.asc(), Message.sequence_num.asc()),
        user,
    )
    rows = db.execute(stmt).all()
    indexed_count = 0
    for msg, conv in rows:
        created = await index_message_for_memory(
            db,
            user=user,
            conversation=conv,
            message=msg,
            settings=settings,
            embedding_service=embedding_service,
        )
        if created:
            indexed_count += len(created)
    return indexed_count


async def search_conversation_memory(
    db: Session,
    *,
    user: User,
    query: str,
    system_type: SystemNamespace,
    settings: Settings,
    conversation_id: uuid.UUID | None = None,
    before_sequence_num: int | None = None,
    before_created_at: datetime | None = None,
    experiment_id: uuid.UUID | None = None,
    case_id: str | None = None,
    config: RetrievalConfig | None = None,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    allow_diagnostic: bool = False,
) -> MemorySearchResult:
    """Run exact pgvector cosine search AFTER applying strict owner, namespace, temporal & barrier filters."""
    cfg = config or RetrievalConfig.from_settings(settings)
    service = embedding_service or get_embedding_service(settings)
    cleaned_query = " ".join(query.strip().split())
    if not cleaned_query:
        return MemorySearchResult(
            query=query,
            items=[],
            total_tokens_returned=0,
            insufficient_evidence=True,
            reason="Query text is empty.",
            retrieval_config=cfg,
        )

    elig = evaluate_user_capture_eligibility(user)
    if not elig.can_read_memory_embeddings:
        return MemorySearchResult(
            query=cleaned_query,
            items=[],
            total_tokens_returned=0,
            insufficient_evidence=True,
            reason="Memory retention is disabled for this account.",
            retrieval_config=cfg,
        )

    query_vec = await service.encode_query_async(cleaned_query)
    dist_expr = MemoryEmbedding.embedding.cosine_distance(query_vec).label("cosine_distance")

    stmt = (
        select(MemoryEmbedding, Message, Conversation, dist_expr)
        .join(
            Message,
            (Message.id == MemoryEmbedding.source_message_id)
            & (Message.user_id == MemoryEmbedding.user_id),
        )
        .join(
            Conversation,
            (Conversation.id == MemoryEmbedding.conversation_id)
            & (Conversation.user_id == MemoryEmbedding.user_id),
        )
    )
    stmt = filter_eligible_memory_embeddings_query(stmt, user)
    stmt = filter_eligible_messages_for_memory_query(stmt, user)

    # Strict pre-ranking filters BEFORE similarity scoring
    stmt = stmt.where(
        MemoryEmbedding.system_type == system_type,
        Conversation.system_type == system_type,
        MemoryEmbedding.memory_generation == user.memory_generation,
        MemoryEmbedding.embedding_model == cfg.embedding_model,
        MemoryEmbedding.embedding_revision == cfg.embedding_revision,
        MemoryEmbedding.chunking_version == cfg.chunking_version,
        Message.status == "completed",
    )

    if not allow_diagnostic:
        stmt = stmt.where(
            MemoryEmbedding.is_diagnostic.is_(False),
            Message.is_diagnostic.is_(False),
            Conversation.is_diagnostic.is_(False),
        )

    if cfg.namespace_policy == "owner_and_conversation":
        if conversation_id is None:
            return MemorySearchResult(
                query=cleaned_query,
                items=[],
                total_tokens_returned=0,
                insufficient_evidence=True,
                reason="Conversation namespace required by configured retrieval policy.",
                retrieval_config=cfg,
            )
        stmt = stmt.where(MemoryEmbedding.conversation_id == conversation_id)

    # Strict experiment / benchmark case namespace isolation
    if experiment_id is not None:
        stmt = stmt.where(MemoryEmbedding.experiment_id == experiment_id)
    else:
        stmt = stmt.where(MemoryEmbedding.experiment_id.is_(None))

    if case_id is not None:
        stmt = stmt.where(MemoryEmbedding.case_id == case_id)
    else:
        stmt = stmt.where(MemoryEmbedding.case_id.is_(None))

    # Anti-future-turn leakage filter
    if before_sequence_num is not None:
        if conversation_id is not None:
            stmt = stmt.where(
                (MemoryEmbedding.conversation_id != conversation_id)
                | (Message.sequence_num < before_sequence_num)
            )
        else:
            stmt = stmt.where(Message.sequence_num < before_sequence_num)

    if before_created_at is not None:
        stmt = stmt.where(Message.created_at < before_created_at)

    # Overfetch moderately before per-message dedup & token-budget truncation
    candidate_limit = max(cfg.top_k * 5, 25)
    stmt = stmt.order_by(
        dist_expr.asc(),
        Message.sequence_num.asc(),
        MemoryEmbedding.chunk_index.asc(),
        MemoryEmbedding.id.asc(),
    ).limit(candidate_limit)

    raw_rows = db.execute(stmt).all()

    scored: list[RetrievedMemoryItem] = []
    for emb, msg, _conv, raw_dist in raw_rows:
        sim = cosine_distance_to_similarity(float(raw_dist))
        if sim < cfg.min_similarity:
            continue
        excerpt = (emb.chunk_text if emb.chunk_text is not None else msg.content).strip()
        tok = emb.token_count if emb.token_count is not None else service.count_tokens(excerpt)
        scored.append(
            RetrievedMemoryItem(
                memory_chunk_id=emb.id,
                source_message_id=msg.id,
                conversation_id=emb.conversation_id,
                system_type=emb.system_type,
                role=msg.role,
                sequence_num=msg.sequence_num,
                chunk_index=emb.chunk_index,
                excerpt=excerpt,
                token_count=tok,
                source_created_at=msg.created_at.astimezone(timezone.utc),
                cosine_similarity=sim,
                cosine_distance=round(float(raw_dist), 6),
                embedding_model=emb.embedding_model,
                embedding_revision=emb.embedding_revision or cfg.embedding_revision,
                chunking_version=emb.chunking_version or cfg.chunking_version,
            )
        )

    # Deterministic tie-breaking sort (-cosine_similarity, sequence_num, chunk_index, uuid)
    scored.sort(
        key=lambda item: (
            -item.cosine_similarity,
            item.sequence_num,
            item.chunk_index,
            str(item.memory_chunk_id),
        )
    )

    deduped: list[RetrievedMemoryItem] = []
    seen_msgs: set[uuid.UUID] = set()
    used_tokens = 0
    for item in scored:
        if cfg.dedupe_by_message and item.source_message_id in seen_msgs:
            continue
        if len(deduped) >= cfg.top_k:
            break
        item_cost = max(1, item.token_count)
        if deduped and used_tokens + item_cost > cfg.max_tokens:
            continue
        if not deduped and item_cost > cfg.max_tokens:
            # First hit still must respect max_tokens if configured too small
            continue
        seen_msgs.add(item.source_message_id)
        deduped.append(item)
        used_tokens += item_cost

    if not deduped:
        reason = (
            "No conversation memory chunks met the minimum cosine similarity threshold "
            f"({cfg.min_similarity:.2f})."
            if raw_rows
            else "No eligible prior conversation memory entries found."
        )
        return MemorySearchResult(
            query=cleaned_query,
            items=[],
            total_tokens_returned=0,
            insufficient_evidence=True,
            reason=reason,
            retrieval_config=cfg,
        )

    return MemorySearchResult(
        query=cleaned_query,
        items=deduped,
        total_tokens_returned=used_tokens,
        insufficient_evidence=False,
        reason=None,
        retrieval_config=cfg,
    )
