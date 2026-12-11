"""Typed Pydantic contracts for Module 7 document ingestion, source viewing, RAG, and calculator tools."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.retrieval.config import RetrievalConfig
from app.tools.calculator import CalculatorResult
from app.tools.contracts import ToolExecutionRecord
from app.tools.document_rag import DocumentDiagnosticAnswerResult, DocumentRagResult


class DocumentJobSummaryOut(BaseModel):
    """Latest ingestion job summary attached to a Document response."""

    job_id: uuid.UUID
    status: str
    stage: str | None = None
    attempts: int
    max_attempts: int
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DocumentResponse(BaseModel):
    """Owner-scoped document metadata and ingestion status."""

    id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    content_hash: str
    status: Literal["uploading", "processing", "ready", "failed", "cancelled"]
    active_version: int
    target_version: int
    chunk_count: int | None = None
    page_count: int | None = None
    has_custom_page_labels: bool = False
    page_numbering_note: str | None = None
    chunking_version: str | None = None
    embedding_model: str | None = None
    embedding_revision: str | None = None
    error_message: str | None = None
    preview_excerpt: str | None = None
    duplicate_of_document_id: uuid.UUID | None = None
    latest_job: DocumentJobSummaryOut | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    """Envelope listing owned documents plus active embedding/upload configuration."""

    documents: list[DocumentResponse]
    max_upload_bytes: int
    allowed_extensions: list[str]
    retrieval_config: RetrievalConfig


class DocumentDeleteResponse(BaseModel):
    """Confirmation payload after document and physical cleanup deletion."""

    deleted: bool = True
    document_id: uuid.UUID
    chunks_deleted: int
    jobs_cancelled: int
    file_deleted: bool
    cleanup_status: Literal["completed", "pending_retry"]
    cleanup_error: str | None = None


class DocumentChunkSourceResponse(BaseModel):
    """Authorized source-viewer payload for one document chunk."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    source_id: str
    mime_type: str
    ingestion_version: int
    chunk_index: int
    chunk_text: str
    page_number: int | None = None
    printed_page_label: str | None = None
    section_title: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    token_count: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    chunking_version: str | None = None
    embedding_model: str | None = None
    embedding_revision: str | None = None
    page_numbering_note: str
    original_file_url: str


class DocumentSearchRequest(BaseModel):
    """Preview retrieval over selected owned ready documents."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=1000)
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    top_k: int | None = Field(default=None, ge=1, le=20)
    min_similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=64, le=4096)


class DocumentSearchResponse(BaseModel):
    """Typed retrieval preview response pairing `DocumentRagResult` and `ToolExecutionRecord`."""

    rag_result: DocumentRagResult
    tool_record: ToolExecutionRecord


class DocumentAskRequest(BaseModel):
    """Bounded 'Ask this document' diagnostic query against selected ready documents."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=1000)
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    top_k: int | None = Field(default=None, ge=1, le=20)
    min_similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=64, le=4096)


class DocumentAskResponse(BaseModel):
    """Bounded diagnostic RAG Q&A response."""

    result: DocumentDiagnosticAnswerResult


class CalculatorDiagnosticRequest(BaseModel):
    """Input payload for the bounded calculator tool diagnostic."""

    model_config = ConfigDict(extra="forbid")

    expression: str = Field(..., min_length=1, max_length=256)


class CalculatorDiagnosticResponse(BaseModel):
    """Typed calculator diagnostic output and shared tool execution contract."""

    calculator: CalculatorResult
    tool_record: ToolExecutionRecord
