"""Shared baseline system interface and typed context contracts (Module 9)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Conversation, Message, Run, User
from app.models.context_budget import ContextSegment
from app.retrieval.embeddings import SentenceTransformerEmbeddingService

BaselineSystemType = Literal["s1", "s2", "s3", "s4"]


class BaselineContextSegmentSpec(BaseModel):
    """Serializable ContextSegment plus provenance for baseline telemetry."""

    model_config = ConfigDict(extra="forbid")

    segment_id: str
    kind: str
    label: str
    content: str
    priority: int

    def to_context_segment(self) -> ContextSegment:
        return ContextSegment(
            segment_id=self.segment_id,
            kind=self.kind,
            label=self.label,
            content=self.content,
            priority=self.priority,
        )


class BaselineContextBundle(BaseModel):
    """Complete, strictly isolated context payload produced for one baseline run."""

    model_config = ConfigDict(extra="forbid")

    system_type: BaselineSystemType
    context_method_version: str
    segments: list[BaselineContextSegmentSpec] = Field(default_factory=list)
    rag_context_blocks: list[tuple[str, str]] = Field(default_factory=list)
    planner_context_label: str | None = None
    planner_context_summary: str | None = None
    retrieval_record: dict[str, Any] = Field(default_factory=dict)


class BaselineSystemPolicy(ABC):
    """Shared abstract system policy implemented cleanly by S1, S2, S3, and S4."""

    system_type: BaselineSystemType
    context_method_version: str
    executed_stages: tuple[str, ...]
    indexes_memory_on_finalize: bool = False

    @abstractmethod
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
        """Build allowed context segments for the active baseline method only."""
