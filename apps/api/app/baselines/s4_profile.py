"""Frozen S4 user profile normalization, canonical hashing, and formatting."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.db.models import User


class S4ProfileSnapshot(BaseModel):
    """Canonical frozen initial profile structure captured when creating an S4 conversation."""

    model_config = ConfigDict(extra="forbid")

    answer_length: str = "balanced"
    knowledge_level: str = "intermediate"
    language: str = "en"
    example_style: str = "code_first"
    notes: str = Field(default="", max_length=1000)
    schema_version: str = "s4-profile-v1.0.0"


def normalize_s4_profile(
    raw: dict[str, Any] | None,
    *,
    schema_version: str = "s4-profile-v1.0.0",
) -> dict[str, Any]:
    """Normalize arbitrary account `s4_profile_json` into the canonical frozen S4 snapshot."""
    src = raw if isinstance(raw, dict) else {}
    answer_length = str(src.get("answer_length") or "balanced").strip().lower()
    knowledge_level = str(src.get("knowledge_level") or "intermediate").strip().lower()
    language = str(src.get("language") or "en").strip().lower()
    example_style = str(src.get("example_style") or "code_first").strip().lower()
    notes = str(src.get("notes") or "").strip()[:1000]
    snap = S4ProfileSnapshot(
        answer_length=answer_length or "balanced",
        knowledge_level=knowledge_level or "intermediate",
        language=language or "en",
        example_style=example_style or "code_first",
        notes=notes,
        schema_version=schema_version,
    )
    return snap.model_dump()


def compute_s4_profile_hash(snapshot: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest identifying a frozen S4 profile snapshot."""
    normalized = normalize_s4_profile(
        snapshot,
        schema_version=str(snapshot.get("schema_version") or "s4-profile-v1.0.0"),
    )
    canonical = json.dumps(normalized, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def snapshot_s4_profile_for_user(
    user: User,
    *,
    settings: Settings,
) -> tuple[dict[str, Any], str]:
    """Capture an immutable S4 profile snapshot + version hash from `user.s4_profile_json`."""
    snapshot = normalize_s4_profile(
        user.s4_profile_json if isinstance(user.s4_profile_json, dict) else {},
        schema_version=settings.s4_profile_schema_version,
    )
    version_hash = compute_s4_profile_hash(snapshot)
    return snapshot, version_hash


def format_s4_profile_block(snapshot: dict[str, Any], version_hash: str) -> str:
    """Render an explicit [FIXED_USER_PROFILE] context segment without hidden instructions."""
    lines = [
        f"profile_version_hash: {version_hash}",
        f"answer_length: {snapshot.get('answer_length', 'balanced')}",
        f"knowledge_level: {snapshot.get('knowledge_level', 'intermediate')}",
        f"language: {snapshot.get('language', 'en')}",
        f"example_style: {snapshot.get('example_style', 'code_first')}",
    ]
    notes = str(snapshot.get("notes") or "").strip()
    if notes:
        lines.append(f"notes: {notes}")
    return "\n".join(lines)
