"""Validated document upload checks and durable private storage cleanup helpers."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.db.models import StorageCleanup

ALLOWED_DOC_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
}

ALLOWED_DOC_MIME_MAP: dict[str, set[str]] = {
    ".pdf": {"application/pdf", "application/x-pdf", "application/octet-stream"},
    ".txt": {"text/plain", "application/octet-stream"},
    ".md": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
    ".markdown": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
}

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class ValidatedUploadMetadata:
    """Validated upload metadata derived from filename, size, and actual file bytes."""

    display_filename: str
    extension: str
    canonical_mime_type: str
    size_bytes: int
    content_hash: str


def sanitize_display_filename(raw_name: str | None, *, max_length: int) -> str:
    """Extract safe display basename only (never used for filesystem storage paths)."""
    candidate = (raw_name or "").replace("\\", "/").split("/")[-1].strip()
    candidate = _CONTROL_CHAR_RE.sub("", candidate)
    if not candidate or candidate in {".", ".."}:
        raise ApiError(
            status_code=400,
            code="INVALID_FILENAME",
            message="Uploaded filename cannot be empty.",
        )
    if len(candidate) > max_length:
        raise ApiError(
            status_code=400,
            code="FILENAME_TOO_LONG",
            message=f"Filename exceeds maximum length of {max_length} characters.",
        )
    return candidate


def validate_upload_bytes(
    *,
    filename: str | None,
    declared_content_type: str | None,
    payload: bytes,
    settings: Settings,
) -> ValidatedUploadMetadata:
    """Validate extension, declared MIME, byte ceiling, non-empty payload, and magic/UTF-8 content."""
    clean_name = sanitize_display_filename(
        filename, max_length=settings.document_max_filename_length
    )
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        raise ApiError(
            status_code=415,
            code="UNSUPPORTED_DOCUMENT_TYPE",
            message="Only PDF (.pdf), plain text (.txt), and Markdown (.md) files are supported.",
            details={"allowed_extensions": [".pdf", ".txt", ".md"]},
        )

    size_bytes = len(payload)
    if size_bytes == 0:
        raise ApiError(
            status_code=400,
            code="EMPTY_DOCUMENT",
            message="Uploaded file is empty (0 bytes).",
        )
    if size_bytes > settings.document_max_upload_bytes:
        raise ApiError(
            status_code=413,
            code="DOCUMENT_TOO_LARGE",
            message=(
                f"File size ({size_bytes} bytes) exceeds configured limit "
                f"({settings.document_max_upload_bytes} bytes)."
            ),
        )

    norm_declared = (declared_content_type or "").split(";")[0].strip().lower()
    if norm_declared and norm_declared not in ALLOWED_DOC_MIME_MAP[ext]:
        raise ApiError(
            status_code=415,
            code="UNSUPPORTED_DOCUMENT_TYPE",
            message=f"Content-Type '{norm_declared}' is incompatible with extension '{ext}'.",
        )

    if ext == ".pdf":
        header_window = payload[:1024]
        if b"%PDF-" not in header_window:
            raise ApiError(
                status_code=422,
                code="MALFORMED_PDF",
                message="File content does not match PDF header signature (%PDF-).",
            )
    else:
        if b"\x00" in payload:
            raise ApiError(
                status_code=422,
                code="INVALID_TEXT_ENCODING",
                message="Text/Markdown upload contains binary NUL bytes.",
            )
        try:
            decoded = payload.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_TEXT_ENCODING",
                message="Text/Markdown files must be valid UTF-8.",
            ) from exc
        if not decoded.strip():
            raise ApiError(
                status_code=422,
                code="EMPTY_DOCUMENT",
                message="Text/Markdown file contains no readable text.",
            )

    sha256 = hashlib.sha256(payload).hexdigest()
    return ValidatedUploadMetadata(
        display_filename=clean_name,
        extension=ext,
        canonical_mime_type=ALLOWED_DOC_EXTENSIONS[ext],
        size_bytes=size_bytes,
        content_hash=sha256,
    )


def build_storage_path(
    *, settings: Settings, user_id: uuid.UUID, document_id: uuid.UUID, extension: str
) -> Path:
    """Return server-owned storage path under server UUIDs (never trusting user filenames)."""
    root = settings.resolved_document_storage_root
    owner_dir = root / str(user_id)
    owner_dir.mkdir(parents=True, exist_ok=True)
    safe_ext = extension if extension in ALLOWED_DOC_EXTENSIONS else ".bin"
    return (owner_dir / f"{document_id}{safe_ext}").resolve()


def resolve_owned_storage_path(*, settings: Settings, storage_uri: str) -> Path:
    """Resolve `storage_uri` safely and verify it resides inside configured storage root."""
    root = settings.resolved_document_storage_root
    target = Path(storage_uri).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ApiError(
            status_code=403,
            code="INVALID_STORAGE_PATH",
            message="Document storage path escaped configured storage root.",
        ) from exc
    return target


def write_upload_atomic(target_path: Path, payload: bytes) -> None:
    """Write uploaded bytes via temp file + atomic replace cleanly."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + f".tmp.{uuid.uuid4().hex}")
    try:
        tmp_path.write_bytes(payload)
        os.replace(tmp_path, target_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def unlink_file_or_record_cleanup(
    db: Session,
    *,
    storage_uri: str,
    user_id: uuid.UUID | None,
    document_id: uuid.UUID | None,
    settings: Settings,
) -> tuple[bool, str | None]:
    """Delete physical file; record a durable retry entry in `storage_cleanups` if unlink fails."""
    try:
        target = resolve_owned_storage_path(settings=settings, storage_uri=storage_uri)
        if target.exists():
            os.unlink(target)
        return True, None
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"[:500]
        existing = db.execute(
            select(StorageCleanup).where(
                StorageCleanup.storage_uri == storage_uri,
                StorageCleanup.status != "completed",
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                StorageCleanup(
                    user_id=user_id,
                    document_id=document_id,
                    storage_uri=storage_uri,
                    status="pending",
                    attempts=1,
                    last_error=err,
                )
            )
        else:
            existing.attempts += 1
            existing.status = "pending"
            existing.last_error = err
        return False, err


def retry_pending_storage_cleanups(
    db: Session, *, settings: Settings, limit: int = 20
) -> tuple[int, int]:
    """Retry any pending/failed physical file deletions and mark completed cleanly."""
    rows = list(
        db.execute(
            select(StorageCleanup)
            .where(StorageCleanup.status.in_(("pending", "failed")))
            .order_by(StorageCleanup.created_at.asc())
            .limit(limit)
        ).scalars()
    )
    cleaned = 0
    still_pending = 0
    now = datetime.now(timezone.utc)

    for row in rows:
        try:
            target = resolve_owned_storage_path(settings=settings, storage_uri=row.storage_uri)
            if target.exists():
                os.unlink(target)
            row.status = "completed"
            row.last_error = None
            row.completed_at = now
            cleaned += 1
        except Exception as exc:
            row.attempts += 1
            row.status = "failed"
            row.last_error = f"{type(exc).__name__}: {exc}"[:500]
            still_pending += 1

    if rows:
        db.commit()
    return cleaned, still_pending
