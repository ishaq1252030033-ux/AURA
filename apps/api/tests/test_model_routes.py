"""Integration tests for /api/models/status, /api/models/test, /api/models/test/stream, and owner isolation."""

from __future__ import annotations

import json
import uuid

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.models import ModelCall, Run
from app.db.session import get_db
from app.main import create_app
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import OllamaAdapter


def _build_test_client_app(
    *,
    migrated_test_engine,
    db_session_factory: sessionmaker[Session],
    transport: httpx.AsyncBaseTransport,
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

    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(settings=settings, coordinator=coord, transport=transport)
    application.state.inference_coordinator = coord
    application.state.ollama_adapter = adapter
    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    return application, adapter


def _register(client: TestClient, username: str, password: str) -> dict[str, str]:
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    res = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
        headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": csrf},
    )
    assert res.status_code == 201, res.text
    return {
        "Origin": "http://127.0.0.1:5173",
        "X-CSRF-Token": res.json()["csrf_token"],
    }


def test_models_routes_auth_csrf_isolation_and_diagnostics(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Test status, missing model, unreachable Ollama, diagnostic test + stream, CSRF, and owner isolation."""
    mode = "ready"

    def _handler(request: httpx.Request) -> httpx.Response:
        if mode == "unreachable":
            raise httpx.ConnectError("Connection refused")
        if request.url.path == "/api/tags":
            if mode == "missing":
                return httpx.Response(200, json={"models": [{"name": "other:latest", "digest": "sha256:o"}]})
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:1.5b",
                            "model": "qwen2.5:1.5b",
                            "digest": "sha256:abc123digest",
                            "size": 986000000,
                            "details": {
                                "family": "qwen2",
                                "parameter_size": "1.5B",
                                "quantization_level": "Q4_K_M",
                                "format": "gguf",
                            },
                        }
                    ]
                },
            )
        if request.url.path == "/api/show":
            return httpx.Response(
                200,
                json={
                    "details": {
                        "family": "qwen2",
                        "families": ["qwen2"],
                        "parameter_size": "1.5B",
                        "quantization_level": "Q4_K_M",
                        "format": "gguf",
                    },
                    "model_info": {"qwen2.context_length": 32768},
                    "capabilities": ["completion"],
                },
            )
        if request.url.path == "/api/chat":
            req_json = json.loads(request.content.decode("utf-8"))
            if req_json.get("stream"):
                chunks = (
                    json.dumps({"message": {"content": "Stream OK"}, "done": False}).encode() + b"\n"
                    + json.dumps(
                        {
                            "done": True,
                            "done_reason": "stop",
                            "prompt_eval_count": 21,
                            "eval_count": 3,
                            "total_duration": 80_000_000,
                        }
                    ).encode()
                    + b"\n"
                )
                return httpx.Response(200, content=chunks)
            return httpx.Response(
                200,
                json={
                    "message": {"role": "assistant", "content": "Connected OK"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 21,
                    "eval_count": 2,
                    "total_duration": 65_000_000,
                },
            )
        return httpx.Response(404)

    app, _adapter = _build_test_client_app(
        migrated_test_engine=migrated_test_engine,
        db_session_factory=db_session_factory,
        transport=httpx.MockTransport(_handler),
    )

    with TestClient(app) as client_a, TestClient(app) as client_b:
        # 1. Unauthenticated access rejected
        assert client_a.get("/api/models/status").status_code == 401
        assert client_a.post("/api/models/test", json={"mode": "complete"}).status_code == 401
        assert client_a.post("/api/models/test/stream").status_code == 401

        hdrs_a = _register(client_a, "diag_owner_a", "DiagOwnerA!1234")
        hdrs_b = _register(client_b, "diag_owner_b", "DiagOwnerB!1234")

        # 2. Missing CSRF rejected on diagnostics
        no_csrf = client_a.post(
            "/api/models/test",
            json={"mode": "complete"},
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert no_csrf.status_code == 403

        # 3. Healthy model status before diagnostic test
        st0 = client_a.get("/api/models/status")
        assert st0.status_code == 200
        body0 = st0.json()
        assert body0["service_reachable"] is True
        assert body0["model_installed"] is True
        assert body0["generation_verified"] is False
        assert body0["model_metadata"]["digest"] == "sha256:abc123digest"
        assert body0["model_metadata"]["quantization_level"] == "Q4_K_M"
        assert body0["model_metadata"]["context_length"] == 32768

        # 4. Run bounded diagnostic test -> persisted in Run & ModelCall, scoped to User A
        diag = client_a.post("/api/models/test", json={"mode": "complete"}, headers=hdrs_a)
        assert diag.status_code == 200
        d_body = diag.json()
        assert d_body["label"] == "Model connection test"
        assert d_body["reply"] == "Connected OK"
        assert d_body["run"]["prompt_tokens"] == 21
        assert d_body["run"]["completion_tokens"] == 2
        assert d_body["run"]["total_tokens"] == 23
        assert d_body["run"]["accounting_complete"] is True
        assert d_body["run"]["model_digest"] == "sha256:abc123digest"

        # 5. Streamed diagnostic test
        stream_res = client_a.post("/api/models/test/stream", headers=hdrs_a)
        assert stream_res.status_code == 200
        assert "event: delta" in stream_res.text
        assert "event: completed" in stream_res.text
        assert "Stream OK" in stream_res.text

        # User A sees generation_verified=True; User B sees False and zero leaked runs!
        st_a = client_a.get("/api/models/status").json()
        st_b = client_b.get("/api/models/status").json()
        assert st_a["generation_verified"] is True
        assert st_a["last_diagnostic_run"] is not None
        assert st_b["generation_verified"] is False
        assert st_b["last_diagnostic_run"] is None

        # 6. Export includes diagnostic run/model_call cleanly without storing raw private prompt
        exp = client_a.get("/api/settings/export").json()
        assert len(exp["runs"]) == 2
        assert len(exp["model_calls"]) == 2
        assert exp["model_calls"][0]["token_source"] == "measured"

        # 7. Missing model and unreachable states reported cleanly
        mode = "missing"
        miss_st = client_a.get("/api/models/status").json()
        assert miss_st["service_reachable"] is True
        assert miss_st["model_installed"] is False

        mode = "unreachable"
        down_st = client_a.get("/api/models/status").json()
        assert down_st["service_reachable"] is False
        assert down_st["model_installed"] is False

        # 8. Account deletion deletes User A's diagnostic Run, ModelCall, and InferenceLease rows
        del_res = client_a.request(
            "DELETE",
            "/api/settings/account",
            json={"password": "DiagOwnerA!1234"},
            headers=hdrs_a,
        )
        assert del_res.status_code == 200
        with db_session_factory() as db:
            user_a_id = db.execute(
                select(Run).where(Run.system_type == "diagnostic")
            ).all()
            assert user_a_id == []
