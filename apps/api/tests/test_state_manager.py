"""Real PostgreSQL tests for Module 5 deterministic state management, barriers, and API routes."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.core.security import hash_password
from app.db.models import (
    Conversation,
    Message,
    Run,
    StateEvent,
    StateItem,
    StateKeyBarrier,
    Task,
    User,
)
from app.db.session import get_db
from app.main import create_app
from app.schemas.state import derive_server_priority, normalize_and_validate_state_value
from app.services.state_manager import (
    StateUpdateCandidate,
    apply_state_update_batch,
    capture_effective_state_snapshot,
    end_task,
    expire_scoped_items,
    expire_turn_scoped_items_for_turn,
    extract_state_value,
    forget_preference,
    resolve_effective_state,
    start_task,
)


def _make_test_app(db_session_factory: sessionmaker[Session]):
    settings = Settings(_env_file=None)
    application = create_app()

    def override_get_db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    return application


def _register_and_get_headers(
    client: TestClient, username: str, password: str = "Sup3rSecurePass123!"
) -> tuple[dict[str, str], dict]:
    csrf_resp = client.get("/api/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]
    reg_resp = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
        headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": csrf_token},
    )
    assert reg_resp.status_code == 201, reg_resp.text
    body = reg_resp.json()
    return {
        "Origin": "http://127.0.0.1:5173",
        "X-CSRF-Token": body["csrf_token"],
    }, body


def _seed_user_conv_msg(
    db: Session,
    *,
    username: str = "alice",
    s4_profile: dict | None = None,
    state_capture_enabled: bool = True,
    memory_retention_enabled: bool = True,
) -> tuple[User, Conversation, Message]:
    user = User(
        username=username,
        password_hash=hash_password("ValidPassw0rd123!", Settings(_env_file=None)),
        is_active=True,
        s4_profile_json=s4_profile,
        state_capture_enabled=state_capture_enabled,
        memory_retention_enabled=memory_retention_enabled,
    )
    db.add(user)
    db.flush()
    conv = Conversation(user_id=user.id, system_type="aura", title="Test Chat")
    db.add(conv)
    db.flush()
    msg = Message(
        user_id=user.id,
        conversation_id=conv.id,
        role="user",
        content="Prefer concise code examples.",
        sequence_num=1,
        status="completed",
        state_extraction_eligible=True,
    )
    db.add(msg)
    db.commit()
    db.refresh(user)
    db.refresh(conv)
    db.refresh(msg)
    return user, conv, msg


def test_schema_validation_and_server_only_priority_derivation() -> None:
    assert normalize_and_validate_state_value("answer_length", "Step-By-Step") == "step_by_step"
    assert normalize_and_validate_state_value("language", "English") == "en"
    assert normalize_and_validate_state_value("example_style", "real world") == "real_world"
    assert normalize_and_validate_state_value("knowledge_level", "EXPERT") == "expert"
    assert normalize_and_validate_state_value("urgency", "Immediate") == "immediate"
    normalized_goal = normalize_and_validate_state_value(
        "current_goal", "  Debug   FastAPI migrations  "
    )
    assert normalized_goal == "Debug FastAPI migrations"

    with pytest.raises(ApiError) as bad_key:
        normalize_and_validate_state_value("favorite_color", "blue")
    assert bad_key.value.code == "INVALID_STATE_FIELD"

    with pytest.raises(ApiError) as bad_val:
        normalize_and_validate_state_value("answer_length", "novel_length")
    assert bad_val.value.code == "INVALID_STATE_VALUE"

    # Server derives priority strictly above inferred tiers regardless of confidence
    assert derive_server_priority(scope="turn", origin="explicit") == 100
    assert derive_server_priority(scope="task", origin="manual") == 80
    assert derive_server_priority(scope="persistent", origin="explicit") == 60
    assert derive_server_priority(scope="turn", origin="inferred") == 35
    assert derive_server_priority(scope="task", origin="inferred") == 32
    assert derive_server_priority(scope="persistent", origin="inferred") == 30


def test_tier_precedence_and_persistent_edit_during_active_task(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_conv_msg(db, username="precedence_u")
        msg2 = Message(
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="Turn message",
            sequence_num=2,
            status="completed",
        )
        db.add(msg2)
        db.commit()
        db.refresh(msg2)

        task = start_task(db, user_id=user.id, conversation_id=conv.id, goal="Write SQL migration")

        # 1. Persistent explicit + Inferred high confidence elsewhere
        res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="User asked for concise answers.",
                ),
                StateUpdateCandidate(
                    field_key="language",
                    value="en",
                    scope="persistent",
                    origin="inferred",
                    confidence=0.99,
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="Inferred English.",
                ),
            ],
        )
        assert res.applied_count == 2

        # 2. Task override shadows persistent answer_length; Turn override beats Task
        apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="detailed",
                    scope="task",
                    task_id=task.id,
                    conversation_id=conv.id,
                    origin="explicit",
                    reason="Task needs detailed walkthrough.",
                ),
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="step_by_step",
                    scope="turn",
                    turn_id=msg2.id,
                    conversation_id=conv.id,
                    origin="explicit",
                    reason="Turn requested step-by-step.",
                ),
            ],
        )

        at_turn = resolve_effective_state(
            db, user_id=user.id, conversation_id=conv.id, turn_id=msg2.id
        )
        assert at_turn.resolved["answer_length"].value == "step_by_step"
        assert at_turn.resolved["answer_length"].scope == "turn"
        assert at_turn.resolved["answer_length"].overridden_persistent is not None
        assert at_turn.resolved["answer_length"].overridden_persistent.value == "concise"

        # 3. Expire turn override -> falls back to task override
        expired_turns = expire_turn_scoped_items_for_turn(db, user_id=user.id, turn_id=msg2.id)
        assert expired_turns == 1

        at_task = resolve_effective_state(db, user_id=user.id, conversation_id=conv.id)
        assert at_task.resolved["answer_length"].value == "detailed"
        assert at_task.resolved["answer_length"].scope == "task"

        # 4. Edit persistent preference WHILE task override is active
        apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="balanced",
                    scope="persistent",
                    origin="manual",
                    reason="User updated persistent default while task active.",
                )
            ],
        )
        still_task = resolve_effective_state(db, user_id=user.id, conversation_id=conv.id)
        assert still_task.resolved["answer_length"].value == "detailed"
        assert still_task.resolved["answer_length"].overridden_persistent is not None
        assert still_task.resolved["answer_length"].overridden_persistent.value == "balanced"

        # 5. End task -> falls back to UPDATED persistent value ('balanced'), not old ('concise')
        completed_task, expired_task_items = end_task(db, user_id=user.id, task_id=task.id)
        assert completed_task.status == "completed"
        assert expired_task_items == 1

        after_task = resolve_effective_state(db, user_id=user.id, conversation_id=conv.id)
        assert after_task.resolved["answer_length"].value == "balanced"
        assert after_task.resolved["answer_length"].scope == "persistent"
        assert after_task.resolved["answer_length"].overridden_persistent is None


def test_inferred_never_overwrites_explicit_regardless_of_confidence(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_conv_msg(db, username="explicit_wins")
        apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="example_style",
                    value="code_first",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="User explicitly requested code first.",
                )
            ],
        )

        # Inferred 0.99 confidence arrives later on sequence 2
        res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="example_style",
                    value="minimal",
                    scope="persistent",
                    origin="inferred",
                    confidence=0.99,
                    conversation_id=conv.id,
                    source_sequence_num=2,
                    reason="Inferred minimal examples.",
                )
            ],
        )
        assert res.ignored_count == 1
        assert res.outcomes[0].reason_code == "IGNORED_LOWER_PRECEDENCE_THAN_EXPLICIT"

        effective = resolve_effective_state(db, user_id=user.id)
        assert effective.resolved["example_style"].value == "code_first"
        assert effective.resolved["example_style"].origin == "explicit"


def test_atomic_batch_rollback_on_partial_invalid_candidate(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        user_a, conv_a, _ = _seed_user_conv_msg(db, username="batch_a")
        user_b, conv_b, _ = _seed_user_conv_msg(db, username="batch_b")

        # Valid candidate followed by cross-owner reference => ENTIRE batch rolls back
        with pytest.raises(ApiError) as exc:
            apply_state_update_batch(
                db,
                user_id=user_a.id,
                candidates=[
                    StateUpdateCandidate(
                        field_key="language",
                        value="ur",
                        scope="persistent",
                        origin="explicit",
                        conversation_id=conv_a.id,
                        reason="Valid candidate in same batch.",
                    ),
                    StateUpdateCandidate(
                        field_key="urgency",
                        value="high",
                        scope="persistent",
                        origin="explicit",
                        conversation_id=conv_b.id,
                        reason="Cross-owner conversation ref!",
                    ),
                ],
            )
        assert exc.value.status_code == 404

        items = db.execute(select(StateItem).where(StateItem.user_id == user_a.id)).scalars().all()
        events = db.execute(select(StateEvent).where(StateEvent.user_id == user_a.id)).scalars().all()
        assert len(items) == 0
        assert len(events) == 0


def test_read_time_ttl_expiry_and_delayed_out_of_order_rejection(
    db_session_factory: sessionmaker[Session],
) -> None:
    t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    t_future = t0 + timedelta(minutes=10)

    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_conv_msg(db, username="ttl_order")
        apply_state_update_batch(
            db,
            user_id=user.id,
            now=t0,
            candidates=[
                StateUpdateCandidate(
                    field_key="urgency",
                    value="immediate",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=5,
                    expiry=t0 + timedelta(minutes=5),
                    reason="Urgent for 5 minutes.",
                )
            ],
        )

        # Older delayed sequence arrives for same conversation => IGNORED
        old_res = apply_state_update_batch(
            db,
            user_id=user.id,
            now=t0 + timedelta(seconds=30),
            candidates=[
                StateUpdateCandidate(
                    field_key="urgency",
                    value="low",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_sequence_num=2,
                    reason="Late message seq 2.",
                )
            ],
        )
        assert old_res.ignored_count == 1
        assert old_res.outcomes[0].reason_code == "IGNORED_OLDER_SOURCE_ORDER"

        # Before expiry: visible
        before = resolve_effective_state(db, user_id=user.id, now=t0 + timedelta(minutes=1), commit_expiry=False)
        assert before.resolved["urgency"].value == "immediate"

        # Read-time expiry WITHOUT running cleanup worker: filtered immediately at t_future
        after_read_only = resolve_effective_state(
            db, user_id=user.id, now=t_future, commit_expiry=False
        )
        assert "urgency" not in after_read_only.resolved
        db.rollback()

        # Cleanup pass transitions row to 'expired' & logs event
        expired_count = expire_scoped_items(db, user_id=user.id, now=t_future)
        assert expired_count == 1
        row = db.execute(select(StateItem).where(StateItem.user_id == user.id)).scalar_one()
        assert row.active_status == "expired"


def test_barriers_forgetting_scrub_run_snapshot_and_preserve_s4_and_transcripts(
    db_session_factory: sessionmaker[Session],
) -> None:
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    s4_data = {"answer_length": "detailed", "language": "es"}

    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_conv_msg(db, username="forget_u", s4_profile=s4_data)

        # Create 2 keys and capture immutable Run snapshot
        apply_state_update_batch(
            db,
            user_id=user.id,
            now=t0,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="Set concise.",
                ),
                StateUpdateCandidate(
                    field_key="language",
                    value="ur",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="Set Urdu.",
                ),
            ],
        )

        run = Run(
            user_id=user.id,
            system_type="aura",
            conversation_id=conv.id,
            status="completed",
            model_name="qwen2.5:1.5b",
            generation_config={"temperature": 0.2},
            prompt_bundle_version="v0.5",
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        snap = capture_effective_state_snapshot(
            db, user_id=user.id, run_id=run.id, conversation_id=conv.id, now=t0
        )
        assert snap["fields"]["answer_length"]["value"] == "concise"
        assert snap["fields"]["language"]["value"] == "ur"

        # Editing answer_length AFTER snapshot does NOT change historical run snapshot
        apply_state_update_batch(
            db,
            user_id=user.id,
            now=t0 + timedelta(seconds=5),
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="detailed",
                    scope="persistent",
                    origin="manual",
                    reason="Edited after snapshot.",
                )
            ],
        )
        db.refresh(run)
        assert run.effective_state_snapshot["fields"]["answer_length"]["value"] == "concise"

        # Supersession link was recorded between old and new items
        items_all = db.execute(
            select(StateItem).where(
                StateItem.user_id == user.id, StateItem.field_key == "answer_length"
            )
        ).scalars().all()
        assert len(items_all) == 2
        superseded_row = next(i for i in items_all if i.active_status == "superseded")
        active_row = next(i for i in items_all if i.active_status == "active")
        assert superseded_row.superseded_by_id == active_row.id

        # Forget ONLY 'answer_length'
        forget_res = forget_preference(
            db, user_id=user.id, field_key="answer_length", now=t0 + timedelta(seconds=10)
        )
        assert forget_res["deleted_items_count"] == 2
        assert forget_res["key_generation"] == 2
        assert forget_res["runs_scrubbed_count"] == 1

        # 'language' state item, conversation transcript, and S4 profile remain completely intact
        db.refresh(run)
        db.refresh(user)
        assert "answer_length" not in run.effective_state_snapshot["fields"]
        assert run.effective_state_snapshot["fields"]["language"]["value"] == "ur"
        assert user.s4_profile_json == s4_data
        msg_exists = db.get(Message, msg1.id)
        assert msg_exists is not None

        # Delayed extraction carrying pre-forget key_generation=1 OR pre-forget timestamp is REJECTED
        delayed = apply_state_update_batch(
            db,
            user_id=user.id,
            now=t0 + timedelta(seconds=20),
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    expected_key_generation=1,
                    source_created_at=t0,
                    reason="Delayed pre-forget write.",
                )
            ],
        )
        assert delayed.rejected_count == 1
        assert delayed.outcomes[0].reason_code == "REJECTED_KEY_FORGOTTEN_BARRIER"

        # Stale memory_generation is also rejected
        user.memory_generation = 3
        db.commit()
        stale_mem = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="language",
                    value="fr",
                    scope="persistent",
                    origin="explicit",
                    expected_memory_generation=2,
                    reason="Stale memory generation.",
                )
            ],
        )
        assert stale_mem.rejected_count == 1
        assert stale_mem.outcomes[0].reason_code == "REJECTED_STALE_MEMORY_GENERATION"


def test_capture_disabled_and_ineligible_message_guards(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_conv_msg(
            db, username="capture_off", state_capture_enabled=False
        )
        # Automatic extraction rejected when state_capture_enabled is False
        auto_res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="knowledge_level",
                    value="beginner",
                    scope="persistent",
                    origin="inferred",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    reason="Auto extraction.",
                )
            ],
        )
        assert auto_res.rejected_count == 1
        assert auto_res.outcomes[0].reason_code == "REJECTED_STATE_CAPTURE_DISABLED"

        # Manual preference STILL allowed while capture is paused
        manual_res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="knowledge_level",
                    value="expert",
                    scope="persistent",
                    origin="manual",
                    reason="Manual Inspector override while capture paused.",
                )
            ],
        )
        assert manual_res.applied_count == 1

        # Re-enable capture, mark msg1 ineligible -> rejected
        user.state_capture_enabled = True
        msg1.state_extraction_eligible = False
        db.commit()
        inelig_res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="urgency",
                    value="high",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    reason="From cleared/ineligible message.",
                )
            ],
        )
        assert inelig_res.rejected_count == 1
        assert inelig_res.outcomes[0].reason_code == "REJECTED_INELIGIBLE_SOURCE"


def test_api_state_and_task_lifecycle_isolation_conflicts_and_idempotency(
    db_session_factory: sessionmaker[Session],
) -> None:
    app = _make_test_app(db_session_factory)
    client_a = TestClient(app)
    client_b = TestClient(app)

    # Unauthenticated check
    assert client_a.get("/api/state").status_code == 401

    headers_a, _ = _register_and_get_headers(client_a, "api_state_a")
    headers_b, _ = _register_and_get_headers(client_b, "api_state_b")

    # Missing CSRF rejected
    assert (
        client_a.post(
            "/api/state",
            json={"field_key": "answer_length", "value": "concise", "scope": "persistent"},
        ).status_code
        == 403
    )

    # Create conversation + active task + prevent second concurrent task
    conv_resp = client_a.post(
        "/api/conversations",
        json={"system_type": "aura", "title": "Research Task"},
        headers=headers_a,
    )
    assert conv_resp.status_code == 201
    conv_id = conv_resp.json()["id"]

    task_resp = client_a.post(
        f"/api/conversations/{conv_id}/tasks",
        json={"goal": "Implement PostgreSQL RLS"},
        headers={**headers_a, "Idempotency-Key": "task-start-1"},
    )
    assert task_resp.status_code == 201
    task_id = task_resp.json()["id"]

    # Replay same idempotency key returns identical task without 409 ACTIVE_TASK_EXISTS
    replay_task = client_a.post(
        f"/api/conversations/{conv_id}/tasks",
        json={"goal": "Implement PostgreSQL RLS"},
        headers={**headers_a, "Idempotency-Key": "task-start-1"},
    )
    assert replay_task.status_code == 201
    assert replay_task.json()["id"] == task_id

    # Second different active task in same conversation => 409 ACTIVE_TASK_EXISTS
    conflict_task = client_a.post(
        f"/api/conversations/{conv_id}/tasks",
        json={"goal": "Another task"},
        headers=headers_a,
    )
    assert conflict_task.status_code == 409
    assert conflict_task.json()["error"]["code"] == "ACTIVE_TASK_EXISTS"

    # Idempotent manual create + different payload conflict check
    pref_resp = client_a.post(
        "/api/state",
        json={"field_key": "answer_length", "value": "concise", "scope": "persistent"},
        headers={**headers_a, "Idempotency-Key": "pref-create-1"},
    )
    assert pref_resp.status_code == 201
    item_id = pref_resp.json()["id"]
    assert pref_resp.json()["revision"] == 1

    bad_idem = client_a.post(
        "/api/state",
        json={"field_key": "answer_length", "value": "detailed", "scope": "persistent"},
        headers={**headers_a, "Idempotency-Key": "pref-create-1"},
    )
    assert bad_idem.status_code == 409
    assert bad_idem.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Cross-user access returns 404
    assert client_b.get(f"/api/state?conversation_id={conv_id}").status_code == 404
    assert (
        client_b.patch(
            f"/api/state/{item_id}",
            json={"expected_revision": 1, "value": "detailed"},
            headers=headers_b,
        ).status_code
        == 404
    )
    assert client_b.delete(f"/api/state/{item_id}", headers=headers_b).status_code == 404
    assert client_b.post(f"/api/tasks/{task_id}/end", headers=headers_b).status_code == 404
    assert client_b.get("/api/state").json()["items"] == []

    # Concurrent PATCH at revision 1: exactly one succeeds (rev=2), one fails 409 REVISION_CONFLICT
    def _patch_race(val: str) -> int:
        c = TestClient(app)
        c.cookies.update(client_a.cookies)
        r = c.patch(
            f"/api/state/{item_id}",
            json={"expected_revision": 1, "value": val, "change_reason": f"Race edit {val}"},
            headers=headers_a,
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(_patch_race, ["detailed", "step_by_step"]))
    assert sorted(statuses) == [200, 409]

    # Check state overview & events pagination
    overview = client_a.get(f"/api/state?conversation_id={conv_id}")
    assert overview.status_code == 200
    assert overview.json()["items"][0]["revision"] == 2

    events_p1 = client_a.get("/api/state/events?limit=2&offset=0")
    assert events_p1.status_code == 200
    assert events_p1.json()["total"] >= 3
    assert len(events_p1.json()["items"]) == 2

    # End task cleanly and forget key
    end_resp = client_a.post(f"/api/tasks/{task_id}/end", headers=headers_a)
    assert end_resp.status_code == 200
    assert end_resp.json()["task"]["status"] == "completed"

    forget_resp = client_a.delete(f"/api/state/{item_id}", headers=headers_a)
    assert forget_resp.status_code == 200
    assert forget_resp.json()["forgotten"] is True
    assert client_a.get("/api/state").json()["resolved"] == {}
