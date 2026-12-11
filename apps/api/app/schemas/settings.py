"""Typed Pydantic request/response contracts for user settings, export, and erasure."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SettingsControlsResponse(BaseModel):
    """Authenticated user's active capture/retention controls and S4 baseline profile."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    user_id: uuid.UUID = Field(..., validation_alias="id")
    username: str
    state_capture_enabled: bool
    memory_retention_enabled: bool
    memory_generation: int
    preferences_cleared_at: datetime | None
    s4_profile_json: dict[str, Any] | None


class SettingsControlsUpdateRequest(BaseModel):
    """Partial update payload for user privacy controls and S4 fixed baseline profile."""

    state_capture_enabled: bool | None = None
    memory_retention_enabled: bool | None = None
    s4_profile_json: dict[str, Any] | None = None


class ClearPreferencesResponse(BaseModel):
    """Summary of erased preference artifacts after Clear Saved Preferences."""

    state_items_deleted: int
    state_events_deleted: int
    memory_embeddings_deleted: int
    messages_marked_ineligible: int
    run_snapshots_cleared: int
    memory_generation: int
    preferences_cleared_at: datetime


class DeleteAccountRequest(BaseModel):
    """Password confirmation required for irreversible account deletion."""

    password: str = Field(..., min_length=1, max_length=1024)


class DeleteAccountResponse(BaseModel):
    """Confirmation payload after permanent account deletion."""

    deleted: bool = True
    deleted_user_id: uuid.UUID
    deleted_username: str
    csrf_token: str
