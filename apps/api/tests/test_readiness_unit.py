"""Unit tests for Module 2 configuration, /api/health/ready sanitization, and liveness isolation."""

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.coordination import compute_request_hash
from app.main import app
from app.schemas.health import DatabaseReadinessCheck, OllamaReadinessCheck


def test_settings_database_and_embedding_defaults() -> None:
    """Validated settings include database pool, timeouts, and 384d embedding defaults."""
    settings = Settings(_env_file=None)
    assert settings.sqlalchemy_database_url.startswith("postgresql+psycopg://")
    assert settings.db_connect_timeout_seconds >= 1
    assert settings.db_readiness_timeout_seconds >= 1
    assert settings.db_pool_size >= 1
    assert settings.embedding_model_name == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.embedding_dimension == 384


def test_liveness_stays_ok_during_database_outage(monkeypatch) -> None:
    """GET /api/health stays 200 OK even when DATABASE_URL points to an unreachable port."""
    get_settings.cache_clear()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://secret_user:super_secret_pw@127.0.0.1:59999/aura_missing",
    )
    try:
        client = TestClient(app)
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["liveness_only"] is True
        assert body["checks"]["database"] == "not_checked"
    finally:
        get_settings.cache_clear()


def test_readiness_returns_503_without_exposing_secrets(monkeypatch) -> None:
    """GET /api/health/ready returns 503 on DB outage and never leaks URLs or passwords."""
    get_settings.cache_clear()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://secret_user:super_secret_pw@127.0.0.1:59999/aura_missing",
    )
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:59998")
    monkeypatch.setenv("OLLAMA_CONNECT_TIMEOUT_SECONDS", "0.5")
    monkeypatch.setenv("DB_READINESS_TIMEOUT_SECONDS", "1")
    try:
        client = TestClient(app)
        resp = client.get("/api/health/ready")
        assert resp.status_code == 503
        raw_text = resp.text
        assert "super_secret_pw" not in raw_text
        assert "secret_user" not in raw_text
        assert "59999" not in raw_text

        body = resp.json()
        assert body["status"] == "not_ready"
        assert body["chat_ready"] is False
        assert body["checks"]["api"]["status"] == "ok"
        assert body["checks"]["database"]["status"] == "unavailable"
        assert body["checks"]["database"]["connectivity"] == "unavailable"
        assert body["checks"]["ollama"]["status"] == "unavailable"
        assert body["checks"]["ollama"]["reachable"] is False
        assert body["checks"]["embeddings"]["status"] in {"ok", "degraded"}
        assert body["checks"]["embeddings"]["dimension"] == 384
    finally:
        get_settings.cache_clear()


def test_readiness_returns_200_when_database_check_passes(monkeypatch) -> None:
    """GET /api/health/ready returns 200 when DB prerequisites pass, reporting Ollama status truthfully."""
    from app.api.routes import health as health_route

    def _fake_ok(_settings: Settings) -> DatabaseReadinessCheck:
        return DatabaseReadinessCheck(
            status="ok",
            required=True,
            connectivity="ok",
            pgvector="ok",
            migrations="up_to_date",
            current_revision="0003_module4_model_calls_leases",
            head_revision="0003_module4_model_calls_leases",
            detail="PostgreSQL connection, pgvector extension, and migrations are ready.",
        )

    def _fake_ollama_down(settings: Settings) -> OllamaReadinessCheck:
        return OllamaReadinessCheck(
            status="unavailable",
            required=False,
            reachable=False,
            active_model=settings.ollama_active_model,
            model_installed=False,
            detail="Ollama service is unreachable at configured server URL.",
        )

    monkeypatch.setattr(health_route, "check_database_readiness", _fake_ok)
    monkeypatch.setattr(health_route, "check_ollama_readiness", _fake_ollama_down)
    client = TestClient(app)
    resp = client.get("/api/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["chat_ready"] is False
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["ollama"]["status"] == "unavailable"
    assert body["checks"]["ollama"]["reachable"] is False
    assert body["checks"]["embeddings"]["status"] in {"ok", "degraded"}

    # When DB, Ollama, and Embeddings all report ok, chat_ready becomes True
    def _fake_ollama_ok(settings: Settings) -> OllamaReadinessCheck:
        return OllamaReadinessCheck(
            status="ok",
            required=False,
            reachable=True,
            active_model=settings.ollama_active_model,
            model_installed=True,
            detail="OK",
        )

    from app.schemas.health import EmbeddingReadinessCheck

    monkeypatch.setattr(health_route, "check_ollama_readiness", _fake_ollama_ok)
    monkeypatch.setattr(
        health_route,
        "check_embedding_readiness",
        lambda _s: EmbeddingReadinessCheck(
            status="ok",
            required=False,
            model_name="sentence-transformers/all-MiniLM-L6-v2",
            revision="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
            dimension=384,
            device="cpu",
            cached_locally=True,
            detail="OK",
        ),
    )
    ok_resp = client.get("/api/health/ready")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["chat_ready"] is True


def test_request_hash_is_deterministic() -> None:
    """Equivalent payloads with different key order yield identical SHA-256 hashes."""
    h1 = compute_request_hash({"b": 2, "a": 1, "nested": {"y": True, "x": "ok"}})
    h2 = compute_request_hash({"nested": {"x": "ok", "y": True}, "a": 1, "b": 2})
    assert h1 == h2
    assert len(h1) == 64
