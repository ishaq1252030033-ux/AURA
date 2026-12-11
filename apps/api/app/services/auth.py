"""Authentication, server-side session management, and FastAPI auth/CSRF dependencies."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.core.security import (
    create_csrf_token,
    equalize_login_timing,
    extract_client_ip,
    generate_session_token,
    hash_password,
    hash_session_token,
    normalize_username,
    validate_password_policy,
    validate_trusted_origin,
    verify_csrf_token,
    verify_password,
)
from app.db.models import Session as AuthSession
from app.db.models import User
from app.db.session import get_db
from app.services.rate_limit import (
    assert_rate_limit_not_blocked,
    check_and_increment_rate_limit,
    reset_rate_limit,
)


@dataclass(slots=True)
class AuthContext:
    """Resolved authenticated principal and server-side session record."""

    user: User
    session: AuthSession


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def _build_session_record(
    *,
    user: User,
    user_agent: str | None,
    settings: Settings,
    now: datetime,
) -> tuple[AuthSession, str]:
    raw_token = generate_session_token()
    expires_at = now + timedelta(hours=settings.auth_session_absolute_hours)
    idle_expires_at = min(
        expires_at,
        now + timedelta(minutes=settings.auth_session_idle_minutes),
    )
    record = AuthSession(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        expires_at=expires_at,
        idle_expires_at=idle_expires_at,
        last_seen_at=now,
        user_agent=user_agent[:512] if user_agent else None,
    )
    return record, raw_token


def set_csrf_cookie(response: Response, *, csrf_token: str, settings: Settings) -> None:
    """Set the readable CSRF cookie scoped to the app so X-CSRF-Token can mirror it."""
    response.set_cookie(
        key=settings.auth_csrf_cookie_name,
        value=csrf_token,
        httponly=False,
        secure=settings.effective_cookie_secure,
        samesite=settings.auth_cookie_samesite,
        path="/",
        max_age=settings.auth_session_absolute_hours * 3600,
    )


def set_auth_cookies(
    response: Response,
    *,
    raw_session_token: str,
    csrf_token: str,
    settings: Settings,
) -> None:
    """Set HttpOnly opaque session cookie and matching session-bound CSRF cookie."""
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=raw_session_token,
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.auth_cookie_samesite,
        path=settings.auth_cookie_path,
        max_age=settings.auth_session_absolute_hours * 3600,
    )
    set_csrf_cookie(response, csrf_token=csrf_token, settings=settings)


def clear_auth_cookies(response: Response, *, settings: Settings) -> str:
    """Clear session cookie and rotate CSRF cookie to a fresh anonymous token."""
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path=settings.auth_cookie_path,
        secure=settings.effective_cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )
    anon_csrf = create_csrf_token("anon", settings)
    set_csrf_cookie(response, csrf_token=anon_csrf, settings=settings)
    return anon_csrf


def resolve_session_from_token(
    db: Session,
    *,
    raw_token: str | None,
    settings: Settings,
    now: datetime | None = None,
    refresh_idle: bool = True,
) -> AuthContext | None:
    """Resolve an active, unrevoked, non-expired session and user from a raw cookie token."""
    if not raw_token:
        return None

    current = _utc_now(now)
    token_digest = hash_session_token(raw_token)
    row = db.execute(
        select(AuthSession, User)
        .join(User, User.id == AuthSession.user_id)
        .where(AuthSession.token_hash == token_digest)
    ).first()
    if row is None:
        return None

    auth_session, user = row
    if not user.is_active or user.is_evaluation_principal or auth_session.revoked_at is not None:
        return None
    if auth_session.expires_at <= current or auth_session.idle_expires_at <= current:
        return None

    if refresh_idle and (current - auth_session.last_seen_at) >= timedelta(seconds=30):
        next_idle = min(
            auth_session.expires_at,
            current + timedelta(minutes=settings.auth_session_idle_minutes),
        )
        with Session(bind=db.get_bind(), autoflush=False, expire_on_commit=False) as touch_db:
            with touch_db.begin():
                touch_db.execute(
                    update(AuthSession)
                    .where(AuthSession.id == auth_session.id, AuthSession.revoked_at.is_(None))
                    .values(last_seen_at=current, idle_expires_at=next_idle)
                )
        auth_session.last_seen_at = current
        auth_session.idle_expires_at = next_idle

    return AuthContext(user=user, session=auth_session)


def register_user(
    db: Session,
    *,
    raw_username: str,
    password: str,
    client_ip: str,
    user_agent: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[User, AuthSession, str]:
    """Create a local username/password account and initial server-side session."""
    if not settings.auth_registration_enabled:
        raise ApiError(
            status_code=403,
            code="REGISTRATION_DISABLED",
            message="New account registration is currently disabled.",
        )

    current = _utc_now(now)
    check_and_increment_rate_limit(
        db,
        bucket_key=f"reg:ip:{client_ip}",
        max_attempts=settings.auth_rate_limit_register_max_attempts,
        window_seconds=settings.auth_rate_limit_register_window_seconds,
        now=current,
    )

    username = normalize_username(raw_username)
    validate_password_policy(password, settings)
    password_hash = hash_password(password, settings)

    user = User(
        username=username,
        email=None,
        password_hash=password_hash,
        is_active=True,
        last_login_at=current,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(
            status_code=409,
            code="USERNAME_TAKEN",
            message="That username is already registered.",
        ) from exc

    auth_session, raw_token = _build_session_record(
        user=user,
        user_agent=user_agent,
        settings=settings,
        now=current,
    )
    db.add(auth_session)
    db.commit()
    db.refresh(user)
    db.refresh(auth_session)
    return user, auth_session, raw_token


def authenticate_user(
    db: Session,
    *,
    raw_username: str,
    password: str,
    client_ip: str,
    user_agent: str | None,
    existing_session_token: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[User, AuthSession, str]:
    """Authenticate credentials, rotate session, update last_login_at, and enforce rate limits."""
    current = _utc_now(now)
    username_norm = raw_username.strip().lower()
    ip_bucket = f"login:ip:{client_ip}"
    acct_bucket = f"login:acct:{username_norm or '__empty__'}"

    assert_rate_limit_not_blocked(db, bucket_key=ip_bucket, now=current)
    assert_rate_limit_not_blocked(db, bucket_key=acct_bucket, now=current)

    user = db.execute(
        select(User).where(func.lower(User.username) == username_norm)
    ).scalar_one_or_none()

    if user is None:
        equalize_login_timing(password, settings)
        check_and_increment_rate_limit(
            db,
            bucket_key=ip_bucket,
            max_attempts=settings.auth_rate_limit_login_max_attempts,
            window_seconds=settings.auth_rate_limit_login_window_seconds,
            now=current,
        )
        check_and_increment_rate_limit(
            db,
            bucket_key=acct_bucket,
            max_attempts=settings.auth_rate_limit_login_max_attempts,
            window_seconds=settings.auth_rate_limit_login_window_seconds,
            now=current,
        )
        raise ApiError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid username or password.",
        )

    is_valid, needs_rehash = verify_password(password, user.password_hash, settings)
    if not is_valid or not user.is_active or user.is_evaluation_principal:
        check_and_increment_rate_limit(
            db,
            bucket_key=ip_bucket,
            max_attempts=settings.auth_rate_limit_login_max_attempts,
            window_seconds=settings.auth_rate_limit_login_window_seconds,
            now=current,
        )
        check_and_increment_rate_limit(
            db,
            bucket_key=acct_bucket,
            max_attempts=settings.auth_rate_limit_login_max_attempts,
            window_seconds=settings.auth_rate_limit_login_window_seconds,
            now=current,
        )
        raise ApiError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid username or password.",
        )

    # Rotate any existing session token presented on login to prevent session fixation.
    if existing_session_token:
        existing_hash = hash_session_token(existing_session_token)
        db.execute(
            update(AuthSession)
            .where(AuthSession.token_hash == existing_hash, AuthSession.revoked_at.is_(None))
            .values(revoked_at=current)
        )

    if needs_rehash:
        user.password_hash = hash_password(password, settings)

    user.last_login_at = current
    auth_session, raw_token = _build_session_record(
        user=user,
        user_agent=user_agent,
        settings=settings,
        now=current,
    )
    db.add(auth_session)
    db.commit()
    db.refresh(user)
    db.refresh(auth_session)

    reset_rate_limit(db, bucket_key=acct_bucket)
    return user, auth_session, raw_token


def revoke_session_by_token(
    db: Session,
    *,
    raw_token: str | None,
    now: datetime | None = None,
) -> None:
    """Revoke a presented session token if it exists and is not already revoked."""
    if not raw_token:
        return
    current = _utc_now(now)
    token_digest = hash_session_token(raw_token)
    db.execute(
        update(AuthSession)
        .where(AuthSession.token_hash == token_digest, AuthSession.revoked_at.is_(None))
        .values(revoked_at=current)
    )
    db.commit()


def get_optional_auth_context(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthContext | None:
    """FastAPI dependency returning active AuthContext or None for public routes."""
    raw_token = request.cookies.get(settings.auth_cookie_name)
    return resolve_session_from_token(db, raw_token=raw_token, settings=settings)


def get_current_auth_context(
    auth: AuthContext | None = Depends(get_optional_auth_context),
) -> AuthContext:
    """FastAPI dependency enforcing an active, non-expired, unrevoked session."""
    if auth is None:
        raise ApiError(
            status_code=401,
            code="AUTHENTICATION_REQUIRED",
            message="Authentication is required to access this resource.",
            headers={"WWW-Authenticate": "Cookie"},
        )
    return auth


def get_current_user(auth: AuthContext = Depends(get_current_auth_context)) -> User:
    """FastAPI dependency returning the authenticated User row."""
    return auth.user


def _verify_csrf_pair(
    request: Request,
    *,
    expected_subjects: tuple[str, ...],
    settings: Settings,
) -> None:
    validate_trusted_origin(request, settings)
    cookie_token = request.cookies.get(settings.auth_csrf_cookie_name)
    header_token = request.headers.get("x-csrf-token")
    if not cookie_token or not header_token:
        raise ApiError(
            status_code=403,
            code="CSRF_TOKEN_MISSING",
            message="Missing CSRF protection cookie or X-CSRF-Token header.",
        )
    if not hmac.compare_digest(cookie_token, header_token):
        raise ApiError(
            status_code=403,
            code="CSRF_TOKEN_MISMATCH",
            message="CSRF token header does not match CSRF cookie.",
        )
    if not verify_csrf_token(cookie_token, expected_subjects=expected_subjects, settings=settings):
        raise ApiError(
            status_code=403,
            code="CSRF_TOKEN_INVALID",
            message="Invalid or expired CSRF token binding.",
        )


def require_preauth_csrf(
    request: Request,
    auth: AuthContext | None = Depends(get_optional_auth_context),
    settings: Settings = Depends(get_settings),
) -> None:
    """Require origin + CSRF token bound to `'anon'` or active session before login/register/logout."""
    subjects: tuple[str, ...] = (str(auth.session.id), "anon") if auth is not None else ("anon",)
    _verify_csrf_pair(request, expected_subjects=subjects, settings=settings)


def require_authenticated_csrf(
    request: Request,
    auth: AuthContext = Depends(get_current_auth_context),
    settings: Settings = Depends(get_settings),
) -> AuthContext:
    """Require valid session, trusted origin, and session-bound CSRF token for mutations."""
    _verify_csrf_pair(request, expected_subjects=(str(auth.session.id),), settings=settings)
    return auth


def get_client_ip_dep(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> str:
    """FastAPI dependency returning the trusted client IP for rate limiting."""
    return extract_client_ip(request, settings)
