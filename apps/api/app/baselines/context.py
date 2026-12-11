"""Strictly isolated context builders for baseline systems S1-S4 (Module 9)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.baselines.contracts import (
    BaselineContextBundle,
    BaselineContextSegmentSpec,
    BaselineSystemPolicy,
    BaselineSystemType,
)
from app.baselines.s4_profile import (
    compute_s4_profile_hash,
    format_s4_profile_block,
    snapshot_s4_profile_for_user,
)
from app.core.config import Settings
from app.db.models import Conversation, Job, MemoryEmbedding, Message, Run, User
from app.retrieval.chunking import ChunkingPolicy
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service
from app.retrieval.memory import index_message_for_memory, search_conversation_memory
from app.services.memory_eligibility import (
    evaluate_user_capture_eligibility,
    filter_eligible_messages_for_memory_query,
)


class S1CurrentQuestionPolicy(BaselineSystemPolicy):
    """S1: Current question only (+ current turn selected documents when applicable)."""

    system_type: BaselineSystemType = "s1"
    context_method_version = "s1-ctx-v1.0.0"
    executed_stages = ("plan", "act", "respond", "finalize")
    indexes_memory_on_finalize = False

    async def build_context(
        self,
        db: Session,
        *,
        user: User,
        conversation: Conversation,
        user_message: Message,
        run: Run,
        settings: Settings,
        embedding_service: SentenceTransformerEmbeddingService | None = None,
    ) -> BaselineContextBundle:
        del db, user, conversation, user_message, run, settings, embedding_service
        return BaselineContextBundle(
            system_type="s1",
            context_method_version=self.context_method_version,
            segments=[],
            rag_context_blocks=[],
            planner_context_label=None,
            planner_context_summary=None,
            retrieval_record={
                "method": "current_question_only",
                "context_method_version": self.context_method_version,
                "included_message_ids": [],
                "included_count": 0,
            },
        )


class S2RecentHistoryPolicy(BaselineSystemPolicy):
    """S2: Chronological sliding window of up to 20 prior eligible messages in this conversation."""

    system_type: BaselineSystemType = "s2"
    context_method_version = "s2-ctx-v1.0.0"
    executed_stages = ("plan", "act", "respond", "finalize")
    indexes_memory_on_finalize = False

    async def build_context(
        self,
        db: Session,
        *,
        user: User,
        conversation: Conversation,
        user_message: Message,
        run: Run,
        settings: Settings,
        embedding_service: SentenceTransformerEmbeddingService | None = None,
    ) -> BaselineContextBundle:
        del embedding_service, run
        max_messages = settings.s2_history_max_messages

        prior_rows = list(
            db.execute(
                select(Message)
                .where(
                    Message.user_id == user.id,
                    Message.conversation_id == conversation.id,
                    Message.sequence_num < user_message.sequence_num,
                    Message.is_diagnostic.is_(False),
                )
                .order_by(Message.sequence_num.asc())
            ).scalars()
        )

        excluded_non_completed_count = 0
        excluded_erased_count = 0
        eligible_rows: list[Message] = []
        cleared_at = user.preferences_cleared_at

        for row in prior_rows:
            if row.status != "completed":
                excluded_non_completed_count += 1
                continue
            if not row.state_extraction_eligible or (
                cleared_at is not None and row.created_at <= cleared_at
            ):
                excluded_erased_count += 1
                continue
            eligible_rows.append(row)

        window_rows = eligible_rows[-max_messages:] if max_messages > 0 else []
        dropped_by_window = max(0, len(eligible_rows) - len(window_rows))

        segments: list[BaselineContextSegmentSpec] = []
        history_lines: list[str] = []
        # Priority increases with recency so context-budget trimming removes oldest history first.
        for idx, msg in enumerate(window_rows):
            trunc_tag = " [truncated]" if msg.is_truncated else ""
            rendered = f"{msg.role.upper()} (msg #{msg.sequence_num}{trunc_tag}): {msg.content}"
            history_lines.append(f"{msg.role.upper()} (msg #{msg.sequence_num}): {msg.content[:300]}")
            segments.append(
                BaselineContextSegmentSpec(
                    segment_id=f"s2_history:{msg.id}",
                    kind="recent_history",
                    label="RECENT_HISTORY",
                    content=rendered,
                    priority=40 + idx,
                )
            )

        planner_summary = "\n".join(history_lines[-8:]) if history_lines else None
        rag_blocks = [("RECENT_HISTORY", "\n".join(history_lines))] if history_lines else []

        return BaselineContextBundle(
            system_type="s2",
            context_method_version=self.context_method_version,
            segments=segments,
            rag_context_blocks=rag_blocks,
            planner_context_label="recent_history_summary" if planner_summary else None,
            planner_context_summary=planner_summary,
            retrieval_record={
                "method": "recent_history_window",
                "context_method_version": self.context_method_version,
                "window_unit": "messages",
                "max_messages_window": max_messages,
                "eligible_total_count": len(eligible_rows),
                "included_count": len(window_rows),
                "included_message_ids": [str(r.id) for r in window_rows],
                "dropped_by_window_count": dropped_by_window,
                "excluded_non_completed_count": excluded_non_completed_count,
                "excluded_erased_count": excluded_erased_count,
                "preferences_cleared_cutoff": cleared_at.isoformat() if cleared_at else None,
            },
        )


class S3RetrievedMemoryPolicy(BaselineSystemPolicy):
    """S3: Semantic vector retrieval over eligible prior messages with deadlock-free indexing barrier."""

    system_type: BaselineSystemType = "s3"
    context_method_version = "s3-ctx-v1.0.0"
    executed_stages = ("retrieve", "plan", "act", "respond", "finalize")
    indexes_memory_on_finalize = True

    async def _ensure_prior_messages_indexed(
        self,
        db: Session,
        *,
        user: User,
        conversation: Conversation,
        before_sequence_num: int,
        settings: Settings,
        embedding_service: SentenceTransformerEmbeddingService,
    ) -> list[str]:
        """Inline barrier indexing any prior eligible completed messages lacking current vectors.

        Prevents single-worker self-deadlock where a turn run waits for a separate `index_messages` job.
        """
        elig = evaluate_user_capture_eligibility(user)
        if not elig.can_write_memory_embedding:
            return []

        meta = embedding_service.metadata
        policy = ChunkingPolicy.from_settings(settings)

        eligible_stmt = select(Message).where(
            Message.conversation_id == conversation.id,
            Message.sequence_num < before_sequence_num,
            Message.status == "completed",
            Message.is_diagnostic.is_(False),
        )
        eligible_stmt = filter_eligible_messages_for_memory_query(eligible_stmt, user).order_by(
            Message.sequence_num.asc()
        )
        prior_msgs = list(db.execute(eligible_stmt).scalars())
        if not prior_msgs:
            return []

        existing_msg_ids = set(
            db.execute(
                select(MemoryEmbedding.source_message_id).where(
                    MemoryEmbedding.user_id == user.id,
                    MemoryEmbedding.conversation_id == conversation.id,
                    MemoryEmbedding.memory_generation == user.memory_generation,
                    MemoryEmbedding.embedding_revision == meta.revision,
                    MemoryEmbedding.chunking_version == policy.chunking_version,
                    MemoryEmbedding.is_eligible.is_(True),
                    MemoryEmbedding.deleted_at.is_(None),
                )
            ).scalars()
        )

        indexed_ids: list[str] = []
        for msg in prior_msgs:
            if msg.id in existing_msg_ids or not msg.content.strip():
                continue
            created = await index_message_for_memory(
                db,
                user=user,
                conversation=conversation,
                message=msg,
                settings=settings,
                embedding_service=embedding_service,
                allow_diagnostic=False,
            )
            if created:
                indexed_ids.append(str(msg.id))

        if indexed_ids:
            # Mark superseded pending `index_messages` jobs for this conversation complete if all messages covered
            db.flush()
            pending_idx_jobs = list(
                db.execute(
                    select(Job).where(
                        and_(
                            Job.user_id == user.id,
                            Job.job_type == "index_messages",
                            Job.status == "pending",
                        )
                    )
                ).scalars()
            )
            indexed_set = set(indexed_ids)
            for jb in pending_idx_jobs:
                payload = jb.payload_json if isinstance(jb.payload_json, dict) else {}
                if payload.get("conversation_id") == str(conversation.id):
                    job_mids = set(str(x) for x in (payload.get("message_ids") or []))
                    if job_mids and job_mids.issubset(indexed_set | {str(m) for m in existing_msg_ids}):
                        jb.status = "completed"
                        jb.stage = "completed"
                        jb.finished_at = user_message_ts_fallback(conversation)
        return indexed_ids

    async def build_context(
        self,
        db: Session,
        *,
        user: User,
        conversation: Conversation,
        user_message: Message,
        run: Run,
        settings: Settings,
        embedding_service: SentenceTransformerEmbeddingService | None = None,
    ) -> BaselineContextBundle:
        service = embedding_service or get_embedding_service(settings)
        barrier_indexed = await self._ensure_prior_messages_indexed(
            db,
            user=user,
            conversation=conversation,
            before_sequence_num=user_message.sequence_num,
            settings=settings,
            embedding_service=service,
        )

        conv_scope_id: uuid.UUID | None = (
            conversation.id
            if settings.s3_retrieval_namespace_policy == "owner_and_conversation"
            else None
        )
        mem_res = await search_conversation_memory(
            db,
            user=user,
            query=user_message.content,
            system_type="s3",
            settings=settings,
            conversation_id=conv_scope_id,
            before_sequence_num=user_message.sequence_num,
            before_created_at=user_message.created_at,
            embedding_service=service,
            allow_diagnostic=False,
        )

        segments: list[BaselineContextSegmentSpec] = []
        mem_lines: list[str] = []
        matches_record: list[dict[str, Any]] = []
        for idx, item in enumerate(mem_res.items):
            rendered = (
                f"{item.role.upper()} (msg #{item.sequence_num}, sim={item.cosine_similarity:.3f}): {item.excerpt}"
            )
            mem_lines.append(rendered)
            segments.append(
                BaselineContextSegmentSpec(
                    segment_id=f"s3_memory:{item.memory_chunk_id}",
                    kind="retrieved_memory",
                    label="RETRIEVED_MEMORY",
                    content=rendered,
                    priority=80 - idx,
                )
            )
            matches_record.append(
                {
                    "memory_chunk_id": str(item.memory_chunk_id),
                    "source_message_id": str(item.source_message_id),
                    "role": item.role,
                    "sequence_num": item.sequence_num,
                    "cosine_similarity": item.cosine_similarity,
                    "cosine_distance": item.cosine_distance,
                    "token_count": item.token_count,
                    "excerpt": item.excerpt,
                }
            )

        planner_summary = "\n".join(line[:280] for line in mem_lines[:4]) if mem_lines else None
        rag_blocks = [("RETRIEVED_MEMORY", "\n".join(mem_lines))] if mem_lines else []

        return BaselineContextBundle(
            system_type="s3",
            context_method_version=self.context_method_version,
            segments=segments,
            rag_context_blocks=rag_blocks,
            planner_context_label="retrieved_memory_summary" if planner_summary else None,
            planner_context_summary=planner_summary,
            retrieval_record={
                "method": "retrieved_conversation_memory",
                "context_method_version": self.context_method_version,
                "memory_generation": user.memory_generation,
                "barrier_indexed_message_ids": barrier_indexed,
                "query": mem_res.query,
                "top_k": mem_res.retrieval_config.top_k,
                "min_similarity": mem_res.retrieval_config.min_similarity,
                "max_tokens": mem_res.retrieval_config.max_tokens,
                "namespace_policy": settings.s3_retrieval_namespace_policy,
                "embedding_model": service.metadata.model_name,
                "embedding_revision": service.metadata.revision,
                "chunking_version": ChunkingPolicy.from_settings(settings).chunking_version,
                "insufficient_evidence": mem_res.insufficient_evidence,
                "reason": mem_res.reason,
                "total_tokens_returned": mem_res.total_tokens_returned,
                "included_count": len(matches_record),
                "included_source_ids": [m["source_message_id"] for m in matches_record],
                "matches": matches_record,
                "run_id": str(run.id),
            },
        )


def user_message_ts_fallback(conv: Conversation):
    from datetime import datetime, timezone

    return conv.updated_at or datetime.now(timezone.utc)


class S4FixedProfilePolicy(BaselineSystemPolicy):
    """S4: Current question plus immutable initial user profile captured when conversation began."""

    system_type: BaselineSystemType = "s4"
    context_method_version = "s4-ctx-v1.0.0"
    executed_stages = ("plan", "act", "respond", "finalize")
    indexes_memory_on_finalize = False

    async def build_context(
        self,
        db: Session,
        *,
        user: User,
        conversation: Conversation,
        user_message: Message,
        run: Run,
        settings: Settings,
        embedding_service: SentenceTransformerEmbeddingService | None = None,
    ) -> BaselineContextBundle:
        del user_message, run, embedding_service
        snapshot = conversation.s4_profile_snapshot
        version_hash = conversation.s4_profile_version_hash
        if not isinstance(snapshot, dict) or not version_hash:
            # Backfill legacy pre-Module-9 S4 conversation once and persist immutably
            snapshot, version_hash = snapshot_s4_profile_for_user(user, settings=settings)
            conversation.s4_profile_snapshot = snapshot
            conversation.s4_profile_version_hash = version_hash
            db.flush()
        else:
            version_hash = version_hash or compute_s4_profile_hash(snapshot)

        rendered = format_s4_profile_block(snapshot, version_hash)
        segments = [
            BaselineContextSegmentSpec(
                segment_id=f"s4_profile:{version_hash[:12]}",
                kind="profile",
                label="FIXED_USER_PROFILE",
                content=rendered,
                priority=95,
            )
        ]

        return BaselineContextBundle(
            system_type="s4",
            context_method_version=self.context_method_version,
            segments=segments,
            rag_context_blocks=[("FIXED_USER_PROFILE", rendered)],
            planner_context_label="fixed_user_profile",
            planner_context_summary=rendered,
            retrieval_record={
                "method": "fixed_initial_profile",
                "context_method_version": self.context_method_version,
                "s4_profile_version_hash": version_hash,
                "s4_profile_snapshot": snapshot,
            },
        )


_POLICIES: dict[BaselineSystemType, BaselineSystemPolicy] = {
    "s1": S1CurrentQuestionPolicy(),
    "s2": S2RecentHistoryPolicy(),
    "s3": S3RetrievedMemoryPolicy(),
    "s4": S4FixedProfilePolicy(),
}


def get_baseline_policy(system_type: str) -> BaselineSystemPolicy:
    """Return the strictly isolated baseline policy for `s1`–`s4`."""
    policy = _POLICIES.get(system_type)  # type: ignore[arg-type]
    if policy is None:
        raise ValueError(f"Unsupported baseline system type: {system_type!r}")
    return policy
