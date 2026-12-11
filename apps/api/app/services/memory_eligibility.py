"""Shared retention, capture, and preference-erasure eligibility guards for Modules 3–12."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select

from app.db.models import MemoryEmbedding, Message, User


@dataclass(frozen=True, slots=True)
class UserCaptureEligibility:
    """Effective runtime flags deciding whether a turn may read or persist state/memory."""

    can_extract_persistent_state: bool
    can_read_persistent_state: bool
    can_write_memory_embedding: bool
    can_read_memory_embeddings: bool
    memory_generation: int


def evaluate_user_capture_eligibility(user: User) -> UserCaptureEligibility:
    """Compute effective capture/retention permissions from account controls.

    - `memory_retention_enabled == False`: pauses both persistent state extraction and
      long-term conversation memory embedding writes/reads (turns stay ephemeral).
    - `state_capture_enabled == False`: pauses persistent AURA preference capture while
      leaving non-state conversation retention unchanged.
    """
    can_persist_memory = bool(user.is_active and user.memory_retention_enabled)
    can_capture_state = bool(can_persist_memory and user.state_capture_enabled)
    return UserCaptureEligibility(
        can_extract_persistent_state=can_capture_state,
        can_read_persistent_state=bool(user.is_active and user.memory_retention_enabled),
        can_write_memory_embedding=can_persist_memory,
        can_read_memory_embeddings=can_persist_memory,
        memory_generation=user.memory_generation,
    )


def is_message_eligible_for_state_extraction(user: User, message: Message) -> bool:
    """Return True only when the account permits state capture AND the message was not cleared."""
    if not evaluate_user_capture_eligibility(user).can_extract_persistent_state:
        return False
    if not message.state_extraction_eligible:
        return False
    if user.preferences_cleared_at is not None and message.created_at <= user.preferences_cleared_at:
        return False
    return True


def filter_eligible_memory_embeddings_query(
    stmt: Select, user: User
) -> Select:
    """Apply owner, retention, soft-delete, and erasure-cutoff filters to a MemoryEmbedding query."""
    filtered = stmt.where(
        MemoryEmbedding.user_id == user.id,
        MemoryEmbedding.is_eligible.is_(True),
        MemoryEmbedding.deleted_at.is_(None),
    )
    if user.preferences_cleared_at is not None:
        filtered = filtered.where(MemoryEmbedding.created_at > user.preferences_cleared_at)
    return filtered


def filter_eligible_messages_for_memory_query(
    stmt: Select, user: User
) -> Select:
    """Restrict Message queries so erased transcripts cannot regenerate memories or preferences."""
    filtered = stmt.where(
        Message.user_id == user.id,
        Message.state_extraction_eligible.is_(True),
    )
    if user.preferences_cleared_at is not None:
        filtered = filtered.where(Message.created_at > user.preferences_cleared_at)
    return filtered
