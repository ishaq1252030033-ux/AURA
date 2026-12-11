"""Monotonic per-run durable `run_events` persistence helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Run, RunEvent


def append_run_event(
    db: Session,
    *,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    attempt_number: int,
    event_type: str,
    stage: str | None = None,
    payload: dict[str, Any] | None = None,
    commit: bool = True,
) -> RunEvent | None:
    """Append a monotonic `RunEvent` under a `Run` row lock without colliding on `seq`."""
    run_exists = db.execute(
        select(Run.id)
        .where(Run.id == run_id, Run.user_id == user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if run_exists is None:
        return None

    max_seq = db.execute(
        select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run_id)
    ).scalar_one()
    next_seq = int(max_seq) + 1

    ev = RunEvent(
        user_id=user_id,
        run_id=run_id,
        seq=next_seq,
        attempt_number=attempt_number,
        event_type=event_type,
        stage=stage,
        payload_json=dict(payload or {}),
        created_at=datetime.now(timezone.utc),
    )
    db.add(ev)
    if commit:
        db.commit()
    else:
        db.flush()
    return ev
