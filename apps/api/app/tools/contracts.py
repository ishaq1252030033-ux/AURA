"""Common typed tool contract shared by calculator and document_rag (Module 7 & 8)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ToolName = Literal["calculator", "document_rag"]
ToolStatus = Literal["success", "error"]


class ToolSourceReference(BaseModel):
    """Unified source provenance returned by retrieval and RAG tools."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_type: Literal["document", "conversation_memory"]
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    source_message_id: uuid.UUID | None = None
    title: str
    page_number: int | None = None
    printed_page_label: str | None = None
    section_title: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    chunk_index: int | None = None
    excerpt: str
    cosine_similarity: float
    cosine_distance: float
    embedding_model: str
    embedding_revision: str


class ToolExecutionRecord(BaseModel):
    """Typed tool execution envelope shared across diagnostics and future LangGraph steps."""

    model_config = ConfigDict(extra="forbid")

    tool_name: ToolName
    validated_arguments: dict[str, Any] = Field(default_factory=dict)
    status: ToolStatus
    result: dict[str, Any] | None = None
    source_references: list[ToolSourceReference] = Field(default_factory=list)
    duration_ms: int = Field(ge=0)
    error_code: str | None = None
    error_message: str | None = None
    run_id: uuid.UUID | None = None
