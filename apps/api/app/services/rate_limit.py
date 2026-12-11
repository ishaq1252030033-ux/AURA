"""PostgreSQL-backed sliding/fixed window rate limiting for auth endpoints."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.models import AuthRateLimit


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def check_and_increment_rate_limit(
    db: Session,
    *,
    bucket_key: str,
    max_attempts: int,
    window_seconds: int,
    now: datetime | None = None,
) -> None:
    """Persistently record a rate-limited attempt in a dedicated transaction and raise HTTP 429 on overflow."""
    current = _utc_now(now)
    window_delta = timedelta(seconds=window_seconds)

    # Use a dedicated transaction on the bound engine so failed login/register attempts persist
    # even when the outer endpoint rolls back or raises an HTTP error.
    rate_limit_error: ApiError | None = None
    with Session(bind=db.get_bind(), autoflush=False, expire_on_commit=False) as rate_db:
        with rate_db.begin():
            insert_stmt = (
                pg_insert(AuthRateLimit)
                .values(
                    bucket_key=bucket_key,
                    attempt_count=0,
                    window_started_at=current,
                    blocked_until=None,
                    updated_at=current,
                )
                .on_conflict_do_nothing(index_elements=["bucket_key"])
            )
            rate_db.execute(insert_stmt)

            record = rate_db.execute(
                select(AuthRateLimit)
                .where(AuthRateLimit.bucket_key == bucket_key)
                .with_for_update()
            ).scalar_one()

            if record.blocked_until is not None and record.blocked_until > current:
                retry_after = max(1, math.ceil((record.blocked_until - current).total_seconds()))
                rate_limit_error = ApiError(
                    status_code=429,
                    code="RATE_LIMITED",
                    message="Too many authentication attempts. Please try again later.",
                    details={"retry_after_seconds": retry_after},
                    headers={"Retry-After": str(retry_after)},
                )
            else:
                window_end = record.window_started_at + window_delta
                if current >= window_end:
                    record.attempt_count = 1
                    record.window_started_at = current
                    record.blocked_until = None
                    record.updated_at = current
                elif record.attempt_count + 1 > max_attempts:
                    record.attempt_count += 1
                    record.blocked_until = window_end
                    record.updated_at = current
                    retry_after = max(1, math.ceil((window_end - current).total_seconds()))
                    rate_limit_error = ApiError(
                        status_code=429,
                        code="RATE_LIMITED",
                        message="Too many authentication attempts. Please try again later.",
                        details={"retry_after_seconds": retry_after},
                        headers={"Retry-After": str(retry_after)},
                    )
                else:
                    record.attempt_count += 1
                    record.updated_at = current

    if rate_limit_error is not None:
        raise rate_limit_error


def assert_rate_limit_not_blocked(
    db: Session,
    *,
    bucket_key: str,
    now: datetime | None = None,
) -> None:
    """Check whether a bucket is currently blocked without incrementing attempt_count."""
    current = _utc_now(now)
    record = db.execute(
        select(AuthRateLimit).where(AuthRateLimit.bucket_key == bucket_key)
    ).scalar_one_or_none()
    if record is not None and record.blocked_until is not None and record.blocked_until > current:
        retry_after = max(1, math.ceil((record.blocked_until - current).total_seconds()))
        raise ApiError(
            status_code=429,
            code="RATE_LIMITED",
            message="Too many authentication attempts. Please try again later.",
            details={"retry_after_seconds": retry_after},
            headers={"Retry-After": str(retry_after)},
        )


def reset_rate_limit(db: Session, *, bucket_key: str) -> None:
    """Clear a persisted rate-limit bucket (e.g., on successful login or account deletion)."""
    with Session(bind=db.get_bind(), autoflush=False, expire_on_commit=False) as rate_db:
        with rate_db.begin():
            rate_db.execute(delete(AuthRateLimit).where(AuthRateLimit.bucket_key == bucket_key))
