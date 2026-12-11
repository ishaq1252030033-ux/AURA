"""Authenticated user settings, data export, preference erasure, and account deletion routes."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.schemas.settings import (
    ClearPreferencesResponse,
    DeleteAccountRequest,
    DeleteAccountResponse,
    SettingsControlsResponse,
    SettingsControlsUpdateRequest,
)
from app.services.account_controls import (
    clear_saved_preferences,
    delete_account_permanently,
    export_user_information,
    update_user_controls,
)
from app.services.auth import (
    AuthContext,
    clear_auth_cookies,
    get_current_user,
    require_authenticated_csrf,
)

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get(
    "/controls",
    response_model=SettingsControlsResponse,
    summary="Read authenticated user's privacy controls and S4 baseline profile",
)
def read_controls(
    response: Response,
    current_user: User = Depends(get_current_user),
) -> SettingsControlsResponse:
    """Return active capture/retention toggles and S4 profile for the signed-in account."""
    response.headers["Cache-Control"] = "no-store"
    return SettingsControlsResponse.model_validate(current_user)


@router.patch(
    "/controls",
    response_model=SettingsControlsResponse,
    summary="Update privacy controls and/or S4 baseline profile",
)
def patch_controls(
    payload: SettingsControlsUpdateRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> SettingsControlsResponse:
    """Update `state_capture_enabled`, `memory_retention_enabled`, or `s4_profile_json`."""
    response.headers["Cache-Control"] = "no-store"
    updated = update_user_controls(
        db,
        user=auth.user,
        state_capture_enabled=payload.state_capture_enabled,
        memory_retention_enabled=payload.memory_retention_enabled,
        s4_profile_json=payload.s4_profile_json,
        update_s4_profile="s4_profile_json" in payload.model_fields_set,
    )
    return SettingsControlsResponse.model_validate(updated)


@router.get(
    "/export",
    summary="Export all data owned by the authenticated account as downloadable JSON",
)
def export_account_data(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Serialize all user-owned AURA records cleanly without secrets or cross-owner rows."""
    export_payload = export_user_information(db, user=current_user)
    safe_username = "".join(ch for ch in current_user.username if ch.isalnum() or ch in "._-") or "account"
    content = json.dumps(export_payload, indent=2, ensure_ascii=False)
    return Response(
        content=content,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="aura-export-{safe_username}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.delete(
    "/state",
    response_model=ClearPreferencesResponse,
    summary="Clear learned preferences, audit trail, and memory embeddings",
)
def clear_preferences(
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
) -> ClearPreferencesResponse:
    """Erase saved AURA preferences and bump `memory_generation` while keeping transcripts."""
    response.headers["Cache-Control"] = "no-store"
    summary = clear_saved_preferences(db, user_id=auth.user.id)
    return ClearPreferencesResponse(
        state_items_deleted=summary.state_items_deleted,
        state_events_deleted=summary.state_events_deleted,
        memory_embeddings_deleted=summary.memory_embeddings_deleted,
        messages_marked_ineligible=summary.messages_marked_ineligible,
        run_snapshots_cleared=summary.run_snapshots_cleared,
        memory_generation=summary.memory_generation,
        preferences_cleared_at=summary.preferences_cleared_at,
    )


@router.delete(
    "/account",
    response_model=DeleteAccountResponse,
    summary="Permanently delete the authenticated user account and all owned data",
)
def delete_account(
    payload: DeleteAccountRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeleteAccountResponse:
    """Verify current password and atomically remove the account and every child record."""
    response.headers["Cache-Control"] = "no-store"
    summary = delete_account_permanently(
        db,
        user_id=auth.user.id,
        password=payload.password,
        settings=settings,
    )
    anon_csrf = clear_auth_cookies(response, settings=settings)
    return DeleteAccountResponse(
        deleted=True,
        deleted_user_id=summary.deleted_user_id,
        deleted_username=summary.deleted_username,
        csrf_token=anon_csrf,
    )
