"""End-to-end PostgreSQL integration tests for Module 3 authentication, security, and controls."""

from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.security import create_csrf_token, hash_password, hash_session_token
from app.db.models import (
    AuthRateLimit,
    CaseRun,
    Conversation,
    Document,
    DocumentChunk,
    EvaluationLabel,
    Experiment,
    IdempotencyRecord,
    Job,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    Session as AuthSession,
    StateEvent,
    StateItem,
    Task,
    User,
)
from app.db.session import get_db
from app.main import create_app


def _make_test_app(
    db_session_factory: sessionmaker[Session],
    **setting_overrides,
):
    settings = Settings(_env_file=None, **setting_overrides)
    application = create_app()

    def override_get_db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    return application, settings


def _csrf_headers(client: TestClient, *, origin: str = "http://127.0.0.1:5173") -> dict[str, str]:
    resp = client.get("/api/auth/csrf")
    assert resp.status_code == 200
    token = resp.json()["csrf_token"]
    return {
        "Origin": origin,
        "X-CSRF-Token": token,
    }


def _register_and_get_headers(
    client: TestClient, username: str, password: str
) -> tuple[dict[str, str], dict]:
    headers = _csrf_headers(client)
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return {
        "Origin": "http://127.0.0.1:5173",
        "X-CSRF-Token": body["csrf_token"],
    }, body


def test_registration_normalization_long_passwords_and_cookie_flags(
    db_session_factory: sessionmaker[Session],
) -> None:
    app, settings = _make_test_app(db_session_factory)
    # 180-char passphrase with leading and trailing spaces preserved (no silent truncation)
    long_passphrase = "  " + ("AURA-Research-Passphrase-" * 7) + "end!  "
    assert len(long_passphrase) > 128

    with TestClient(app) as client:
        headers = _csrf_headers(client)
        res = client.post(
            "/api/auth/register",
            json={"username": "  Alice_Researcher.01 ", "password": long_passphrase},
            headers=headers,
        )
        assert res.status_code == 201
        payload = res.json()
        assert payload["user"]["username"] == "alice_researcher.01"
        assert "password_hash" not in payload["user"]

        set_cookies = res.headers.get_list("set-cookie")
        session_cookie_hdr = next(c for c in set_cookies if c.startswith("aura_session="))
        csrf_cookie_hdr = next(c for c in set_cookies if c.startswith("aura_csrf="))
        assert "HttpOnly" in session_cookie_hdr
        assert "SameSite=lax" in session_cookie_hdr
        assert "Path=/api" in session_cookie_hdr
        assert "Secure" not in session_cookie_hdr  # Local HTTP dev configuration
        assert "Path=/" in csrf_cookie_hdr

        # Duplicate registration (case/whitespace variant) returns 409
        dup = client.post(
            "/api/auth/register",
            json={"username": "ALICE_researcher.01", "password": "AnotherLongPassword!123"},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": payload["csrf_token"]},
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "USERNAME_TAKEN"

        # Verify DB stores SHA-256 hash, never raw session token
        raw_session_cookie = client.cookies.get("aura_session")
        assert raw_session_cookie is not None
        with db_session_factory() as db:
            sess = db.execute(select(AuthSession)).scalar_one()
            assert sess.token_hash != raw_session_cookie
            assert sess.token_hash == hash_session_token(raw_session_cookie)

        # Logout, then verify exact long passphrase (including trailing spaces) works & wrong tail fails
        logout_res = client.post(
            "/api/auth/logout",
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": payload["csrf_token"]},
        )
        assert logout_res.status_code == 200
        new_csrf = logout_res.json()["csrf_token"]

        bad_tail = client.post(
            "/api/auth/login",
            json={"username": "alice_researcher.01", "password": long_passphrase[:-1]},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": new_csrf},
        )
        assert bad_tail.status_code == 401

        good_login = client.post(
            "/api/auth/login",
            json={"username": "Alice_Researcher.01", "password": long_passphrase},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": new_csrf},
        )
        assert good_login.status_code == 200
        assert good_login.json()["user"]["username"] == "alice_researcher.01"


def test_production_cookie_secure_and_secret_validation(
    db_session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(ValueError, match="AUTH_SECRET_KEY"):
        Settings(_env_file=None, aura_env="production")

    prod_app, _ = _make_test_app(
        db_session_factory,
        aura_env="production",
        auth_secret_key="prod-strong-random-hmac-key-at-least-48-chars-long!",
    )
    with TestClient(prod_app, base_url="https://aura.example") as client:
        resp = client.get("/api/auth/csrf")
        csrf_token = resp.json()["csrf_token"]
        reg = client.post(
            "/api/auth/register",
            json={"username": "prod_user_01", "password": "ProductionStrongPassword!1"},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": csrf_token},
        )
        assert reg.status_code == 201
        session_cookie_hdr = next(
            c for c in reg.headers.get_list("set-cookie") if c.startswith("aura_session=")
        )
        assert "Secure" in session_cookie_hdr


def test_registration_disabled_and_concurrent_duplicate_registration(
    db_session_factory: sessionmaker[Session],
) -> None:
    disabled_app, _ = _make_test_app(db_session_factory, auth_registration_enabled=False)
    with TestClient(disabled_app) as client:
        hdrs = _csrf_headers(client)
        res = client.post(
            "/api/auth/register",
            json={"username": "blocked_signup", "password": "ValidPassword123!"},
            headers=hdrs,
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "REGISTRATION_DISABLED"

    race_app, _ = _make_test_app(db_session_factory)

    def attempt_signup(_idx: int) -> int:
        with TestClient(race_app) as c:
            h = _csrf_headers(c)
            r = c.post(
                "/api/auth/register",
                json={"username": "race_user_01", "password": "ValidPassword123!"},
                headers=h,
            )
            return r.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(list(pool.map(attempt_signup, [1, 2])))
    assert statuses == [201, 409]


def test_session_expiry_rotation_revocation_and_generic_failures(
    db_session_factory: sessionmaker[Session],
) -> None:
    app, settings = _make_test_app(db_session_factory)
    with TestClient(app) as client:
        unauth = client.get("/api/auth/me")
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Cookie"

        hdrs, reg_body = _register_and_get_headers(client, "bob_session", "BobSecurePass!123")
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        old_token = client.cookies.get("aura_session")
        assert old_token is not None

        # Re-login rotates session & revokes old token
        login_res = client.post(
            "/api/auth/login",
            json={"username": "bob_session", "password": "BobSecurePass!123"},
            headers=hdrs,
        )
        assert login_res.status_code == 200
        new_token = client.cookies.get("aura_session")
        assert new_token is not None and new_token != old_token

        with db_session_factory() as db:
            old_row = db.execute(
                select(AuthSession).where(AuthSession.token_hash == hash_session_token(old_token))
            ).scalar_one()
            assert old_row.revoked_at is not None

            # Simulate sliding idle refresh (>30s since last_seen_at)
            new_row = db.execute(
                select(AuthSession).where(AuthSession.token_hash == hash_session_token(new_token))
            ).scalar_one()
            initial_idle = new_row.idle_expires_at
            new_row.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=2)
            db.commit()

        assert client.get("/api/auth/me").status_code == 200
        with db_session_factory() as db:
            refreshed = db.execute(
                select(AuthSession).where(AuthSession.token_hash == hash_session_token(new_token))
            ).scalar_one()
            assert refreshed.idle_expires_at > initial_idle

            # Idle expiry invalidates session
            refreshed.idle_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        assert client.get("/api/auth/me").status_code == 401

        # Fresh login then absolute expiry check
        hdrs2 = _csrf_headers(client)
        login2 = client.post(
            "/api/auth/login",
            json={"username": "bob_session", "password": "BobSecurePass!123"},
            headers=hdrs2,
        )
        assert login2.status_code == 200
        tok2 = client.cookies.get("aura_session")
        assert tok2 is not None
        with db_session_factory() as db:
            s2 = db.execute(
                select(AuthSession).where(AuthSession.token_hash == hash_session_token(tok2))
            ).scalar_one()
            s2.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        assert client.get("/api/auth/me").status_code == 401

        # Generic failures across missing user, wrong password, inactive account
        hdrs3 = _csrf_headers(client)
        missing_res = client.post(
            "/api/auth/login",
            json={"username": "no_such_user", "password": "BobSecurePass!123"},
            headers=hdrs3,
        )
        wrong_pw_res = client.post(
            "/api/auth/login",
            json={"username": "bob_session", "password": "WrongPassword!999"},
            headers=hdrs3,
        )
        with db_session_factory() as db:
            bob = db.execute(select(User).where(User.username == "bob_session")).scalar_one()
            bob.is_active = False
            db.commit()
        inactive_res = client.post(
            "/api/auth/login",
            json={"username": "bob_session", "password": "BobSecurePass!123"},
            headers=hdrs3,
        )
        for res in (missing_res, wrong_pw_res, inactive_res):
            assert res.status_code == 401
            assert res.json()["error"]["code"] == "INVALID_CREDENTIALS"
            assert res.json()["error"]["message"] == "Invalid username or password."


def test_rate_limiting_persists_and_ignores_untrusted_forwarded_for(
    db_session_factory: sessionmaker[Session],
) -> None:
    app, _ = _make_test_app(
        db_session_factory,
        auth_rate_limit_login_max_attempts=3,
        auth_rate_limit_login_window_seconds=300,
        trusted_proxy_cidrs="",
    )
    with TestClient(app) as client:
        _register_and_get_headers(client, "rate_target", "ValidPass!12345")
        hdrs = _csrf_headers(client)

        for attempt in range(3):
            res = client.post(
                "/api/auth/login",
                json={"username": "rate_target", "password": "WrongPassword!1"},
                headers={**hdrs, "X-Forwarded-For": f"203.0.113.{attempt + 10}"},
            )
            assert res.status_code == 401

        # 4th attempt is blocked even when attacker spoofs another X-Forwarded-For
        blocked = client.post(
            "/api/auth/login",
            json={"username": "rate_target", "password": "WrongPassword!1"},
            headers={**hdrs, "X-Forwarded-For": "198.51.100.77"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "RATE_LIMITED"
        assert int(blocked.headers["Retry-After"]) >= 1

        with db_session_factory() as db:
            buckets = list(db.execute(select(AuthRateLimit)).scalars())
            assert any(b.blocked_until is not None for b in buckets)


def test_csrf_and_origin_protection(db_session_factory: sessionmaker[Session]) -> None:
    app, settings = _make_test_app(db_session_factory)
    with TestClient(app) as client:
        hdrs, body = _register_and_get_headers(client, "csrf_user_a", "CsrfPass!12345")

        # Missing header
        r1 = client.patch(
            "/api/settings/controls",
            json={"state_capture_enabled": False},
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert r1.status_code == 403
        assert r1.json()["error"]["code"] == "CSRF_TOKEN_MISSING"

        # Mismatched header vs cookie
        r2 = client.patch(
            "/api/settings/controls",
            json={"state_capture_enabled": False},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": "wrong.token.sig"},
        )
        assert r2.status_code == 403
        assert r2.json()["error"]["code"] == "CSRF_TOKEN_MISMATCH"

        # Untrusted Origin
        r3 = client.patch(
            "/api/settings/controls",
            json={"state_capture_enabled": False},
            headers={"Origin": "https://evil.example", "X-CSRF-Token": body["csrf_token"]},
        )
        assert r3.status_code == 403
        assert r3.json()["error"]["code"] == "UNTRUSTED_ORIGIN"

        # Sec-Fetch-Site: cross-site
        r4 = client.patch(
            "/api/settings/controls",
            json={"state_capture_enabled": False},
            headers={**hdrs, "Sec-Fetch-Site": "cross-site"},
        )
        assert r4.status_code == 403
        assert r4.json()["error"]["code"] == "CSRF_CROSS_SITE_REJECTED"

        # Forged 'anon' cookie+header used against authenticated mutation fails binding check
        anon_csrf = create_csrf_token("anon", settings)
        client.cookies.delete("aura_csrf")
        client.cookies.set("aura_csrf", anon_csrf)
        r5 = client.patch(
            "/api/settings/controls",
            json={"state_capture_enabled": False},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": anon_csrf},
        )
        assert r5.status_code == 403
        assert r5.json()["error"]["code"] == "CSRF_TOKEN_INVALID"


def test_cross_user_isolation_export_clear_and_deletions(
    db_session_factory: sessionmaker[Session],
) -> None:
    app, _ = _make_test_app(db_session_factory)
    client_a = TestClient(app)
    client_b = TestClient(app)

    with client_a, client_b:
        hdrs_a, body_a = _register_and_get_headers(client_a, "disposable_user_a", "AlphaStrongPass!99")
        hdrs_b, body_b = _register_and_get_headers(client_b, "disposable_user_b", "BravoStrongPass!99")
        user_a_id = uuid.UUID(body_a["user"]["id"])
        user_b_id = uuid.UUID(body_b["user"]["id"])

        # Seed full relational graphs (including RESTRICT FKs across all 17 tables) for User A & User B
        with db_session_factory() as db:
            conv_a1 = Conversation(user_id=user_a_id, system_type="aura", title="A Primary")
            conv_a2 = Conversation(user_id=user_a_id, system_type="aura", title="A Disposable")
            conv_b = Conversation(user_id=user_b_id, system_type="aura", title="B Secret Chat")
            db.add_all([conv_a1, conv_a2, conv_b])
            db.flush()

            task_a2 = Task(user_id=user_a_id, conversation_id=conv_a2.id, goal="Delete conv test")
            db.add(task_a2)
            db.flush()

            run_a1 = Run(
                user_id=user_a_id,
                system_type="aura",
                conversation_id=conv_a1.id,
                status="completed",
                effective_state_snapshot={"answer_length": "concise"},
                model_name="qwen2.5:1.5b",
                generation_config={"temperature": 0.2},
                prompt_bundle_version="v1.0.0",
            )
            run_a2 = Run(
                user_id=user_a_id,
                system_type="aura",
                conversation_id=conv_a2.id,
                task_id=task_a2.id,
                status="completed",
                effective_state_snapshot={"urgency": "high"},
                model_name="qwen2.5:1.5b",
                generation_config={"temperature": 0.2},
                prompt_bundle_version="v1.0.0",
            )
            db.add_all([run_a1, run_a2])
            db.flush()

            mc_a2 = ModelCall(
                user_id=user_a_id,
                run_id=run_a2.id,
                purpose="respond",
                attempt_number=1,
                model_name="qwen2.5:1.5b",
                status="completed",
            )
            msg_a1 = Message(
                user_id=user_a_id,
                conversation_id=conv_a1.id,
                run_id=run_a1.id,
                role="user",
                content="Keep explanations concise.",
                sequence_num=1,
            )
            msg_a2 = Message(
                user_id=user_a_id,
                conversation_id=conv_a2.id,
                run_id=run_a2.id,
                role="user",
                content="Temp turn message.",
                sequence_num=1,
            )
            msg_b = Message(
                user_id=user_b_id,
                conversation_id=conv_b.id,
                role="user",
                content="User B private content.",
                sequence_num=1,
            )
            db.add_all([mc_a2, msg_a1, msg_a2, msg_b])
            db.flush()

            si_persistent = StateItem(
                user_id=user_a_id,
                field_key="answer_length",
                value_json="concise",
                scope="persistent",
                conversation_id=conv_a2.id,
                origin="explicit",
                source_message_id=msg_a2.id,
                active_status="active",
            )
            si_task_a2 = StateItem(
                user_id=user_a_id,
                field_key="urgency",
                value_json="high",
                scope="task",
                conversation_id=conv_a2.id,
                task_id=task_a2.id,
                origin="explicit",
                active_status="active",
            )
            si_b = StateItem(
                user_id=user_b_id,
                field_key="language",
                value_json="spanish",
                scope="persistent",
                conversation_id=conv_b.id,
                origin="explicit",
                active_status="active",
            )
            db.add_all([si_persistent, si_task_a2, si_b])
            db.flush()

            # Self-referential superseded chain on User A
            si_old = StateItem(
                user_id=user_a_id,
                field_key="answer_length",
                value_json="detailed",
                scope="persistent",
                origin="inferred",
                active_status="superseded",
                superseded_by_id=si_persistent.id,
            )
            db.add(si_old)
            db.flush()

            ev_a1 = StateEvent(
                user_id=user_a_id,
                state_item_id=si_persistent.id,
                old_value_json=None,
                new_value_json="concise",
                operation="create",
                reason="Test preference",
                source="explicit",
                run_id=run_a1.id,
            )
            ev_b = StateEvent(
                user_id=user_b_id,
                state_item_id=si_b.id,
                old_value_json=None,
                new_value_json="spanish",
                operation="create",
                reason="User B preference",
                source="explicit",
            )
            vec = [0.02] * 384
            mem_a = MemoryEmbedding(
                user_id=user_a_id,
                source_message_id=msg_a1.id,
                system_type="s3",
                conversation_id=conv_a1.id,
                embedding=vec,
                embedding_model="all-MiniLM-L6-v2",
            )
            mem_b = MemoryEmbedding(
                user_id=user_b_id,
                source_message_id=msg_b.id,
                system_type="s3",
                conversation_id=conv_b.id,
                embedding=vec,
                embedding_model="all-MiniLM-L6-v2",
            )
            doc_a = Document(
                user_id=user_a_id,
                filename="guide.pdf",
                mime_type="application/pdf",
                storage_uri="/var/aura/private/internal/path/guide.pdf",
                size_bytes=512,
                content_hash="d" * 64,
                status="ready",
            )
            exp_a = Experiment(
                user_id=user_a_id,
                name="Exp A",
                config_hash="e" * 64,
                dataset_version="v1.0.0",
                dataset_hash="f" * 64,
                prompt_bundle_version="v1.0.0",
                model_name="qwen2.5:1.5b",
                generation_config={"temperature": 0.2},
                systems_config={"systems": ["aura", "s1"]},
            )
            job_a = Job(user_id=user_a_id, job_type="experiment_run", payload_json={"x": 1})
            idem_a = IdempotencyRecord(
                user_id=user_a_id,
                operation="send_message",
                idempotency_key="k1",
                request_hash="1" * 64,
                status="completed",
            )
            db.add_all([ev_a1, ev_b, mem_a, mem_b, doc_a, exp_a, job_a, idem_a])
            db.flush()

            chunk_a = DocumentChunk(
                user_id=user_a_id,
                document_id=doc_a.id,
                chunk_index=0,
                chunk_text="Chunk 0",
                embedding=vec,
                embedding_model="all-MiniLM-L6-v2",
            )
            cr_a2 = CaseRun(
                user_id=user_a_id,
                experiment_id=exp_a.id,
                system_type="aura",
                case_id="c1",
                repetition=1,
                turn_number=1,
                run_id=None,
                status="completed",
            )
            db.add_all([chunk_a, cr_a2])
            db.flush()

            lbl_a = EvaluationLabel(
                user_id=user_a_id,
                experiment_id=exp_a.id,
                case_run_id=cr_a2.id,
                case_id="c1",
                turn_number=1,
                metric_name="style_adherence",
                reviewer_ref="researcher",
            )
            db.add(lbl_a)
            db.commit()
            conv_a1_id, conv_a2_id, conv_b_id = conv_a1.id, conv_a2.id, conv_b.id

        # 1. Cross-user HTTP isolation returns 404 (not 403 / not data)
        assert len(client_a.get("/api/conversations").json()) == 2
        assert len(client_b.get("/api/conversations").json()) == 1
        assert client_b.get(f"/api/conversations/{conv_a1_id}").status_code == 404
        assert client_b.delete(f"/api/conversations/{conv_a1_id}", headers=hdrs_b).status_code == 404

        # 2. Controls update + S4 profile edit
        patch_res = client_a.patch(
            "/api/settings/controls",
            json={
                "state_capture_enabled": False,
                "s4_profile_json": {"answer_length": "concise", "language": "English"},
            },
            headers=hdrs_a,
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()
        assert patched["state_capture_enabled"] is False
        assert patched["memory_retention_enabled"] is True
        assert patched["s4_profile_json"]["answer_length"] == "concise"

        # 3. Export returns only User A data and omits secrets, token hashes, internal paths, raw vectors
        export_res = client_a.get("/api/settings/export")
        assert export_res.status_code == 200
        assert "aura-export-disposable_user_a.json" in export_res.headers["content-disposition"]
        exported_text = export_res.text
        assert "password_hash" not in exported_text
        assert "token_hash" not in exported_text
        assert "/var/aura/private/internal/path" not in exported_text
        assert "User B private content" not in exported_text
        exported = json.loads(exported_text)
        assert exported["account"]["username"] == "disposable_user_a"
        assert len(exported["conversations"]) == 2
        assert len(exported["documents"]) == 1
        assert exported["document_chunks"][0]["has_embedding"] is True

        # 4. Delete single conversation (conv_a2 with RESTRICT CaseRun & Task StateItem) preserves persistent StateItem
        del_conv_res = client_a.delete(f"/api/conversations/{conv_a2_id}", headers=hdrs_a)
        assert del_conv_res.status_code == 200
        del_conv = del_conv_res.json()
        assert del_conv["deleted"] is True
        assert del_conv["scoped_state_items_deleted"] == 1
        assert del_conv["persistent_state_items_unlinked"] >= 1
        assert client_a.get(f"/api/conversations/{conv_a2_id}").status_code == 404
        with db_session_factory() as db:
            remaining_si = list(
                db.execute(select(StateItem).where(StateItem.user_id == user_a_id)).scalars()
            )
            assert any(item.scope == "persistent" and item.conversation_id is None for item in remaining_si)

        # 5. Clear saved preferences erases User A state/events/embeddings/snapshots & keeps transcripts + User B
        clear_res = client_a.delete("/api/settings/state", headers=hdrs_a)
        assert clear_res.status_code == 200
        cleared = clear_res.json()
        assert cleared["state_items_deleted"] == 2
        assert cleared["state_events_deleted"] == 1
        assert cleared["memory_embeddings_deleted"] == 1
        assert cleared["messages_marked_ineligible"] == 1
        assert cleared["run_snapshots_cleared"] == 1
        assert cleared["memory_generation"] == 2
        assert cleared["preferences_cleared_at"] is not None

        with db_session_factory() as db:
            assert db.execute(select(StateItem).where(StateItem.user_id == user_a_id)).all() == []
            assert db.execute(select(StateEvent).where(StateEvent.user_id == user_a_id)).all() == []
            assert db.execute(select(MemoryEmbedding).where(MemoryEmbedding.user_id == user_a_id)).all() == []
            preserved_msg = db.execute(select(Message).where(Message.user_id == user_a_id)).scalar_one()
            assert preserved_msg.state_extraction_eligible is False
            preserved_run = db.execute(select(Run).where(Run.user_id == user_a_id)).scalar_one()
            assert preserved_run.effective_state_snapshot is None
            user_a_row = db.execute(select(User).where(User.id == user_a_id)).scalar_one()
            assert user_a_row.s4_profile_json == {"answer_length": "concise", "language": "English"}
            # User B state & memory remain untouched
            assert len(db.execute(select(StateItem).where(StateItem.user_id == user_b_id)).all()) == 1
            assert len(db.execute(select(MemoryEmbedding).where(MemoryEmbedding.user_id == user_b_id)).all()) == 1

        # 6. Account deletion rejects wrong password and permanently deletes all rows on correct password
        bad_del = client_a.request(
            "DELETE",
            "/api/settings/account",
            json={"password": "WrongConfirmation!1"},
            headers=hdrs_a,
        )
        assert bad_del.status_code == 403
        assert bad_del.json()["error"]["code"] == "INVALID_PASSWORD_CONFIRMATION"

        good_del = client_a.request(
            "DELETE",
            "/api/settings/account",
            json={"password": "AlphaStrongPass!99"},
            headers=hdrs_a,
        )
        assert good_del.status_code == 200
        assert good_del.json()["deleted"] is True
        assert good_del.json()["deleted_username"] == "disposable_user_a"

        assert client_a.get("/api/auth/me").status_code == 401
        login_deleted = client_a.post(
            "/api/auth/login",
            json={"username": "disposable_user_a", "password": "AlphaStrongPass!99"},
            headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": good_del.json()["csrf_token"]},
        )
        assert login_deleted.status_code == 401

        with db_session_factory() as db:
            assert db.execute(select(User).where(User.id == user_a_id)).scalar_one_or_none() is None
            assert db.execute(select(Conversation).where(Conversation.user_id == user_a_id)).all() == []
            assert db.execute(select(Experiment).where(Experiment.user_id == user_a_id)).all() == []
            # User B remains completely intact
            assert db.execute(select(User).where(User.id == user_b_id)).scalar_one_or_none() is not None
            assert client_b.get(f"/api/conversations/{conv_b_id}").status_code == 200
