"""Unit and configuration verification tests for Module 14 deployment hardening."""

from __future__ import annotations

from pathlib import Path
import re
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.db.migrate_cli import run_migrations_with_wait
from app.evaluation.validation import _resolve_datasets_root, load_benchmark_cases
from app.services.readiness import check_embedding_readiness

REPO_ROOT = Path(__file__).resolve().parents[3]


class _ComposeYamlLoader(yaml.SafeLoader):
    """YAML SafeLoader subclass ignoring Docker Compose !override / !reset tags cleanly."""


def _compose_tag_constructor(loader: yaml.SafeLoader, node: yaml.Node) -> object:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_ComposeYamlLoader.add_constructor("!override", _compose_tag_constructor)
_ComposeYamlLoader.add_constructor("!reset", _compose_tag_constructor)


def _load_compose_yaml(path: Path) -> dict[str, object]:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeYamlLoader)


def test_production_env_rejects_insecure_cookies(monkeypatch: pytest.MonkeyPatch) -> None:
    """Running AURA_ENV=production without Secure cookies must fail fast at Settings validation."""
    monkeypatch.setenv("AURA_ENV", "production")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.setenv("AUTH_SECRET_KEY", "a" * 64)
    monkeypatch.setenv("CORS_ORIGINS", "https://aura.example.internal")
    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", "https://aura.example.internal")
    with pytest.raises(ValidationError):
        Settings()


def test_dataset_root_override_loads_container_mounted_datasets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AURA_DATASETS_ROOT allows containers running outside repo tree to resolve registered datasets."""
    datasets_root = REPO_ROOT / "datasets"
    monkeypatch.setenv("AURA_DATASETS_ROOT", str(datasets_root))
    resolved = _resolve_datasets_root()
    assert resolved == datasets_root.resolve()
    cases, errors, _hashes = load_benchmark_cases(resolved / "benchmark_v1")
    assert errors == []
    assert len(cases) == 120


def test_embedding_readiness_honors_hf_cache_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """check_embedding_readiness must honor HF_HOME / HF_HUB_CACHE volume paths inside containers."""
    # Ensure huggingface_hub constants bind to the real local cache before monkeypatching HF_HOME
    import sentence_transformers  # noqa: F401

    model_name = "sentence-transformers/all-MiniLM-L6-v2"
    revision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    hub_dir = (
        tmp_path
        / "hf"
        / "hub"
        / "models--sentence-transformers--all-MiniLM-L6-v2"
        / "snapshots"
        / revision
    )
    hub_dir.mkdir(parents=True)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)

    fake_settings = SimpleNamespace(
        embedding_model_name=model_name,
        embedding_model_revision=revision,
        embedding_device="cpu",
        embedding_local_files_only=True,
        embedding_dimension=384,
        embedding_chunking_version="chunk-v1.0.0",
    )
    status = check_embedding_readiness(fake_settings)  # type: ignore[arg-type]
    assert status.status == "ok"
    assert status.device == "cpu"
    assert status.dimension == 384


def test_migrate_cli_returns_nonzero_when_db_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dedicated one-shot migrate CLI must exit non-zero cleanly when PostgreSQL cannot be reached."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://invalid:invalid@127.0.0.1:1/missing")
    get_settings.cache_clear()
    try:
        rc = run_migrations_with_wait(max_wait_seconds=1)
        assert rc == 1
    finally:
        get_settings.cache_clear()


def test_deploy_env_examples_contain_no_real_secrets_and_no_preview_fixtures_flag() -> None:
    """Committed env templates must preserve placeholder secrets and match documented security defaults."""
    local_tpl = (REPO_ROOT / "infra" / ".env.deploy.example").read_text(encoding="utf-8")
    https_tpl = (REPO_ROOT / "infra" / ".env.https.example").read_text(encoding="utf-8")
    assert "replace_with_generated_postgres_password" in local_tpl
    assert "replace_with_generated_64_char_hex_secret" in local_tpl
    assert "EMBEDDING_DEVICE=cpu" in local_tpl
    assert "replace_with_generated_postgres_password" in https_tpl
    assert "replace_with_generated_64_char_hex_secret" in https_tpl
    assert "AUTH_COOKIE_SECURE=true" in https_tpl
    assert "AURA_ENV=production" in https_tpl
    assert "AURA_PUBLIC_ORIGIN=https://aura.example.internal" in https_tpl


def test_https_redirect_uses_configured_origin_with_uri_and_never_trusts_host() -> None:
    """Caddyfile.https HTTP->HTTPS redirect must use configured AURA_PUBLIC_ORIGIN + {uri}, never {host}."""
    caddyfile = (REPO_ROOT / "infra" / "proxy" / "Caddyfile.https").read_text(encoding="utf-8")
    assert "{host}" not in caddyfile
    assert "redir {$AURA_PUBLIC_ORIGIN}{uri} 308" in caddyfile

    https_compose = _load_compose_yaml(REPO_ROOT / "infra" / "docker-compose.https.yml")
    web_env = https_compose["services"]["web"]["environment"]  # type: ignore[index]
    assert web_env["AURA_PUBLIC_ORIGIN"].startswith("${AURA_PUBLIC_ORIGIN:?")
    assert web_env["AURA_PUBLIC_HOST"].startswith("${AURA_PUBLIC_HOST:?")
    assert https_compose["services"]["api"]["environment"]["AUTH_COOKIE_SECURE"] == "true"
    assert https_compose["services"]["api"]["environment"]["AURA_ENV"] == "production"


def test_deployment_images_are_digest_pinned_without_latest() -> None:
    """All Dockerfiles and third-party Compose images must be digest-pinned (@sha256:...) with no :latest."""
    sha_pattern = re.compile(r"@sha256:[0-9a-f]{64}$")

    api_df = (REPO_ROOT / "apps" / "api" / "Dockerfile").read_text(encoding="utf-8")
    web_df = (REPO_ROOT / "apps" / "web" / "Dockerfile").read_text(encoding="utf-8")
    for df_text in (api_df, web_df):
        from_lines = [
            ln.strip() for ln in df_text.splitlines() if ln.strip().upper().startswith("FROM ")
        ]
        assert from_lines
        for ln in from_lines:
            image_ref = ln.split()[1]
            assert ":latest" not in image_ref
            assert sha_pattern.search(image_ref), f"Unpinned Dockerfile FROM: {ln}"

    deploy_compose = yaml.safe_load(
        (REPO_ROOT / "infra" / "docker-compose.deploy.yml").read_text(encoding="utf-8")
    )
    for svc_name in ("postgres", "ollama"):
        img = deploy_compose["services"][svc_name]["image"]
        assert ":latest" not in img
        assert sha_pattern.search(img), f"Unpinned service image '{svc_name}': {img}"


def test_portable_ollama_override_points_api_and_worker_to_internal_ollama() -> None:
    """Portable Ollama override must configure BOTH api and worker to http://ollama:11434 with zero exposed ports."""
    deploy_compose = _load_compose_yaml(REPO_ROOT / "infra" / "docker-compose.deploy.yml")
    portable_compose = _load_compose_yaml(
        REPO_ROOT / "infra" / "docker-compose.portable-ollama.yml"
    )

    ollama_def = deploy_compose["services"]["ollama"]
    assert "ports" not in ollama_def
    assert any(
        str(v).endswith(":/root/.ollama") for v in ollama_def.get("volumes", [])
    )

    for svc_name in ("api", "worker"):
        svc = portable_compose["services"][svc_name]
        assert svc["environment"]["OLLAMA_BASE_URL"] == "http://ollama:11434"
        assert svc["depends_on"]["ollama"]["condition"] == "service_healthy"

