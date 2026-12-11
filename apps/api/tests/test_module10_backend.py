"""Module 10 backend tests: worker heartbeat readiness and bounded conversation pagination."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.coordination import append_conversation_message
from app.db.models import Conversation, Job, Run, User, WorkerHeartbeat
from app.db.session import get_db
from app.main import create_app
from app.services.readiness import check_worker_readiness
from app.worker.document_worker import mark_worker_stopped, upsert_worker_heartbeat


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("aura_csrf", "")
    return {"X-CSRF-Token": token} if token else {}


def _build_test_client(db_session_factory: sessionmaker[Session], test_db_url: str) -> TestClient:
    app = create_app()
    test_settings = Settings(_env_file=None, database_url=test_db_url, aura_test_database_url=test_db_url)

    def _override_db():
        with db_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    return TestClient(app)


def test_worker_readiness_and_stale_queue(
    db_session_factory: sessionmaker[Session],
    test_db_url: str,
) -> None:
    """Readiness reports active worker vs idle/degraded vs stalled queue accurately."""
    test_settings = Settings(_env_file=None, database_url=test_db_url, aura_test_database_url=test_db_url)

    # No workers, no jobs -> degraded (worker optional until work stalls)
    empty_check = check_worker_readiness(test_settings, db_ready=True)
    assert empty_check.status == "degraded"
    assert empty_check.active_workers == 0
    assert empty_check.queued_jobs == 0
    assert empty_check.stale_queued_jobs == 0

    with db_session_factory() as db:
        upsert_worker_heartbeat(db, worker_id="worker-m10-a", status="idle")
        user = User(
            email=f"w_{uuid.uuid4().hex[:8]}@aura.test",
            username=f"w_{uuid.uuid4().hex[:8]}",
            password_hash="argon2id$placeholder",
        )
        db.add(user)
        db.flush()

        stale_job = Job(
            user_id=user.id,
            job_type="chat_turn",
            status="pending",
            payload_json={},
            run_after=datetime.now(timezone.utc) - timedelta(seconds=30),
        )
        db.add(stale_job)
        db.commit()

    # Live worker present -> ok even with pending job
    live_check = check_worker_readiness(test_settings, db_ready=True)
    assert live_check.status == "ok"
    assert live_check.active_workers == 1
    assert live_check.queued_jobs == 1

    # Stop heartbeat -> worker absent while stale job waits -> unavailable
    with db_session_factory() as db:
        mark_worker_stopped(db, worker_id="worker-m10-a")

    stalled_check = check_worker_readiness(test_settings, db_ready=True)
    assert stalled_check.status == "unavailable"
    assert stalled_check.active_workers == 0
    assert stalled_check.stale_queued_jobs == 1
    assert stalled_check.oldest_queued_seconds is not None

    # Old non-stopped expired heartbeat (crashed process) also treated as absent
    with db_session_factory() as db:
        row = db.get(WorkerHeartbeat, "worker-m10-a")
        assert row is not None
        row.status = "busy"
        row.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=600)
        db.commit()

    crashed_check = check_worker_readiness(test_settings, db_ready=True)
    assert crashed_check.status == "unavailable"
    assert crashed_check.active_workers == 0


def test_conversation_message_pagination_and_ownership(
    db_session_factory: sessionmaker[Session],
    test_db_url: str,
) -> None:
    """GET /api/conversations/{id} supports backward seq pagination and strict owner isolation."""
    with _build_test_client(db_session_factory, test_db_url) as owner_client, _build_test_client(
        db_session_factory, test_db_url
    ) as other_client:
        owner_client.get("/api/auth/csrf")
        reg_a = owner_client.post(
            "/api/auth/register",
            headers=_csrf_headers(owner_client),
            json={
                "email": f"pg_a_{uuid.uuid4().hex[:8]}@aura.test",
                "username": f"pg_a_{uuid.uuid4().hex[:8]}",
                "password": "TestPassword123!",
            },
        )
        assert reg_a.status_code == 201, reg_a.text
        user_a_id = uuid.UUID(reg_a.json()["user"]["id"])

        other_client.get("/api/auth/csrf")
        reg_b = other_client.post(
            "/api/auth/register",
            headers=_csrf_headers(other_client),
            json={
                "email": f"pg_b_{uuid.uuid4().hex[:8]}@aura.test",
                "username": f"pg_b_{uuid.uuid4().hex[:8]}",
                "password": "TestPassword123!",
            },
        )
        assert reg_b.status_code == 201, reg_b.text

        create_conv_1 = owner_client.post(
            "/api/conversations",
            headers=_csrf_headers(owner_client),
            json={"system_type": "aura", "title": "Older Thread"},
        )
        assert create_conv_1.status_code == 201
        create_conv_2 = owner_client.post(
            "/api/conversations",
            headers=_csrf_headers(owner_client),
            json={"system_type": "aura", "title": "Paginated Thread"},
        )
        assert create_conv_2.status_code == 201
        conv_id = uuid.UUID(create_conv_2.json()["id"])

        with db_session_factory() as db:
            for turn in range(1, 7):
                run = Run(
                    user_id=user_a_id,
                    conversation_id=conv_id,
                    system_type="aura",
                    status="completed",
                    model_name="qwen2.5:1.5b",
                    generation_config={},
                    prompt_bundle_version="aura-m10-test",
                )
                db.add(run)
                db.flush()
                u_msg = append_conversation_message(
                    db,
                    conversation_id=conv_id,
                    user_id=user_a_id,
                    role="user",
                    content=f"User prompt #{turn}",
                    run_id=run.id,
                )
                a_msg = append_conversation_message(
                    db,
                    conversation_id=conv_id,
                    user_id=user_a_id,
                    role="assistant",
                    content=f"Assistant answer #{turn}",
                    run_id=run.id,
                )
                run.user_message_id = u_msg.id
                run.assistant_message_id = a_msg.id
            db.commit()

        # Page 1: latest 5 messages (seq 8..12)
        p1 = owner_client.get(f"/api/conversations/{conv_id}?limit=5")
        assert p1.status_code == 200, p1.text
        d1 = p1.json()
        assert d1["total_messages"] == 12
        assert d1["has_older_messages"] is True
        assert d1["oldest_loaded_seq"] == 8
        assert d1["newest_loaded_seq"] == 12
        assert [m["sequence_num"] for m in d1["messages"]] == [8, 9, 10, 11, 12]
        loaded_run_ids = {m["run_id"] for m in d1["messages"] if m["run_id"]}
        assert {r["run_id"] for r in d1["runs"]} == loaded_run_ids

        # Page 2: older before_seq=8 -> seq 3..7
        p2 = owner_client.get(f"/api/conversations/{conv_id}?limit=5&before_seq=8")
        assert p2.status_code == 200, p2.text
        d2 = p2.json()
        assert d2["total_messages"] == 12
        assert d2["has_older_messages"] is True
        assert d2["oldest_loaded_seq"] == 3
        assert d2["newest_loaded_seq"] == 7
        assert [m["sequence_num"] for m in d2["messages"]] == [3, 4, 5, 6, 7]

        # Page 3: older before_seq=3 -> seq 1..2
        p3 = owner_client.get(f"/api/conversations/{conv_id}?limit=5&before_seq=3")
        assert p3.status_code == 200, p3.text
        d3 = p3.json()
        assert d3["has_older_messages"] is False
        assert [m["sequence_num"] for m in d3["messages"]] == [1, 2]

        # Bounded conversation list pagination
        conv_list_res = owner_client.get("/api/conversations?system_type=aura&limit=1&offset=0")
        assert conv_list_res.status_code == 200
        assert len(conv_list_res.json()) == 1

        # Cross-owner access strictly returns 404
        cross_res = other_client.get(f"/api/conversations/{conv_id}?limit=5")
        assert cross_res.status_code == 404
        assert cross_res.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        assert cross_res.json()["error"]["request_id"]
