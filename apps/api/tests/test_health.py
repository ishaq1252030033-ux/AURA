"""Module 0 tests for API liveness, OpenAPI docs, and validated configuration."""

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app


def test_health_liveness_returns_ok() -> None:
    """GET /api/health returns liveness-only status and configured model metadata."""
    client = TestClient(app)
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["liveness_only"] is True
    assert payload["service"] == "aura-api"
    assert payload["checks"] == {
        "api": "running",
        "database": "not_checked",
        "ollama": "not_checked",
    }
    assert payload["config"]["default_model"] == "qwen2.5:1.5b"
    assert payload["config"]["experiment_model"] == "qwen2.5:3b"
    assert payload["config"]["ollama_base_url"]


def test_openapi_docs_accessible() -> None:
    """FastAPI OpenAPI JSON and Swagger UI are accessible."""
    client = TestClient(app)

    schema_resp = client.get("/openapi.json")
    assert schema_resp.status_code == 200
    assert "/api/health" in schema_resp.json()["paths"]

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200


def test_settings_env_override(monkeypatch) -> None:
    """Environment variables override default port, Ollama URL, and model tags."""
    monkeypatch.setenv("API_PORT", "8123")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11500")
    monkeypatch.setenv("OLLAMA_ACTIVE_MODEL", "qwen2.5:3b")

    settings = Settings(_env_file=None)
    assert settings.api_port == 8123
    assert settings.ollama_base_url == "http://127.0.0.1:11500"
    assert settings.ollama_active_model == "qwen2.5:3b"
