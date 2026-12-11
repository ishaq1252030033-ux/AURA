"""Frozen retrieval configuration and similarity/threshold helpers."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings

NamespacePolicy = Literal["owner_and_system", "owner_and_conversation"]


class RetrievalConfig(BaseModel):
    """Server-side retrieval configuration frozen cleanly in diagnostic & tool records."""

    model_config = ConfigDict(extra="forbid")

    top_k: int = Field(default=4, ge=1, le=20)
    min_similarity: float = Field(default=0.25, ge=0.0, le=1.0)
    max_tokens: int = Field(default=1200, ge=64, le=4096)
    namespace_policy: NamespacePolicy = "owner_and_system"
    embedding_model: str
    embedding_revision: str
    embedding_dimension: int
    chunking_version: str
    similarity_metric: Literal["cosine"] = "cosine"
    distance_operator: Literal["pgvector_<=>_cosine_distance"] = "pgvector_<=>_cosine_distance"
    dedupe_by_message: bool = True

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        top_k: int | None = None,
        min_similarity: float | None = None,
        max_tokens: int | None = None,
        namespace_policy: NamespacePolicy | None = None,
    ) -> "RetrievalConfig":
        return cls(
            top_k=top_k if top_k is not None else settings.retrieval_default_top_k,
            min_similarity=(
                min_similarity if min_similarity is not None else settings.retrieval_min_similarity
            ),
            max_tokens=max_tokens if max_tokens is not None else settings.retrieval_max_tokens,
            namespace_policy=(
                namespace_policy
                if namespace_policy is not None
                else settings.retrieval_namespace_policy
            ),
            embedding_model=settings.embedding_model_name,
            embedding_revision=settings.embedding_model_revision,
            embedding_dimension=settings.embedding_dimension,
            chunking_version=settings.embedding_chunking_version,
        )


def cosine_distance_to_similarity(distance: float) -> float:
    """Convert pgvector cosine distance (`1 - cos_sim`) to bounded cosine similarity."""
    return round(max(-1.0, min(1.0, 1.0 - float(distance))), 6)


def make_chunk_source_id(*, document_id: uuid.UUID, chunk_index: int) -> str:
    """Build deterministic short citation source ID for a document chunk."""
    return f"doc:{str(document_id).split('-')[0]}:c{chunk_index}"
