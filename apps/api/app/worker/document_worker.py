"""Durable PostgreSQL-backed document ingestion worker with leases, heartbeats, backoff, and fencing."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.agent.events import append_run_event
from app.agent.graph import ResourceGoneError, StaleWorkerFencedError, execute_aura_run
from app.baselines.runner import execute_baseline_run
from app.core.config import Settings
from app.db.models import (
    Conversation,
    Document,
    DocumentChunk,
    Job,
    Message,
    ModelCall,
    Run,
    StorageCleanup,
    User,
)
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import FrozenGenerationConfig, OllamaAdapter
from app.retrieval.chunking import ChunkUnitInput, ChunkingPolicy, chunk_document_units
from app.retrieval.embeddings import SentenceTransformerEmbeddingService, get_embedding_service
from app.retrieval.memory import index_message_for_memory
from app.services.document_storage import (
    resolve_owned_storage_path,
    retry_pending_storage_cleanups,
)

logger = logging.getLogger(__name__)

NON_RETRYABLE_PARSE_CODES = {
    "EMPTY_DOCUMENT",
    "MALFORMED_PDF",
    "PASSWORD_PROTECTED_PDF",
    "INVALID_TEXT_ENCODING",
    "PDF_PAGE_LIMIT_EXCEEDED",
    "DOCUMENT_TEXT_LIMIT_EXCEEDED",
    "NO_EXTRACTABLE_TEXT",
    "INVALID_STORAGE_PATH",
}


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    """In-memory snapshot of an atomically leased worker job."""

    job_id: uuid.UUID
    user_id: uuid.UUID
    document_id: uuid.UUID | None
    target_version: int
    attempts: int
    max_attempts: int
    fencing_token: int
    worker_id: str
    job_type: str = "ingest_document"
    run_id: uuid.UUID | None = None
    payload_json: dict[str, Any] = field(default_factory=dict)
    recovered_from_stage: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerStepOutcome:
    """Summary returned by `process_next_job_once` for observability and testing."""

    processed: bool
    job_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    outcome: str = "idle"
    detail: str | None = None
    cleaned_files: int = 0


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"


def enqueue_document_ingestion_job(
    db: Session,
    *,
    document: Document,
    settings: Settings,
) -> Job:
    """Create a pending `ingest_document` job tied cleanly to `(document.id, document.target_version)`."""
    job = Job(
        user_id=document.user_id,
        job_type="ingest_document",
        document_id=document.id,
        payload_json={
            "document_id": str(document.id),
            "target_version": document.target_version,
            "mime_type": document.mime_type,
        },
        status="pending",
        stage="queued",
        attempts=0,
        max_attempts=settings.worker_max_attempts,
        fencing_token=0,
        run_after=datetime.now(timezone.utc),
    )
    db.add(job)
    return job


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    settings: Settings,
    now: datetime | None = None,
) -> ClaimedJob | None:
    """Atomically claim one pending or expired-lease worker job using SKIP LOCKED."""
    current = now or datetime.now(timezone.utc)
    lease_until = current + timedelta(seconds=settings.worker_lease_seconds)

    while True:
        row = db.execute(
            select(Job)
            .where(
                Job.job_type.in_(
                    (
                        "ingest_document",
                        "execute_aura_turn",
                        "execute_baseline_turn",
                        "index_messages",
                        "execute_experiment_step",
                    )
                ),
                (
                    ((Job.status == "pending") & (Job.run_after <= current))
                    | (
                        Job.status.in_(("leased", "running"))
                        & Job.lease_expires_at.is_not(None)
                        & (Job.lease_expires_at < current)
                    )
                ),
            )
            .order_by(Job.run_after.asc(), Job.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        ).scalar_one_or_none()

        if row is None:
            db.rollback()
            return None

        was_expired_lease = row.status in ("leased", "running") and row.attempts >= 1
        prior_stage = row.stage

        if row.job_type in ("execute_aura_turn", "execute_baseline_turn"):
            run_id = row.run_id or (
                uuid.UUID(str(row.payload_json["run_id"]))
                if isinstance(row.payload_json, dict) and "run_id" in row.payload_json
                else None
            )
            run = (
                db.execute(
                    select(Run).where(Run.id == run_id, Run.user_id == row.user_id)
                ).scalar_one_or_none()
                if run_id is not None
                else None
            )
            if run is None or run.status in ("completed", "failed", "cancelled"):
                row.status = "cancelled" if (run is None or run.status == "cancelled") else run.status
                row.stage = row.status
                row.finished_at = current
                row.lease_expires_at = None
                db.commit()
                continue

            if row.attempts >= row.max_attempts:
                err_msg = f"AURA turn execution failed after exhausting {row.max_attempts} attempts."
                row.status = "failed"
                row.stage = "failed"
                row.finished_at = current
                row.lease_expires_at = None
                row.error_message = err_msg
                run.status = "failed"
                run.done_reason = "error"
                run.error_code = "WORKER_MAX_ATTEMPTS_EXCEEDED"
                run.error_message = err_msg
                run.finished_at = current
                append_run_event(
                    db,
                    user_id=row.user_id,
                    run_id=run.id,
                    attempt_number=run.attempt_count,
                    event_type="failed",
                    stage="finalize",
                    payload={"status": "failed", "error_code": run.error_code, "error_message": err_msg},
                    commit=False,
                )
                db.commit()
                continue

            # Crash recovery mid-LLM stage: record uncertain incomplete ModelCall so accounting stays honest!
            if was_expired_lease and prior_stage in ("extract", "plan", "respond"):
                purpose = "answer" if prior_stage == "respond" else prior_stage
                max_mc = db.execute(
                    select(func.coalesce(func.max(ModelCall.attempt_number), 0)).where(
                        ModelCall.run_id == run.id,
                        ModelCall.user_id == row.user_id,
                    )
                ).scalar_one()
                db.add(
                    ModelCall(
                        user_id=row.user_id,
                        run_id=run.id,
                        purpose=purpose,
                        attempt_number=int(max_mc) + 1,
                        is_retry=False,
                        model_name=run.model_name,
                        generation_config=run.generation_config,
                        schema_or_prompt_version=run.prompt_bundle_version,
                        status="failed",
                        started_at=row.started_at or current,
                        finished_at=current,
                        queue_wait_ms=0,
                        latency_ms=0,
                        accounting_complete=False,
                        token_source="unknown",
                        partial_output_chars=0,
                        error_code="WORKER_CRASH_INTERRUPTED",
                        error_message=f"Worker lease expired during stage '{prior_stage}'; provider usage unknown.",
                    )
                )

            row.attempts += 1
            row.fencing_token += 1
            row.status = "running"
            row.stage = prior_stage if was_expired_lease else "accepted"
            row.lease_owner = worker_id
            row.lease_expires_at = lease_until
            row.heartbeat_at = current
            if row.started_at is None:
                row.started_at = current
            claimed = ClaimedJob(
                job_id=row.id,
                user_id=row.user_id,
                document_id=None,
                target_version=1,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
                fencing_token=row.fencing_token,
                worker_id=worker_id,
                job_type=row.job_type,
                run_id=run.id,
                payload_json=dict(row.payload_json or {}),
                recovered_from_stage=prior_stage if was_expired_lease else None,
            )
            db.commit()
            return claimed

        if row.job_type == "execute_experiment_step":
            from app.db.models import Experiment

            exp_raw = (row.payload_json or {}).get("experiment_id") if isinstance(row.payload_json, dict) else None
            exp_id = uuid.UUID(str(exp_raw)) if exp_raw else None
            exp = (
                db.execute(
                    select(Experiment).where(Experiment.id == exp_id, Experiment.user_id == row.user_id)
                ).scalar_one_or_none()
                if exp_id is not None
                else None
            )
            if exp is None or exp.status in ("completed", "failed", "cancelled"):
                row.status = "cancelled" if (exp is None or exp.status == "cancelled") else exp.status
                row.stage = row.status
                row.finished_at = current
                row.lease_expires_at = None
                db.commit()
                continue
            if row.attempts >= row.max_attempts:
                err_msg = f"Experiment execution step failed after exhausting {row.max_attempts} attempts."
                row.status = "failed"
                row.stage = "failed"
                row.finished_at = current
                row.lease_expires_at = None
                row.error_message = err_msg
                exp.status = "failed"
                exp.error_message = err_msg
                exp.finished_at = current
                db.commit()
                continue
            row.attempts += 1
            row.fencing_token += 1
            row.status = "running"
            row.stage = "experiment_step"
            row.lease_owner = worker_id
            row.lease_expires_at = lease_until
            row.heartbeat_at = current
            if row.started_at is None:
                row.started_at = current
            claimed = ClaimedJob(
                job_id=row.id,
                user_id=row.user_id,
                document_id=None,
                target_version=1,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
                fencing_token=row.fencing_token,
                worker_id=worker_id,
                job_type="execute_experiment_step",
                run_id=None,
                payload_json=dict(row.payload_json or {}),
                recovered_from_stage=prior_stage if was_expired_lease else None,
            )
            db.commit()
            return claimed

        if row.job_type == "index_messages":
            if row.attempts >= row.max_attempts:
                row.status = "failed"
                row.stage = "failed"
                row.finished_at = current
                row.lease_expires_at = None
                db.commit()
                continue
            row.attempts += 1
            row.fencing_token += 1
            row.status = "running"
            row.stage = "indexing"
            row.lease_owner = worker_id
            row.lease_expires_at = lease_until
            row.heartbeat_at = current
            if row.started_at is None:
                row.started_at = current
            claimed = ClaimedJob(
                job_id=row.id,
                user_id=row.user_id,
                document_id=None,
                target_version=1,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
                fencing_token=row.fencing_token,
                worker_id=worker_id,
                job_type="index_messages",
                run_id=row.run_id,
                payload_json=dict(row.payload_json or {}),
            )
            db.commit()
            return claimed

        doc_id = row.document_id or (
            uuid.UUID(str(row.payload_json["document_id"]))
            if isinstance(row.payload_json, dict) and "document_id" in row.payload_json
            else None
        )
        target_version = int(
            (row.payload_json or {}).get("target_version", 1)
            if isinstance(row.payload_json, dict)
            else 1
        )
        doc = (
            db.execute(
                select(Document).where(
                    Document.id == doc_id,
                    Document.user_id == row.user_id,
                    Document.deleted_at.is_(None),
                )
            ).scalar_one_or_none()
            if doc_id is not None
            else None
        )

        # Cancelled or deleted before execution -> close cleanly and look for next job.
        if doc is None or doc.status == "cancelled" or doc.target_version != target_version:
            row.status = "cancelled"
            row.stage = "cancelled"
            row.finished_at = current
            row.lease_expires_at = None
            row.error_message = "Document was deleted, cancelled, or superseded before worker start."
            db.commit()
            continue

        # Exhausted attempts (e.g. crashed on final allowed attempt) -> fail permanently.
        if row.attempts >= row.max_attempts:
            err_msg = (
                "Document ingestion failed after exhausting maximum retry attempts "
                f"({row.max_attempts})."
            )
            row.status = "failed"
            row.stage = "failed"
            row.finished_at = current
            row.lease_expires_at = None
            row.error_message = err_msg
            doc.status = "failed"
            doc.error_message = err_msg
            db.commit()
            continue

        row.attempts += 1
        row.fencing_token += 1
        row.status = "running"
        row.stage = "extracting"
        row.lease_owner = worker_id
        row.lease_expires_at = lease_until
        row.heartbeat_at = current
        if row.started_at is None:
            row.started_at = current

        doc.status = "processing"
        doc.error_message = None

        claimed = ClaimedJob(
            job_id=row.id,
            user_id=row.user_id,
            document_id=doc.id,
            target_version=target_version,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            fencing_token=row.fencing_token,
            worker_id=worker_id,
            job_type="ingest_document",
        )
        db.commit()
        return claimed


def renew_job_lease_and_check_active(
    db: Session,
    *,
    claim: ClaimedJob,
    settings: Settings,
    stage: str | None = None,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Extend lease ONLY if our `(lease_owner, fencing_token)` still holds the lock and doc is active."""
    current = now or datetime.now(timezone.utc)
    job = db.execute(
        select(Job).where(Job.id == claim.job_id).with_for_update()
    ).scalar_one_or_none()
    if job is None:
        db.rollback()
        return False, "JOB_DELETED"
    if job.status == "cancelled":
        db.rollback()
        return False, "CANCELLED_OR_DELETED"
    if (
        job.lease_owner != claim.worker_id
        or job.fencing_token != claim.fencing_token
        or job.status != "running"
    ):
        db.rollback()
        return False, "STALE_FENCED"

    if claim.job_type == "execute_experiment_step":
        from app.db.models import Experiment

        exp_raw = (job.payload_json or {}).get("experiment_id") if isinstance(job.payload_json, dict) else None
        exp_row = (
            db.execute(
                select(Experiment).where(Experiment.id == uuid.UUID(str(exp_raw)), Experiment.user_id == claim.user_id)
            ).scalar_one_or_none()
            if exp_raw
            else None
        )
        if exp_row is None or exp_row.cancellation_requested_at is not None or exp_row.status in ("cancelled", "failed"):
            job.status = "cancelled"
            job.stage = "cancelled"
            job.finished_at = current
            job.lease_expires_at = None
            db.commit()
            return False, "CANCELLED_OR_DELETED"
    elif claim.job_type == "ingest_document":
        doc = db.execute(
            select(Document).where(
                Document.id == claim.document_id,
                Document.user_id == claim.user_id,
                Document.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
        if doc is None or doc.status == "cancelled" or doc.target_version != claim.target_version:
            job.status = "cancelled"
            job.stage = "cancelled"
            job.finished_at = current
            job.lease_expires_at = None
            db.commit()
            return False, "CANCELLED_OR_DELETED"

    job.heartbeat_at = current
    job.lease_expires_at = current + timedelta(seconds=settings.worker_lease_seconds)
    if stage is not None:
        job.stage = stage[:32]
    db.commit()
    return True, None


def run_isolated_parser_subprocess(
    *,
    storage_path: Path,
    mime_type: str,
    settings: Settings,
    api_root: Path | None = None,
) -> dict[str, Any]:
    """Run PDF/text/markdown extraction inside an isolated child Python process with timeout bounds."""
    resolved_api_root = api_root or Path(__file__).resolve().parents[2]
    payload = json.dumps(
        {
            "storage_path": str(storage_path),
            "mime_type": mime_type,
            "max_pdf_pages": settings.document_max_pdf_pages,
            "max_extracted_chars": settings.document_max_extracted_chars,
            "max_memory_mb": settings.document_parse_memory_limit_mb,
        }
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.worker.pdf_subprocess"],
            input=payload,
            capture_output=True,
            text=True,
            cwd=str(resolved_api_root),
            timeout=settings.document_parse_timeout_seconds,
            encoding="utf-8",
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error_code": "SUBPROCESS_TIMEOUT",
            "error_message": (
                f"Document extraction exceeded isolated parser timeout "
                f"({settings.document_parse_timeout_seconds:.1f}s)."
            ),
        }

    if proc.returncode != 0:
        return {
            "ok": False,
            "error_code": "PARSER_CRASHED",
            "error_message": f"Isolated parser exited cleanly with code {proc.returncode}.",
        }
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error_code": "PARSER_OUTPUT_INVALID",
            "error_message": "Isolated parser returned invalid JSON metadata.",
        }


def _record_job_failure(
    db: Session,
    *,
    claim: ClaimedJob,
    error_code: str,
    error_message: str,
    settings: Settings,
    retryable: bool,
) -> str:
    now = datetime.now(timezone.utc)
    job = db.execute(select(Job).where(Job.id == claim.job_id).with_for_update()).scalar_one_or_none()
    if job is None:
        db.rollback()
        return "deleted"
    if job.lease_owner != claim.worker_id or job.fencing_token != claim.fencing_token:
        db.rollback()
        return "stale_fenced"

    doc = db.execute(
        select(Document).where(
            Document.id == claim.document_id,
            Document.user_id == claim.user_id,
            Document.deleted_at.is_(None),
        )
    ).scalar_one_or_none()

    if doc is None or doc.status == "cancelled" or doc.target_version != claim.target_version:
        job.status = "cancelled"
        job.stage = "cancelled"
        job.finished_at = now
        job.lease_expires_at = None
        db.commit()
        return "cancelled"

    formatted_msg = f"[{error_code}] {error_message}"
    if retryable and job.attempts < job.max_attempts:
        delay = settings.worker_retry_backoff_seconds * (2 ** max(0, job.attempts - 1))
        job.status = "pending"
        job.stage = "retry_scheduled"
        job.lease_expires_at = None
        job.run_after = now + timedelta(seconds=delay)
        job.error_message = formatted_msg
        doc.error_message = f"Retry pending ({job.attempts}/{job.max_attempts}): {formatted_msg}"
        db.commit()
        return "retry_scheduled"

    job.status = "failed"
    job.stage = "failed"
    job.lease_expires_at = None
    job.finished_at = now
    job.error_message = formatted_msg
    doc.status = "failed"
    doc.error_message = formatted_msg
    db.commit()
    return "failed"


def _execute_aura_turn_job(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedJob,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    adapter_override: OllamaAdapter | None = None,
    stage_hook: Callable[[str], None] | None = None,
) -> WorkerStepOutcome:
    assert claim.run_id is not None
    stop_hb = threading.Event()

    def _hb_loop() -> None:
        while not stop_hb.wait(settings.worker_heartbeat_interval_seconds):
            try:
                with session_factory() as hb_db:
                    row = hb_db.execute(select(Job).where(Job.id == claim.job_id).with_for_update()).scalar_one_or_none()
                    if (
                        row is None
                        or row.lease_owner != claim.worker_id
                        or row.fencing_token != claim.fencing_token
                        or row.status != "running"
                    ):
                        break
                    now_ts = datetime.now(timezone.utc)
                    row.heartbeat_at = now_ts
                    row.lease_expires_at = now_ts + timedelta(seconds=settings.worker_lease_seconds)
                    hb_db.commit()
            except Exception:
                break

    hb_thread = threading.Thread(target=_hb_loop, daemon=True)
    hb_thread.start()

    async def _run_with_adapter() -> str:
        runner = execute_baseline_run if claim.job_type == "execute_baseline_turn" else execute_aura_run
        run_kwargs = (
            {"user_id": claim.user_id}
            if claim.job_type == "execute_baseline_turn"
            else {}
        )
        if adapter_override is not None:
            res = await runner(
                session_factory,
                run_id=claim.run_id,  # type: ignore[arg-type]
                adapter=adapter_override,
                settings=settings,
                embedding_service=embedding_service,
                job_id=claim.job_id,
                expected_fencing_token=claim.fencing_token,
                stage_hook=stage_hook,
                **run_kwargs,
            )
            return str(res.get("terminal_status") or res.get("status") or "completed")

        def _engine_provider():
            with session_factory() as tmp_db:
                return tmp_db.get_bind()

        coord = PostgresInferenceCoordinator(engine_provider=_engine_provider)
        owned_adapter = OllamaAdapter(settings=settings, coordinator=coord)
        try:
            res = await runner(
                session_factory,
                run_id=claim.run_id,  # type: ignore[arg-type]
                adapter=owned_adapter,
                settings=settings,
                embedding_service=embedding_service,
                job_id=claim.job_id,
                expected_fencing_token=claim.fencing_token,
                stage_hook=stage_hook,
                **run_kwargs,
            )
            return str(res.get("terminal_status") or res.get("status") or "completed")
        finally:
            await owned_adapter.aclose()

    try:
        term_status = asyncio.run(_run_with_adapter())
    except StaleWorkerFencedError:
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            outcome="STALE_FENCED",
            detail="Job lease was superseded by another worker.",
        )
    except ResourceGoneError as exc:
        with session_factory() as db:
            job = db.get(Job, claim.job_id)
            if job is not None and job.fencing_token == claim.fencing_token:
                job.status = "cancelled"
                job.stage = "cancelled"
                job.finished_at = datetime.now(timezone.utc)
                job.lease_expires_at = None
                job.error_message = str(exc)
                db.commit()
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            outcome="CANCELLED_OR_DELETED",
            detail=str(exc),
        )
    finally:
        stop_hb.set()
        hb_thread.join(timeout=1.0)

    with session_factory() as db:
        job = db.execute(select(Job).where(Job.id == claim.job_id).with_for_update()).scalar_one_or_none()
        if job is not None and job.fencing_token == claim.fencing_token and job.lease_owner == claim.worker_id:
            job.status = term_status if term_status in ("completed", "failed", "cancelled") else "completed"
            job.stage = job.status
            job.finished_at = datetime.now(timezone.utc)
            job.lease_expires_at = None
            db.commit()

    return WorkerStepOutcome(
        processed=True,
        job_id=claim.job_id,
        outcome=term_status,
    )


def _execute_index_messages_job(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedJob,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
) -> WorkerStepOutcome:
    payload = claim.payload_json or {}
    raw_conv = payload.get("conversation_id")
    raw_mids = payload.get("message_ids") or []
    expected_gen = int(payload.get("expected_memory_generation") or 1)
    emb = embedding_service or get_embedding_service(settings)

    async def _do_index() -> None:
        with session_factory() as db:
            user = db.get(User, claim.user_id)
            conv = db.get(Conversation, uuid.UUID(str(raw_conv))) if raw_conv else None
            if (
                user is None
                or not user.is_active
                or conv is None
                or conv.user_id != user.id
                or user.memory_generation != expected_gen
            ):
                return
            for raw_id in raw_mids:
                msg = db.execute(
                    select(Message).where(Message.id == uuid.UUID(str(raw_id)), Message.user_id == user.id)
                ).scalar_one_or_none()
                if msg is not None:
                    await index_message_for_memory(
                        db,
                        user=user,
                        conversation=conv,
                        message=msg,
                        settings=settings,
                        embedding_service=emb,
                        allow_diagnostic=False,
                    )

    try:
        asyncio.run(_do_index())
        outcome = "completed"
        err = None
    except Exception as exc:
        outcome = "failed"
        err = str(exc)[:400]

    with session_factory() as db:
        job = db.execute(select(Job).where(Job.id == claim.job_id).with_for_update()).scalar_one_or_none()
        if job is not None and job.fencing_token == claim.fencing_token:
            job.status = outcome
            job.stage = outcome
            job.finished_at = datetime.now(timezone.utc)
            job.lease_expires_at = None
            if err:
                job.error_message = err
            db.commit()

    return WorkerStepOutcome(processed=True, job_id=claim.job_id, outcome=outcome, detail=err)


def _execute_experiment_step_job(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedJob,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    adapter_override: OllamaAdapter | None = None,
) -> WorkerStepOutcome:
    from app.evaluation.runner import execute_next_experiment_step

    exp_id_raw = (claim.payload_json or {}).get("experiment_id")
    if not exp_id_raw:
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            outcome="failed",
            detail="Missing experiment_id in job payload.",
        )
    exp_id = uuid.UUID(str(exp_id_raw))
    stop_hb = threading.Event()

    def _hb_loop() -> None:
        while not stop_hb.wait(settings.worker_heartbeat_interval_seconds):
            try:
                with session_factory() as hb_db:
                    row = hb_db.execute(
                        select(Job).where(Job.id == claim.job_id).with_for_update()
                    ).scalar_one_or_none()
                    if (
                        row is None
                        or row.lease_owner != claim.worker_id
                        or row.fencing_token != claim.fencing_token
                        or row.status != "running"
                    ):
                        break
                    now_ts = datetime.now(timezone.utc)
                    row.heartbeat_at = now_ts
                    row.lease_expires_at = now_ts + timedelta(seconds=settings.worker_lease_seconds)
                    hb_db.commit()
            except Exception:
                break

    hb_thread = threading.Thread(target=_hb_loop, daemon=True)
    hb_thread.start()

    async def _run_step() -> str:
        if adapter_override is not None:
            res = await execute_next_experiment_step(
                session_factory,
                experiment_id=exp_id,
                owner_user_id=claim.user_id,
                settings=settings,
                adapter=adapter_override,
                embedding_service=embedding_service,
                job_id=claim.job_id,
                expected_fencing_token=claim.fencing_token,
                worker_id=claim.worker_id,
            )
            return str(res.get("status") or "completed")

        def _engine_provider():
            with session_factory() as tmp_db:
                return tmp_db.get_bind()

        coord = PostgresInferenceCoordinator(engine_provider=_engine_provider)
        owned_adapter = OllamaAdapter(settings=settings, coordinator=coord)
        try:
            res = await execute_next_experiment_step(
                session_factory,
                experiment_id=exp_id,
                owner_user_id=claim.user_id,
                settings=settings,
                adapter=owned_adapter,
                embedding_service=embedding_service,
                job_id=claim.job_id,
                expected_fencing_token=claim.fencing_token,
                worker_id=claim.worker_id,
            )
            return str(res.get("status") or "completed")
        finally:
            await owned_adapter.aclose()

    outcome_status = "completed"
    err_detail: str | None = None
    try:
        outcome_status = asyncio.run(_run_step())
    except Exception as exc:  # noqa: BLE001
        outcome_status = "failed"
        err_detail = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        stop_hb.set()
        hb_thread.join(timeout=1.0)

    with session_factory() as db:
        job = db.execute(select(Job).where(Job.id == claim.job_id).with_for_update()).scalar_one_or_none()
        if job is not None and job.fencing_token == claim.fencing_token and job.lease_owner == claim.worker_id:
            job.status = "cancelled" if outcome_status == "cancelled" else ("failed" if outcome_status == "failed" else "completed")
            job.stage = job.status
            job.finished_at = datetime.now(timezone.utc)
            job.lease_expires_at = None
            job.error_message = err_detail
            db.commit()

    return WorkerStepOutcome(
        processed=True,
        job_id=claim.job_id,
        outcome=outcome_status,
        detail=err_detail,
    )


def execute_claimed_job(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedJob,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    adapter_override: OllamaAdapter | None = None,
    stage_hook: Callable[[str], None] | None = None,
    before_commit_hook: Callable[[], None] | None = None,
) -> WorkerStepOutcome:
    """Execute one leased worker job without holding long DB transactions during model/embedding calls."""
    if claim.job_type == "execute_experiment_step":
        return _execute_experiment_step_job(
            session_factory,
            claim=claim,
            settings=settings,
            embedding_service=embedding_service,
            adapter_override=adapter_override,
        )
    if claim.job_type in ("execute_aura_turn", "execute_baseline_turn"):
        return _execute_aura_turn_job(
            session_factory,
            claim=claim,
            settings=settings,
            embedding_service=embedding_service,
            adapter_override=adapter_override,
            stage_hook=stage_hook,
        )
    if claim.job_type == "index_messages":
        return _execute_index_messages_job(
            session_factory,
            claim=claim,
            settings=settings,
            embedding_service=embedding_service,
        )
    with session_factory() as db:
        doc = db.execute(
            select(Document).where(
                Document.id == claim.document_id,
                Document.user_id == claim.user_id,
                Document.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
        if doc is None or doc.status == "cancelled" or doc.target_version != claim.target_version:
            return WorkerStepOutcome(
                processed=True,
                job_id=claim.job_id,
                document_id=claim.document_id,
                outcome="cancelled",
            )
        storage_uri = doc.storage_uri
        mime_type = doc.mime_type
        doc_meta_existing = dict(doc.metadata_json or {})

    try:
        storage_path = resolve_owned_storage_path(settings=settings, storage_uri=storage_uri)
        if not storage_path.is_file():
            with session_factory() as db:
                res = _record_job_failure(
                    db,
                    claim=claim,
                    error_code="SOURCE_FILE_MISSING",
                    error_message="Uploaded source file is missing from server storage.",
                    settings=settings,
                    retryable=False,
                )
            return WorkerStepOutcome(
                processed=True,
                job_id=claim.job_id,
                document_id=claim.document_id,
                outcome=res,
            )
    except Exception as exc:
        with session_factory() as db:
            res = _record_job_failure(
                db,
                claim=claim,
                error_code="INVALID_STORAGE_PATH",
                error_message=str(exc),
                settings=settings,
                retryable=False,
            )
        return WorkerStepOutcome(
            processed=True, job_id=claim.job_id, document_id=claim.document_id, outcome=res
        )

    if stage_hook:
        stage_hook("extracting")

    # Stage 1: Isolated subprocess extraction
    parse_result = run_isolated_parser_subprocess(
        storage_path=storage_path,
        mime_type=mime_type,
        settings=settings,
    )
    if not parse_result.get("ok"):
        code = str(parse_result.get("error_code") or "PARSER_ERROR")
        msg = str(parse_result.get("error_message") or "Document parsing failed.")
        with session_factory() as db:
            res = _record_job_failure(
                db,
                claim=claim,
                error_code=code,
                error_message=msg,
                settings=settings,
                retryable=(code not in NON_RETRYABLE_PARSE_CODES),
            )
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            document_id=claim.document_id,
            outcome=res,
            detail=msg,
        )

    # Renew heartbeat & check fencing/cancellation before chunking
    with session_factory() as db:
        active, stop_reason = renew_job_lease_and_check_active(
            db, claim=claim, settings=settings, stage="chunking"
        )
    if not active:
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            document_id=claim.document_id,
            outcome=stop_reason or "stopped",
        )

    if stage_hook:
        stage_hook("chunking")

    # Stage 2: Token-aware chunking
    raw_units = [
        ChunkUnitInput(
            text=str(u["text"]),
            page_number=u.get("page_number"),
            printed_page_label=u.get("printed_page_label"),
            section_title=u.get("section_title"),
            line_start=u.get("line_start"),
            line_end=u.get("line_end"),
        )
        for u in parse_result.get("units", [])
    ]
    service = embedding_service or get_embedding_service(settings)
    meta = service.metadata
    policy = ChunkingPolicy.from_settings(settings)
    chunks = chunk_document_units(
        owner_scope_id=claim.document_id,
        version_tag=f"v{claim.target_version}",
        units=raw_units,
        embedding_service=service,
        policy=policy,
    )
    if not chunks:
        with session_factory() as db:
            res = _record_job_failure(
                db,
                claim=claim,
                error_code="NO_EXTRACTABLE_TEXT",
                error_message="No non-empty text chunks remained after tokenization.",
                settings=settings,
                retryable=False,
            )
        return WorkerStepOutcome(
            processed=True, job_id=claim.job_id, document_id=claim.document_id, outcome=res
        )

    with session_factory() as db:
        active, stop_reason = renew_job_lease_and_check_active(
            db, claim=claim, settings=settings, stage="embedding"
        )
    if not active:
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            document_id=claim.document_id,
            outcome=stop_reason or "stopped",
        )

    if stage_hook:
        stage_hook("embedding")

    # Stage 3: Bounded CPU batch embedding with periodic lease heartbeats
    vectors: list[list[float]] = []
    batch_size = settings.embedding_batch_size
    last_hb = time.monotonic()
    for start in range(0, len(chunks), batch_size):
        batch_texts = [c.chunk_text for c in chunks[start : start + batch_size]]
        vectors.extend(service.encode_texts_sync(batch_texts))

        if (time.monotonic() - last_hb) >= settings.worker_heartbeat_interval_seconds or (
            start + batch_size < len(chunks)
        ):
            with session_factory() as db:
                active, stop_reason = renew_job_lease_and_check_active(
                    db, claim=claim, settings=settings, stage="embedding"
                )
            last_hb = time.monotonic()
            if not active:
                return WorkerStepOutcome(
                    processed=True,
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                    outcome=stop_reason or "stopped",
                )

    if stage_hook:
        stage_hook("publishing")
    if before_commit_hook:
        before_commit_hook()

    # Stage 4: Short atomic finalization transaction with stale-worker & delete fencing
    now = datetime.now(timezone.utc)
    try:
        with session_factory() as db:
            job = db.execute(
                select(Job).where(Job.id == claim.job_id).with_for_update()
            ).scalar_one_or_none()
            if job is None:
                db.rollback()
                return WorkerStepOutcome(
                    processed=True,
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                    outcome="JOB_DELETED",
                )
            if job.status == "cancelled":
                db.rollback()
                return WorkerStepOutcome(
                    processed=True,
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                    outcome="CANCELLED_OR_DELETED",
                )
            if (
                job.lease_owner != claim.worker_id
                or job.fencing_token != claim.fencing_token
                or job.status != "running"
            ):
                db.rollback()
                return WorkerStepOutcome(
                    processed=True,
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                    outcome="STALE_FENCED",
                )

            doc = db.execute(
                select(Document)
                .where(
                    Document.id == claim.document_id,
                    Document.user_id == claim.user_id,
                    Document.deleted_at.is_(None),
                )
                .with_for_update()
            ).scalar_one_or_none()
            if doc is None or doc.status == "cancelled" or doc.target_version != claim.target_version:
                job.status = "cancelled"
                job.stage = "cancelled"
                job.finished_at = now
                job.lease_expires_at = None
                db.commit()
                return WorkerStepOutcome(
                    processed=True,
                    job_id=claim.job_id,
                    document_id=claim.document_id,
                    outcome="CANCELLED_OR_DELETED",
                )

            # Idempotent clean replacement for this version
            db.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.user_id == claim.user_id,
                    DocumentChunk.document_id == doc.id,
                    DocumentChunk.ingestion_version == claim.target_version,
                )
            )
            for ch, vec in zip(chunks, vectors, strict=True):
                db.add(
                    DocumentChunk(
                        id=ch.chunk_id,
                        user_id=claim.user_id,
                        document_id=doc.id,
                        ingestion_version=claim.target_version,
                        chunk_index=ch.chunk_index,
                        chunk_text=ch.chunk_text,
                        page_number=ch.page_number,
                        section_title=ch.section_title,
                        token_count=ch.token_count,
                        char_start=ch.char_start,
                        char_end=ch.char_end,
                        chunking_version=ch.chunking_version,
                        metadata_json=ch.metadata,
                        embedding=vec,
                        embedding_model=meta.model_name,
                        embedding_revision=meta.revision,
                    )
                )

            # Remove obsolete chunks from prior versions once new version is inserted
            db.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.user_id == claim.user_id,
                    DocumentChunk.document_id == doc.id,
                    DocumentChunk.ingestion_version != claim.target_version,
                )
            )

            has_custom_labels = any(
                u.get("printed_page_label")
                and u.get("page_number") is not None
                and str(u.get("printed_page_label")) != str(u.get("page_number"))
                for u in parse_result.get("units", [])
            )
            doc_meta_existing.update(
                {
                    "page_count": parse_result.get("page_count"),
                    "extracted_chars": parse_result.get("extracted_chars"),
                    "chunk_count": len(chunks),
                    "has_custom_page_labels": has_custom_labels,
                    "page_numbering_note": (
                        "Physical 1-based PDF page numbers are shown consistently; where printed "
                        "document labels differ, both physical page and printed label are displayed."
                    ),
                }
            )
            doc.active_version = claim.target_version
            doc.status = "ready"
            doc.error_message = None
            doc.chunking_version = policy.chunking_version
            doc.embedding_model = meta.model_name
            doc.embedding_revision = meta.revision
            doc.metadata_json = doc_meta_existing

            job.status = "completed"
            job.stage = "completed"
            job.finished_at = now
            job.lease_expires_at = None
            job.error_message = None
            db.commit()
    except Exception as exc:
        logger.exception("Finalization error for document=%s: %s", claim.document_id, exc)
        with session_factory() as db:
            res = _record_job_failure(
                db,
                claim=claim,
                error_code="FINALIZATION_FAILED",
                error_message=f"{type(exc).__name__}: {exc}",
                settings=settings,
                retryable=True,
            )
        return WorkerStepOutcome(
            processed=True,
            job_id=claim.job_id,
            document_id=claim.document_id,
            outcome=res,
            detail=str(exc),
        )

    return WorkerStepOutcome(
        processed=True,
        job_id=claim.job_id,
        document_id=claim.document_id,
        outcome="completed",
    )


def process_next_job_once(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str | None = None,
    settings: Settings,
    embedding_service: SentenceTransformerEmbeddingService | None = None,
    adapter_override: OllamaAdapter | None = None,
    stage_hook: Callable[[str], None] | None = None,
    before_commit_hook: Callable[[], None] | None = None,
) -> WorkerStepOutcome:
    """Sweep durable storage cleanups and execute at most one pending/recoverable worker job."""
    wid = worker_id or default_worker_id()
    with session_factory() as db:
        cleaned, _ = retry_pending_storage_cleanups(db, settings=settings)

    with session_factory() as db:
        claim = claim_next_job(db, worker_id=wid, settings=settings)

    if claim is None:
        return WorkerStepOutcome(processed=False, outcome="idle", cleaned_files=cleaned)

    out = execute_claimed_job(
        session_factory,
        claim=claim,
        settings=settings,
        embedding_service=embedding_service,
        adapter_override=adapter_override,
        stage_hook=stage_hook,
        before_commit_hook=before_commit_hook,
    )
    return WorkerStepOutcome(
        processed=out.processed,
        job_id=out.job_id,
        document_id=out.document_id,
        outcome=out.outcome,
        detail=out.detail,
        cleaned_files=cleaned,
    )


def upsert_worker_heartbeat(
    db: Session,
    *,
    worker_id: str,
    status: str = "idle",
    active_job_id: uuid.UUID | None = None,
) -> None:
    """Persist lightweight worker liveness heartbeat cleanly for readiness inspection."""
    from app.db.models import WorkerHeartbeat

    now = datetime.now(timezone.utc)
    row = db.get(WorkerHeartbeat, worker_id)
    if row is None:
        db.add(
            WorkerHeartbeat(
                worker_id=worker_id,
                status=status,
                active_job_id=active_job_id,
                last_seen_at=now,
                started_at=now,
            )
        )
    else:
        row.status = status
        row.active_job_id = active_job_id
        row.last_seen_at = now
    db.commit()


def mark_worker_stopped(db: Session, *, worker_id: str) -> None:
    """Mark worker heartbeat stopped on clean loop exit."""
    from app.db.models import WorkerHeartbeat

    row = db.get(WorkerHeartbeat, worker_id)
    if row is not None:
        row.status = "stopped"
        row.active_job_id = None
        row.last_seen_at = datetime.now(timezone.utc)
        db.commit()


def run_worker_loop(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    worker_id: str | None = None,
    stop_event: threading.Event | None = None,
    once: bool = False,
) -> None:
    """Warm embedding model once for the worker process and poll jobs until stopped."""
    wid = worker_id or default_worker_id()
    emb = get_embedding_service(settings)
    _ = emb.metadata  # Warm CPU SentenceTransformer once per worker process
    logger.info("Document ingestion worker %s ready (poll=%.2fs)", wid, settings.worker_poll_interval_seconds)

    try:
        while True:
            if stop_event and stop_event.is_set():
                break
            try:
                with session_factory() as db:
                    upsert_worker_heartbeat(db, worker_id=wid, status="idle", active_job_id=None)
            except Exception:
                pass
            outcome = process_next_job_once(
                session_factory,
                worker_id=wid,
                settings=settings,
                embedding_service=emb,
            )
            try:
                with session_factory() as db:
                    upsert_worker_heartbeat(db, worker_id=wid, status="idle", active_job_id=None)
            except Exception:
                pass
            if once:
                break
            if not outcome.processed:
                if stop_event:
                    stop_event.wait(settings.worker_poll_interval_seconds)
                else:
                    time.sleep(settings.worker_poll_interval_seconds)
    finally:
        try:
            with session_factory() as db:
                mark_worker_stopped(db, worker_id=wid)
        except Exception:
            pass
