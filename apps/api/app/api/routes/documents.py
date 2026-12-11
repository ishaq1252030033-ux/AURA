"""Authenticated owner-scoped document upload, ingestion control, source viewer, and RAG diagnostic routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import delete, desc, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.db.models import Document, DocumentChunk, Job, User
from app.db.session import get_db
from app.models.ollama_adapter import OllamaAdapter, OllamaAdapterError
from app.retrieval.config import RetrievalConfig, make_chunk_source_id
from app.retrieval.embeddings import get_embedding_service
from app.schemas.documents import (
    DocumentAskRequest,
    DocumentAskResponse,
    DocumentChunkSourceResponse,
    DocumentDeleteResponse,
    DocumentJobSummaryOut,
    DocumentListResponse,
    DocumentResponse,
    DocumentSearchRequest,
    DocumentSearchResponse,
)
from app.services.auth import AuthContext, get_current_user, require_authenticated_csrf
from app.services.document_storage import (
    build_storage_path,
    resolve_owned_storage_path,
    unlink_file_or_record_cleanup,
    validate_upload_bytes,
    write_upload_atomic,
)
from app.services.model_runs import enforce_diagnostic_rate_limit
from app.services.ownership import get_user_document_or_404
from app.tools.document_rag import answer_document_question, retrieve_document_chunks
from app.worker.document_worker import enqueue_document_ingestion_job

router = APIRouter(prefix="/documents", tags=["documents"])


def _get_ollama_adapter(request: Request) -> OllamaAdapter:
    return request.app.state.ollama_adapter


def _get_active_owned_document_or_404(
    db: Session, *, document_id: uuid.UUID, user_id: uuid.UUID
) -> Document:
    doc = get_user_document_or_404(db, document_id=document_id, user_id=user_id)
    if doc.deleted_at is not None:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Document was not found.",
        )
    return doc


def _build_document_response(db: Session, *, doc: Document) -> DocumentResponse:
    meta = dict(doc.metadata_json or {})
    chunk_count = None
    preview_excerpt = None

    if doc.active_version >= 1 and doc.status == "ready":
        active_chunks = list(
            db.execute(
                select(DocumentChunk)
                .where(
                    DocumentChunk.user_id == doc.user_id,
                    DocumentChunk.document_id == doc.id,
                    DocumentChunk.ingestion_version == doc.active_version,
                )
                .order_by(DocumentChunk.chunk_index.asc())
            ).scalars()
        )
        chunk_count = len(active_chunks)
        if active_chunks:
            preview_excerpt = active_chunks[0].chunk_text[:320]

    latest_job_row = db.execute(
        select(Job)
        .where(
            Job.user_id == doc.user_id,
            Job.document_id == doc.id,
            Job.job_type == "ingest_document",
        )
        .order_by(desc(Job.created_at))
        .limit(1)
    ).scalar_one_or_none()

    latest_job = (
        DocumentJobSummaryOut(
            job_id=latest_job_row.id,
            status=latest_job_row.status,
            stage=latest_job_row.stage,
            attempts=latest_job_row.attempts,
            max_attempts=latest_job_row.max_attempts,
            error_message=latest_job_row.error_message,
            started_at=latest_job_row.started_at,
            finished_at=latest_job_row.finished_at,
        )
        if latest_job_row is not None
        else None
    )

    dup_raw = meta.get("duplicate_of_document_id")
    dup_uuid = uuid.UUID(str(dup_raw)) if dup_raw else None

    return DocumentResponse(
        id=doc.id,
        filename=doc.filename,
        mime_type=doc.mime_type,
        size_bytes=doc.size_bytes,
        content_hash=doc.content_hash,
        status=doc.status,  # type: ignore[arg-type]
        active_version=doc.active_version,
        target_version=doc.target_version,
        chunk_count=chunk_count,
        page_count=meta.get("page_count"),
        has_custom_page_labels=bool(meta.get("has_custom_page_labels", False)),
        page_numbering_note=meta.get("page_numbering_note"),
        chunking_version=doc.chunking_version,
        embedding_model=doc.embedding_model,
        embedding_revision=doc.embedding_revision,
        error_message=doc.error_message,
        preview_excerpt=preview_excerpt,
        duplicate_of_document_id=dup_uuid,
        latest_job=latest_job,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _assert_owned_selected_documents(
    db: Session, *, user_id: uuid.UUID, document_ids: list[uuid.UUID] | None
) -> None:
    if not document_ids:
        return
    for doc_id in document_ids:
        _get_active_owned_document_or_404(db, document_id=doc_id, user_id=user_id)


@router.get(
    "",
    response_model=DocumentListResponse,
    summary="List owner-scoped documents and ingestion statuses",
)
def list_documents(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentListResponse:
    response.headers["Cache-Control"] = "no-store"
    docs = list(
        db.execute(
            select(Document)
            .where(Document.user_id == current_user.id, Document.deleted_at.is_(None))
            .order_by(desc(Document.created_at))
        ).scalars()
    )
    return DocumentListResponse(
        documents=[_build_document_response(db, doc=d) for d in docs],
        max_upload_bytes=settings.document_max_upload_bytes,
        allowed_extensions=[".pdf", ".txt", ".md"],
        retrieval_config=RetrievalConfig.from_settings(settings),
    )


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload PDF, TXT, or Markdown and enqueue background ingestion",
)
async def upload_document(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentResponse:
    max_bytes = settings.document_max_upload_bytes
    raw_bytes = await file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise ApiError(
            status_code=413,
            code="DOCUMENT_TOO_LARGE",
            message=f"File size exceeds configured limit ({max_bytes} bytes).",
        )

    validated = validate_upload_bytes(
        filename=file.filename,
        declared_content_type=file.content_type,
        payload=raw_bytes,
        settings=settings,
    )

    # Strict owner-scoped duplicate detection (never queries across other users).
    dup_doc = db.execute(
        select(Document)
        .where(
            Document.user_id == auth.user.id,
            Document.content_hash == validated.content_hash,
            Document.deleted_at.is_(None),
        )
        .order_by(Document.created_at.asc())
        .limit(1)
    ).scalar_one_or_none()

    doc_id = uuid.uuid4()
    storage_path = build_storage_path(
        settings=settings,
        user_id=auth.user.id,
        document_id=doc_id,
        extension=validated.extension,
    )
    write_upload_atomic(storage_path, raw_bytes)

    metadata: dict[str, str | None] = {}
    if dup_doc is not None:
        metadata["duplicate_of_document_id"] = str(dup_doc.id)

    try:
        doc = Document(
            id=doc_id,
            user_id=auth.user.id,
            filename=validated.display_filename,
            mime_type=validated.canonical_mime_type,
            storage_uri=str(storage_path),
            size_bytes=validated.size_bytes,
            content_hash=validated.content_hash,
            status="uploading",
            active_version=0,
            target_version=1,
            metadata_json=metadata or None,
        )
        db.add(doc)
        db.flush()
        enqueue_document_ingestion_job(db, document=doc, settings=settings)
        db.commit()
        db.refresh(doc)
    except Exception:
        db.rollback()
        try:
            if storage_path.exists():
                storage_path.unlink()
        except OSError:
            pass
        raise

    return _build_document_response(db, doc=doc)


@router.post(
    "/search",
    response_model=DocumentSearchResponse,
    summary="Preview top-k chunk retrieval for selected owned ready documents",
)
async def search_documents(
    payload: DocumentSearchRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentSearchResponse:
    response.headers["Cache-Control"] = "no-store"
    _assert_owned_selected_documents(
        db, user_id=auth.user.id, document_ids=payload.document_ids
    )
    cfg = RetrievalConfig.from_settings(
        settings,
        top_k=payload.top_k,
        min_similarity=payload.min_similarity,
        max_tokens=payload.max_tokens,
    )
    rag_res, tool_rec = await retrieve_document_chunks(
        db,
        user=auth.user,
        query=payload.query,
        selected_document_ids=payload.document_ids,
        settings=settings,
        config=cfg,
        embedding_service=get_embedding_service(settings),
    )
    return DocumentSearchResponse(rag_result=rag_res, tool_record=tool_rec)


@router.post(
    "/ask",
    response_model=DocumentAskResponse,
    summary="Bounded 'Ask this document' diagnostic Q&A with validated source citations",
)
async def ask_documents_diagnostic(
    payload: DocumentAskRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(_get_ollama_adapter),
) -> DocumentAskResponse:
    response.headers["Cache-Control"] = "no-store"
    enforce_diagnostic_rate_limit(db, user_id=auth.user.id, settings=settings)
    _assert_owned_selected_documents(
        db, user_id=auth.user.id, document_ids=payload.document_ids
    )
    cfg = RetrievalConfig.from_settings(
        settings,
        top_k=payload.top_k,
        min_similarity=payload.min_similarity,
        max_tokens=payload.max_tokens,
    )
    try:
        res = await answer_document_question(
            db,
            user=auth.user,
            query=payload.query,
            selected_document_ids=payload.document_ids,
            adapter=adapter,
            settings=settings,
            config=cfg,
            embedding_service=get_embedding_service(settings),
        )
    except OllamaAdapterError as exc:
        raise exc.to_api_error() from exc
    return DocumentAskResponse(result=res)


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
    summary="Get owner-scoped document details and ingestion job status",
)
def get_document_detail(
    document_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    response.headers["Cache-Control"] = "no-store"
    doc = _get_active_owned_document_or_404(db, document_id=document_id, user_id=current_user.id)
    return _build_document_response(db, doc=doc)


@router.get(
    "/{document_id}/chunks/{chunk_id}",
    response_model=DocumentChunkSourceResponse,
    summary="Inspect an authorized cited document chunk with physical page and section metadata",
)
def get_document_chunk_source(
    document_id: uuid.UUID,
    chunk_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentChunkSourceResponse:
    response.headers["Cache-Control"] = "no-store"
    doc = _get_active_owned_document_or_404(db, document_id=document_id, user_id=current_user.id)
    if doc.status != "ready" or doc.active_version < 1:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Document source chunk is not available.",
        )

    chunk = db.execute(
        select(DocumentChunk).where(
            DocumentChunk.id == chunk_id,
            DocumentChunk.document_id == doc.id,
            DocumentChunk.user_id == current_user.id,
            DocumentChunk.ingestion_version == doc.active_version,
        )
    ).scalar_one_or_none()
    if chunk is None:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Document source chunk was not found.",
        )

    meta = dict(chunk.metadata_json or {})
    doc_meta = dict(doc.metadata_json or {})
    page_note = str(
        doc_meta.get(
            "page_numbering_note",
            "Physical 1-based PDF page numbers are shown; printed page labels are listed alongside if different.",
        )
    )
    return DocumentChunkSourceResponse(
        chunk_id=chunk.id,
        document_id=doc.id,
        document_title=doc.filename,
        source_id=make_chunk_source_id(document_id=doc.id, chunk_index=chunk.chunk_index),
        mime_type=doc.mime_type,
        ingestion_version=chunk.ingestion_version,
        chunk_index=chunk.chunk_index,
        chunk_text=chunk.chunk_text,
        page_number=chunk.page_number,
        printed_page_label=meta.get("printed_page_label"),
        section_title=chunk.section_title,
        line_start=meta.get("line_start"),
        line_end=meta.get("line_end"),
        token_count=chunk.token_count,
        char_start=chunk.char_start,
        char_end=chunk.char_end,
        chunking_version=chunk.chunking_version,
        embedding_model=chunk.embedding_model,
        embedding_revision=chunk.embedding_revision,
        page_numbering_note=page_note,
        original_file_url=(
            f"/api/documents/{doc.id}/file#page={chunk.page_number}"
            if chunk.page_number is not None
            else f"/api/documents/{doc.id}/file"
        ),
    )


@router.get(
    "/{document_id}/file",
    summary="Stream owner-scoped original uploaded file with safe headers",
)
def get_document_original_file(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    doc = _get_active_owned_document_or_404(db, document_id=document_id, user_id=current_user.id)
    file_path = resolve_owned_storage_path(settings=settings, storage_uri=doc.storage_uri)
    if not file_path.is_file():
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Original uploaded document file was not found.",
        )

    # Serve text/markdown strictly as text/plain; PDFs remain application/pdf so #page=N works cleanly.
    media_type = "application/pdf" if doc.mime_type == "application/pdf" else "text/plain; charset=utf-8"
    safe_name = doc.filename.replace('"', "").replace("\r", "").replace("\n", "")
    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="{safe_name}"',
    }
    if doc.mime_type != "application/pdf":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return FileResponse(path=file_path, media_type=media_type, headers=headers)


@router.post(
    "/{document_id}/retry",
    response_model=DocumentResponse,
    summary="Retry failed or cancelled document ingestion",
)
def retry_document_ingestion(
    document_id: uuid.UUID,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentResponse:
    doc = db.execute(
        select(Document)
        .where(
            Document.id == document_id,
            Document.user_id == auth.user.id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if doc is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Document was not found.")
    if doc.status not in ("failed", "cancelled"):
        raise ApiError(
            status_code=409,
            code="INVALID_DOCUMENT_STATE",
            message=f"Cannot retry ingestion while document is in status '{doc.status}'.",
        )

    file_path = resolve_owned_storage_path(settings=settings, storage_uri=doc.storage_uri)
    if not file_path.is_file():
        raise ApiError(
            status_code=404,
            code="SOURCE_FILE_MISSING",
            message="Source binary is no longer present on disk; re-upload the document.",
        )

    doc.target_version += 1
    doc.status = "uploading"
    doc.error_message = None
    enqueue_document_ingestion_job(db, document=doc, settings=settings)
    db.commit()
    db.refresh(doc)
    return _build_document_response(db, doc=doc)


@router.post(
    "/{document_id}/cancel",
    response_model=DocumentResponse,
    summary="Cancel queued or processing document ingestion cleanly",
)
def cancel_document_ingestion(
    document_id: uuid.UUID,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    now = datetime.now(timezone.utc)
    doc = db.execute(
        select(Document)
        .where(
            Document.id == document_id,
            Document.user_id == auth.user.id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if doc is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Document was not found.")
    if doc.status not in ("uploading", "processing"):
        raise ApiError(
            status_code=409,
            code="INVALID_DOCUMENT_STATE",
            message=f"Cannot cancel document in status '{doc.status}'.",
        )

    doc.status = "cancelled"
    doc.error_message = "Ingestion cancelled by user."
    db.execute(
        update(Job)
        .where(
            Job.user_id == auth.user.id,
            Job.document_id == doc.id,
            Job.status.in_(("pending", "leased", "running")),
        )
        .values(
            status="cancelled",
            stage="cancelled",
            finished_at=now,
            lease_expires_at=None,
            error_message="Cancelled by user.",
        )
    )
    # Remove any uncommitted target-version chunks if present
    db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.user_id == auth.user.id,
            DocumentChunk.document_id == doc.id,
            DocumentChunk.ingestion_version != doc.active_version,
        )
    )
    db.commit()
    db.refresh(doc)
    return _build_document_response(db, doc=doc)


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    summary="Delete document, its chunks/vectors immediately, cancel active jobs, and clean up disk",
)
def delete_document(
    document_id: uuid.UUID,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentDeleteResponse:
    now = datetime.now(timezone.utc)
    doc = db.execute(
        select(Document)
        .where(
            Document.id == document_id,
            Document.user_id == auth.user.id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if doc is None:
        raise ApiError(status_code=404, code="RESOURCE_NOT_FOUND", message="Document was not found.")

    storage_uri = doc.storage_uri
    chunks_deleted = (
        db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.user_id == auth.user.id,
                DocumentChunk.document_id == doc.id,
            )
        ).rowcount
        or 0
    )
    jobs_cancelled = (
        db.execute(
            update(Job)
            .where(
                Job.user_id == auth.user.id,
                Job.document_id == doc.id,
                Job.status.in_(("pending", "leased", "running")),
            )
            .values(
                status="cancelled",
                stage="cancelled",
                finished_at=now,
                lease_expires_at=None,
                error_message="Document deleted by user.",
            )
        ).rowcount
        or 0
    )
    db.execute(delete(Document).where(Document.id == doc.id, Document.user_id == auth.user.id))
    db.commit()

    file_ok, cleanup_err = unlink_file_or_record_cleanup(
        db,
        storage_uri=storage_uri,
        user_id=auth.user.id,
        document_id=document_id,
        settings=settings,
    )
    if not file_ok:
        db.commit()

    return DocumentDeleteResponse(
        deleted=True,
        document_id=document_id,
        chunks_deleted=chunks_deleted,
        jobs_cancelled=jobs_cancelled,
        file_deleted=file_ok,
        cleanup_status="completed" if file_ok else "pending_retry",
        cleanup_error=cleanup_err,
    )
