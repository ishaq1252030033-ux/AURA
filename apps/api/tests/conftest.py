"""Pytest fixtures guarding real PostgreSQL + pgvector integration tests."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import create_db_engine

_API_ROOT = Path(__file__).resolve().parents[1]


def _make_alembic_config(db_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(_API_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_API_ROOT / "app" / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Require an explicit AURA_TEST_DATABASE_URL distinct from dev DATABASE_URL."""
    raw = os.environ.get("AURA_TEST_DATABASE_URL", "").strip()
    if not raw:
        pytest.skip(
            "AURA_TEST_DATABASE_URL is not set; skipping real PostgreSQL + pgvector integration tests."
        )

    test_settings = Settings(_env_file=None, database_url=raw, aura_test_database_url=raw)
    default_settings = Settings(_env_file=None)
    if test_settings.sqlalchemy_database_url == default_settings.sqlalchemy_database_url:
        raise RuntimeError(
            "Refusing to run destructive integration tests against the default development DATABASE_URL. "
            "Point AURA_TEST_DATABASE_URL to a dedicated disposable test database."
        )
    return test_settings.sqlalchemy_database_url


@pytest.fixture(scope="session")
def migrated_test_engine(test_db_url: str) -> Generator[Engine, None, None]:
    """Verify clean downgrade/upgrade on the dedicated test DB and yield an Engine."""
    cfg = _make_alembic_config(test_db_url)
    prev_override = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = test_db_url
    try:
        # Exercise full fresh upgrade -> downgrade -> upgrade in disposable test DB only
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        engine = create_db_engine(
            Settings(_env_file=None, database_url=test_db_url),
            url_override=test_db_url,
        )
        try:
            yield engine
        finally:
            engine.dispose()
    finally:
        if prev_override is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = prev_override


@pytest.fixture()
def db_session_factory(migrated_test_engine: Engine) -> sessionmaker[Session]:
    """Return a clean sessionmaker and truncate tables between tests."""
    with migrated_test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE worker_heartbeats, storage_cleanups, auth_rate_limits, inference_leases, idempotency_records, jobs, "
                "evaluation_labels, memory_embeddings, case_runs, experiments, document_chunks, "
                "documents, state_key_barriers, state_events, state_items, messages, model_calls, "
                "runs, tasks, conversations, sessions, users CASCADE"
            )
        )
    return sessionmaker(bind=migrated_test_engine, autoflush=False, expire_on_commit=False)
