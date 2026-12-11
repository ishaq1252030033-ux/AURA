"""PostgreSQL-backed bounded queue and active generation lease coordinator.

Coordinates concurrent model calls across API and future worker processes without holding
open database transactions during LLM inference.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.db.models import InferenceLease

_INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}"
_POLL_INTERVAL_SECONDS = 0.05


class InferenceCoordinatorError(ApiError):
    """Base error raised by the bounded inference coordinator."""


class InferenceQueueFullError(InferenceCoordinatorError):
    """Raised when waiting callers already saturate the configured queue capacity."""

    def __init__(self, queue_capacity: int) -> None:
        super().__init__(
            status_code=429,
            code="INFERENCE_QUEUE_FULL",
            message=f"Model inference queue is full (capacity {queue_capacity}). Try again shortly.",
            details={"queue_capacity": queue_capacity},
            headers={"Retry-After": "2"},
        )


class InferenceQueueTimeoutError(InferenceCoordinatorError):
    """Raised when a queued caller waits longer than `queue_timeout_seconds`."""

    def __init__(self, timeout_seconds: float, queue_wait_ms: int) -> None:
        super().__init__(
            status_code=504,
            code="INFERENCE_QUEUE_TIMEOUT",
            message=f"Timed out waiting in the model inference queue after {timeout_seconds:.1f}s.",
            details={
                "queue_timeout_seconds": timeout_seconds,
                "queue_wait_ms": queue_wait_ms,
            },
        )


class InferenceCancelledWhileQueuedError(Exception):
    """Raised when the caller cancels before an active inference lease is granted."""

    def __init__(self, queue_wait_ms: int) -> None:
        super().__init__("Inference request was cancelled while waiting in queue.")
        self.queue_wait_ms = queue_wait_ms


@dataclass(slots=True)
class AcquiredLease:
    """Handle representing an active `inference_leases` slot held across a model invocation."""

    lease_id: uuid.UUID
    user_id: uuid.UUID
    slot_name: str
    queue_wait_ms: int


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PostgresInferenceCoordinator:
    """Multi-process PostgreSQL lease coordinator enforcing concurrency and FIFO queue bounds."""

    def __init__(
        self,
        *,
        engine_provider: Callable[[], Engine],
        slot_name: str = "ollama_generation",
    ) -> None:
        self._engine_provider = engine_provider
        self._slot_name = slot_name

    def _expire_stale_leases(self, db: Session, *, now: datetime) -> None:
        db.execute(
            update(InferenceLease)
            .where(
                InferenceLease.slot_name == self._slot_name,
                InferenceLease.status == "running",
                InferenceLease.lease_expires_at.is_not(None),
                InferenceLease.lease_expires_at <= now,
            )
            .values(status="expired", released_at=now)
        )
        # Also expire abandoned queued rows that stopped polling (safety net > queue timeout)
        abandoned_cutoff = now - timedelta(minutes=10)
        db.execute(
            update(InferenceLease)
            .where(
                InferenceLease.slot_name == self._slot_name,
                InferenceLease.status == "queued",
                InferenceLease.queued_at <= abandoned_cutoff,
            )
            .values(status="expired", released_at=now)
        )

    def _try_enter_or_enqueue(
        self,
        *,
        user_id: uuid.UUID,
        settings: Settings,
    ) -> tuple[uuid.UUID, str]:
        now = _utc_now()
        lease_ttl = timedelta(seconds=settings.ollama_lease_ttl_seconds)
        engine = self._engine_provider()

        with Session(bind=engine, autoflush=False, expire_on_commit=False) as db:
            with db.begin():
                # Serialize slot admission briefly (<5ms) via transaction-scoped advisory lock
                db.execute(
                    select(1)
                )  # ensure connection ready
                from sqlalchemy import text

                db.execute(text("SELECT pg_advisory_xact_lock(400101, 1)"))
                self._expire_stale_leases(db, now=now)

                running_count = int(
                    db.execute(
                        select(func.count(InferenceLease.id)).where(
                            InferenceLease.slot_name == self._slot_name,
                            InferenceLease.status == "running",
                        )
                    ).scalar_one()
                )
                queued_count = int(
                    db.execute(
                        select(func.count(InferenceLease.id)).where(
                            InferenceLease.slot_name == self._slot_name,
                            InferenceLease.status == "queued",
                        )
                    ).scalar_one()
                )

                lease_id = uuid.uuid4()
                if running_count < settings.ollama_concurrency_limit and queued_count == 0:
                    lease = InferenceLease(
                        id=lease_id,
                        user_id=user_id,
                        slot_name=self._slot_name,
                        owner_instance=_INSTANCE_ID,
                        status="running",
                        queued_at=now,
                        acquired_at=now,
                        heartbeat_at=now,
                        lease_expires_at=now + lease_ttl,
                    )
                    db.add(lease)
                    return lease_id, "running"

                if queued_count >= settings.ollama_queue_capacity:
                    raise InferenceQueueFullError(settings.ollama_queue_capacity)

                lease = InferenceLease(
                    id=lease_id,
                    user_id=user_id,
                    slot_name=self._slot_name,
                    owner_instance=_INSTANCE_ID,
                    status="queued",
                    queued_at=now,
                )
                db.add(lease)
                return lease_id, "queued"

    def _try_promote_queued(
        self,
        *,
        lease_id: uuid.UUID,
        settings: Settings,
    ) -> bool:
        now = _utc_now()
        lease_ttl = timedelta(seconds=settings.ollama_lease_ttl_seconds)
        engine = self._engine_provider()

        with Session(bind=engine, autoflush=False, expire_on_commit=False) as db:
            with db.begin():
                from sqlalchemy import text

                db.execute(text("SELECT pg_advisory_xact_lock(400101, 1)"))
                self._expire_stale_leases(db, now=now)

                running_count = int(
                    db.execute(
                        select(func.count(InferenceLease.id)).where(
                            InferenceLease.slot_name == self._slot_name,
                            InferenceLease.status == "running",
                        )
                    ).scalar_one()
                )
                if running_count >= settings.ollama_concurrency_limit:
                    return False

                head_id = db.execute(
                    select(InferenceLease.id)
                    .where(
                        InferenceLease.slot_name == self._slot_name,
                        InferenceLease.status == "queued",
                    )
                    .order_by(InferenceLease.queued_at.asc(), InferenceLease.id.asc())
                    .limit(1)
                ).scalar_one_or_none()
                if head_id != lease_id:
                    return False

                db.execute(
                    update(InferenceLease)
                    .where(InferenceLease.id == lease_id, InferenceLease.status == "queued")
                    .values(
                        status="running",
                        acquired_at=now,
                        heartbeat_at=now,
                        lease_expires_at=now + lease_ttl,
                    )
                )
                return True

    def _finish_lease(self, *, lease_id: uuid.UUID, final_status: str) -> None:
        now = _utc_now()
        engine = self._engine_provider()
        with Session(bind=engine, autoflush=False, expire_on_commit=False) as db:
            with db.begin():
                db.execute(
                    update(InferenceLease)
                    .where(
                        InferenceLease.id == lease_id,
                        InferenceLease.status.in_(("queued", "running")),
                    )
                    .values(status=final_status, released_at=now)
                )

    def _heartbeat(self, *, lease_id: uuid.UUID, lease_ttl_seconds: int) -> None:
        now = _utc_now()
        next_exp = now + timedelta(seconds=lease_ttl_seconds)
        engine = self._engine_provider()
        with Session(bind=engine, autoflush=False, expire_on_commit=False) as db:
            with db.begin():
                db.execute(
                    update(InferenceLease)
                    .where(InferenceLease.id == lease_id, InferenceLease.status == "running")
                    .values(heartbeat_at=now, lease_expires_at=next_exp)
                )

    def force_release_for_test_cleanup(self, *, slot_name: str | None = None) -> None:
        """Delete lease rows for deterministic cleanup in tests."""
        target = slot_name or self._slot_name
        engine = self._engine_provider()
        with Session(bind=engine, autoflush=False, expire_on_commit=False) as db:
            with db.begin():
                db.execute(delete(InferenceLease).where(InferenceLease.slot_name == target))

    async def acquire(
        self,
        *,
        user_id: uuid.UUID,
        settings: Settings,
        cancel_event: asyncio.Event | None = None,
    ) -> AcquiredLease:
        """Acquire an active inference slot respecting concurrency and bounded FIFO queue."""
        wait_start = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            raise InferenceCancelledWhileQueuedError(queue_wait_ms=0)

        lease_id, initial_status = await asyncio.to_thread(
            self._try_enter_or_enqueue, user_id=user_id, settings=settings
        )
        if initial_status == "running":
            queue_wait_ms = max(0, int((time.monotonic() - wait_start) * 1000))
            return AcquiredLease(
                lease_id=lease_id,
                user_id=user_id,
                slot_name=self._slot_name,
                queue_wait_ms=queue_wait_ms,
            )

        deadline = wait_start + settings.ollama_queue_timeout_seconds
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    elapsed_ms = max(0, int((time.monotonic() - wait_start) * 1000))
                    await asyncio.to_thread(
                        self._finish_lease, lease_id=lease_id, final_status="cancelled"
                    )
                    raise InferenceCancelledWhileQueuedError(queue_wait_ms=elapsed_ms)

                if time.monotonic() >= deadline:
                    elapsed_ms = max(0, int((time.monotonic() - wait_start) * 1000))
                    await asyncio.to_thread(
                        self._finish_lease, lease_id=lease_id, final_status="timed_out"
                    )
                    raise InferenceQueueTimeoutError(
                        timeout_seconds=settings.ollama_queue_timeout_seconds,
                        queue_wait_ms=elapsed_ms,
                    )

                promoted = await asyncio.to_thread(
                    self._try_promote_queued, lease_id=lease_id, settings=settings
                )
                if promoted:
                    queue_wait_ms = max(0, int((time.monotonic() - wait_start) * 1000))
                    return AcquiredLease(
                        lease_id=lease_id,
                        user_id=user_id,
                        slot_name=self._slot_name,
                        queue_wait_ms=queue_wait_ms,
                    )

                await asyncio.sleep(_POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            await asyncio.to_thread(
                self._finish_lease, lease_id=lease_id, final_status="cancelled"
            )
            raise

    @contextlib.asynccontextmanager
    async def slot(
        self,
        *,
        user_id: uuid.UUID,
        settings: Settings,
        cancel_event: asyncio.Event | None = None,
    ):
        """Acquire a generation lease, renew heartbeats in background, and release in finally."""
        lease = await self.acquire(user_id=user_id, settings=settings, cancel_event=cancel_event)
        stop_heartbeat = asyncio.Event()
        heartbeat_interval = max(2.0, settings.ollama_lease_ttl_seconds / 3.0)

        async def _heartbeat_loop() -> None:
            while not stop_heartbeat.is_set():
                try:
                    await asyncio.wait_for(stop_heartbeat.wait(), timeout=heartbeat_interval)
                except asyncio.TimeoutError:
                    await asyncio.to_thread(
                        self._heartbeat,
                        lease_id=lease.lease_id,
                        lease_ttl_seconds=settings.ollama_lease_ttl_seconds,
                    )

        hb_task = asyncio.create_task(_heartbeat_loop())
        final_status = "released"
        try:
            yield lease
        except asyncio.CancelledError:
            final_status = "cancelled"
            raise
        except Exception:
            final_status = "released"
            raise
        finally:
            stop_heartbeat.set()
            hb_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hb_task
            await asyncio.to_thread(
                self._finish_lease, lease_id=lease.lease_id, final_status=final_status
            )
