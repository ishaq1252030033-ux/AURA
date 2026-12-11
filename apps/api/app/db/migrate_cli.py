"""Dedicated one-shot container/CLI database readiness + Alembic migration entrypoint."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.services.readiness import get_expected_alembic_head

logger = logging.getLogger(__name__)
_API_ROOT = Path(__file__).resolve().parents[2]


def run_migrations_with_wait(*, max_wait_seconds: int = 45) -> int:
    """Wait for PostgreSQL connectivity, run alembic upgrade head, and verify pgvector + head."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    settings = get_settings()
    head_rev = get_expected_alembic_head()
    deadline = time.monotonic() + max_wait_seconds
    last_err: str = "PostgreSQL did not respond in time."

    engine = create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=False,
        connect_args={"connect_timeout": min(settings.db_connect_timeout_seconds, 5)},
    )
    try:
        ready = False
        while time.monotonic() < deadline:
            try:
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                ready = True
                break
            except Exception as exc:
                last_err = type(exc).__name__
                logger.info("Waiting for PostgreSQL readiness (%s)...", last_err)
                time.sleep(1.5)

        if not ready:
            logger.error("Migration aborted: database unreachable (%s).", last_err)
            return 1

        cfg = AlembicConfig(str(_API_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(_API_ROOT / "app" / "db" / "migrations"))
        cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_database_url)
        logger.info("Applying Alembic migrations up to head (%s)...", head_rev)
        command.upgrade(cfg, "head")

        with engine.connect() as conn:
            ext = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
            revs = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            curr_rev = ",".join(revs) if revs else None

        if ext is None:
            logger.error("Migration check failed: pgvector extension is missing.")
            return 1
        if head_rev is not None and curr_rev != head_rev:
            logger.error(
                "Migration check failed: current revision '%s' != head '%s'.",
                curr_rev,
                head_rev,
            )
            return 1

        logger.info(
            "Database migration complete: revision=%s, pgvector=%s.",
            curr_rev,
            ext,
        )
        return 0
    except Exception as exc:
        logger.error("Migration failed cleanly: %s", type(exc).__name__)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(run_migrations_with_wait())
