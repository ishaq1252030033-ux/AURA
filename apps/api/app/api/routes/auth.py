"""Authentication and CSRF bootstrap API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import create_csrf_token, verify_csrf_token
from app.db.session import get_db
from app.schemas.auth import (
    AuthSessionResponse,
    CsrfBootstrapResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    UserResponse,
)
from app.services.auth import (
    AuthContext,
    authenticate_user,
    clear_auth_cookies,
    get_client_ip_dep,
    get_current_auth_context,
    get_optional_auth_context,
    register_user,
    require_preauth_csrf,
    revoke_session_by_token,
    set_auth_cookies,
    set_csrf_cookie,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _resolve_or_mint_csrf(
    request: Request,
    *,
    subject: str,
    settings: Settings,
) -> tuple[str, bool]:
    existing = request.cookies.get(settings.auth_csrf_cookie_name)
    if existing and verify_csrf_token(existing, expected_subjects=(subject,), settings=settings):
        return existing, False
    return create_csrf_token(subject, settings), True


@router.get(
    "/csrf",
    response_model=CsrfBootstrapResponse,
    summary="Issue or validate a CSRF cookie token",
)
def get_csrf_token(
    request: Request,
    response: Response,
    auth: AuthContext | None = Depends(get_optional_auth_context),
    settings: Settings = Depends(get_settings),
) -> CsrfBootstrapResponse:
    """Provide a session-bound CSRF token when authenticated or an `'anon'` token beforehand."""
    response.headers["Cache-Control"] = "no-store"
    subject = str(auth.session.id) if auth is not None else "anon"
    token, minted = _resolve_or_mint_csrf(request, subject=subject, settings=settings)
    if minted:
        set_csrf_cookie(response, csrf_token=token, settings=settings)
    return CsrfBootstrapResponse(csrf_token=token)


@router.post(
    "/register",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new local username/password account",
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    _: None = Depends(require_preauth_csrf),
    client_ip: str = Depends(get_client_ip_dep),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    """Create a user account, start a server-side session, and bind session + CSRF cookies."""
    response.headers["Cache-Control"] = "no-store"
    user, auth_session, raw_token = register_user(
        db,
        raw_username=payload.username,
        password=payload.password,
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent"),
        settings=settings,
    )
    csrf_token = create_csrf_token(str(auth_session.id), settings)
    set_auth_cookies(
        response,
        raw_session_token=raw_token,
        csrf_token=csrf_token,
        settings=settings,
    )
    return AuthSessionResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        session_expires_at=auth_session.expires_at,
        session_idle_expires_at=auth_session.idle_expires_at,
    )


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    summary="Sign in with username and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _: None = Depends(require_preauth_csrf),
    client_ip: str = Depends(get_client_ip_dep),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    """Authenticate local credentials, rotate session cookies, and return the active user."""
    response.headers["Cache-Control"] = "no-store"
    existing_token = request.cookies.get(settings.auth_cookie_name)
    user, auth_session, raw_token = authenticate_user(
        db,
        raw_username=payload.username,
        password=payload.password,
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent"),
        existing_session_token=existing_token,
        settings=settings,
    )
    csrf_token = create_csrf_token(str(auth_session.id), settings)
    set_auth_cookies(
        response,
        raw_session_token=raw_token,
        csrf_token=csrf_token,
        settings=settings,
    )
    return AuthSessionResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        session_expires_at=auth_session.expires_at,
        session_idle_expires_at=auth_session.idle_expires_at,
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="Sign out and revoke current server-side session",
)
def logout(
    request: Request,
    response: Response,
    _: None = Depends(require_preauth_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LogoutResponse:
    """Revoke the active PostgreSQL session row and clear auth cookies."""
    response.headers["Cache-Control"] = "no-store"
    raw_token = request.cookies.get(settings.auth_cookie_name)
    revoke_session_by_token(db, raw_token=raw_token)
    anon_csrf = clear_auth_cookies(response, settings=settings)
    return LogoutResponse(ok=True, csrf_token=anon_csrf)


@router.get(
    "/me",
    response_model=AuthSessionResponse,
    summary="Return the currently authenticated user and session status",
)
def get_me(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_current_auth_context),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    """Verify active cookie session and return authenticated user details + bound CSRF token."""
    response.headers["Cache-Control"] = "no-store"
    csrf_token, minted = _resolve_or_mint_csrf(
        request,
        subject=str(auth.session.id),
        settings=settings,
    )
    if minted:
        set_csrf_cookie(response, csrf_token=csrf_token, settings=settings)
    return AuthSessionResponse(
        user=UserResponse.model_validate(auth.user),
        csrf_token=csrf_token,
        session_expires_at=auth.session.expires_at,
        session_idle_expires_at=auth.session.idle_expires_at,
    )
