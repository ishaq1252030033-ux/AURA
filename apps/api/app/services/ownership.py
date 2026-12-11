"""Centralized owner-scoped query and lookup helpers returning 404 for cross-owner or missing IDs.

Future modules (chat streaming, document uploads/downloads, RAG, experiments, reports) MUST use
these helpers or equivalent `(id, user_id)` predicates rather than querying by primary key alone.
"""

from __future__ import annotations

import uuid
from typing import TypeVar

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.models import (
    Base,
    CaseRun,
    Conversation,
    Document,
    DocumentChunk,
    EvaluationLabel,
    Experiment,
    Job,
    Message,
    ModelCall,
    Run,
    StateEvent,
    StateItem,
    Task,
)

ModelT = TypeVar("ModelT", bound=Base)


def get_owned_or_404(
    db: Session,
    model: type[ModelT],
    *,
    resource_id: uuid.UUID,
    user_id: uuid.UUID,
    resource_label: str = "Resource",
) -> ModelT:
    """Fetch a single resource owned by `user_id` or raise 404 without leaking existence."""
    row = db.execute(
        select(model).where(
            getattr(model, "id") == resource_id,
            getattr(model, "user_id") == user_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message=f"{resource_label} was not found.",
        )
    return row


def list_user_conversations(
    db: Session, *, user_id: uuid.UUID, limit: int = 100, offset: int = 0
) -> list[Conversation]:
    """List conversations belonging strictly to `user_id` ordered by recent activity."""
    return list(
        db.execute(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(desc(Conversation.updated_at), desc(Conversation.created_at))
            .limit(limit)
            .offset(offset)
        ).scalars()
    )


def get_user_conversation_or_404(
    db: Session, *, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> Conversation:
    return get_owned_or_404(
        db,
        Conversation,
        resource_id=conversation_id,
        user_id=user_id,
        resource_label="Conversation",
    )


def list_conversation_messages(
    db: Session, *, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> list[Message]:
    """Ensure conversation ownership and return ordered messages for `user_id`."""
    get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)
    return list(
        db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.user_id == user_id,
            )
            .order_by(Message.sequence_num.asc())
        ).scalars()
    )


def list_conversation_messages_paginated(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    limit: int = 50,
    before_seq: int | None = None,
) -> tuple[list[Message], int, bool]:
    """Ensure ownership and return chronological window of latest messages plus total/has_older flags."""
    get_user_conversation_or_404(db, conversation_id=conversation_id, user_id=user_id)
    total_count = int(
        db.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id == conversation_id,
                Message.user_id == user_id,
            )
        ).scalar_one()
        or 0
    )
    stmt = select(Message).where(
        Message.conversation_id == conversation_id,
        Message.user_id == user_id,
    )
    if before_seq is not None:
        stmt = stmt.where(Message.sequence_num < before_seq)
    desc_rows = list(
        db.execute(stmt.order_by(Message.sequence_num.desc()).limit(limit)).scalars()
    )
    chronological = list(reversed(desc_rows))
    if not chronological:
        return [], total_count, False
    oldest_seq = chronological[0].sequence_num
    has_older = (
        db.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id == conversation_id,
                Message.user_id == user_id,
                Message.sequence_num < oldest_seq,
            )
        ).scalar_one()
        > 0
    )
    return chronological, total_count, has_older


def get_user_message_or_404(
    db: Session, *, message_id: uuid.UUID, user_id: uuid.UUID
) -> Message:
    return get_owned_or_404(
        db, Message, resource_id=message_id, user_id=user_id, resource_label="Message"
    )


def get_user_task_or_404(db: Session, *, task_id: uuid.UUID, user_id: uuid.UUID) -> Task:
    return get_owned_or_404(
        db, Task, resource_id=task_id, user_id=user_id, resource_label="Task"
    )


def list_user_state_items(db: Session, *, user_id: uuid.UUID) -> list[StateItem]:
    return list(
        db.execute(
            select(StateItem)
            .where(StateItem.user_id == user_id)
            .order_by(desc(StateItem.updated_at))
        ).scalars()
    )


def get_user_state_item_or_404(
    db: Session, *, state_item_id: uuid.UUID, user_id: uuid.UUID
) -> StateItem:
    return get_owned_or_404(
        db,
        StateItem,
        resource_id=state_item_id,
        user_id=user_id,
        resource_label="State item",
    )


def get_user_state_event_or_404(
    db: Session, *, state_event_id: uuid.UUID, user_id: uuid.UUID
) -> StateEvent:
    return get_owned_or_404(
        db,
        StateEvent,
        resource_id=state_event_id,
        user_id=user_id,
        resource_label="State event",
    )


def list_user_documents(db: Session, *, user_id: uuid.UUID) -> list[Document]:
    return list(
        db.execute(
            select(Document)
            .where(Document.user_id == user_id)
            .order_by(desc(Document.created_at))
        ).scalars()
    )


def get_user_document_or_404(
    db: Session, *, document_id: uuid.UUID, user_id: uuid.UUID
) -> Document:
    return get_owned_or_404(
        db,
        Document,
        resource_id=document_id,
        user_id=user_id,
        resource_label="Document",
    )


def get_user_document_chunk_or_404(
    db: Session, *, chunk_id: uuid.UUID, user_id: uuid.UUID
) -> DocumentChunk:
    return get_owned_or_404(
        db,
        DocumentChunk,
        resource_id=chunk_id,
        user_id=user_id,
        resource_label="Document chunk",
    )


def get_user_run_or_404(db: Session, *, run_id: uuid.UUID, user_id: uuid.UUID) -> Run:
    return get_owned_or_404(
        db, Run, resource_id=run_id, user_id=user_id, resource_label="Run"
    )


def get_user_model_call_or_404(
    db: Session, *, model_call_id: uuid.UUID, user_id: uuid.UUID
) -> ModelCall:
    return get_owned_or_404(
        db,
        ModelCall,
        resource_id=model_call_id,
        user_id=user_id,
        resource_label="Model call",
    )


def get_user_job_or_404(db: Session, *, job_id: uuid.UUID, user_id: uuid.UUID) -> Job:
    return get_owned_or_404(
        db, Job, resource_id=job_id, user_id=user_id, resource_label="Job"
    )


def list_user_experiments(db: Session, *, user_id: uuid.UUID) -> list[Experiment]:
    return list(
        db.execute(
            select(Experiment)
            .where(Experiment.user_id == user_id)
            .order_by(desc(Experiment.created_at))
        ).scalars()
    )


def get_user_experiment_or_404(
    db: Session, *, experiment_id: uuid.UUID, user_id: uuid.UUID
) -> Experiment:
    return get_owned_or_404(
        db,
        Experiment,
        resource_id=experiment_id,
        user_id=user_id,
        resource_label="Experiment",
    )


def get_user_case_run_or_404(
    db: Session, *, case_run_id: uuid.UUID, user_id: uuid.UUID
) -> CaseRun:
    return get_owned_or_404(
        db,
        CaseRun,
        resource_id=case_run_id,
        user_id=user_id,
        resource_label="Case run",
    )


def get_user_evaluation_label_or_404(
    db: Session, *, label_id: uuid.UUID, user_id: uuid.UUID
) -> EvaluationLabel:
    return get_owned_or_404(
        db,
        EvaluationLabel,
        resource_id=label_id,
        user_id=user_id,
        resource_label="Evaluation label",
    )
