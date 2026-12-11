"""Typed Pydantic request/response contracts for authentication endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    """Account registration payload."""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=1024)


class LoginRequest(BaseModel):
    """Local username/password login payload."""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=1024)


class UserResponse(BaseModel):
    """Safe authenticated user representation (never includes password hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    state_capture_enabled: bool
    memory_retention_enabled: bool
    memory_generation: int
    preferences_cleared_at: datetime | None
    s4_profile_json: dict[str, Any] | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AuthSessionResponse(BaseModel):
    """Current authenticated user, active session metadata, and bound CSRF token."""

    user: UserResponse
    csrf_token: str
    session_expires_at: datetime
    session_idle_expires_at: datetime


class CsrfBootstrapResponse(BaseModel):
    """CSRF token payload returned before/during authenticated sessions."""

    csrf_token: str


class LogoutResponse(BaseModel):
    """Logout acknowledgement with rotated anonymous CSRF token."""

    ok: bool = True
    csrf_token: str
