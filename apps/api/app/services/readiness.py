"""Readiness probe helpers verifying PostgreSQL connectivity, pgvector, migrations, and Ollama."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.schemas.health import (
    DatabaseReadinessCheck,
    EmbeddingReadinessCheck,
    OllamaReadinessCheck,
    WorkerReadinessCheck,
)

_API_ROOT = Path(__file__).resolve().parents[2]


def get_expected_alembic_head() -> str | None:
    """Return the single head revision from local Alembic migration scripts."""
    alembic_ini = _API_ROOT / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    cfg.set_main_option("script_location", str(_API_ROOT / "app" / "db" / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    return heads[0] if len(heads) == 1 else (",".join(heads) if heads else None)


def check_database_readiness(settings: Settings) -> DatabaseReadinessCheck:
    """Probe PostgreSQL connectivity, pgvector extension, and Alembic revision safely.

    Never surfaces connection URLs, credentials, or raw database exception strings.
    """
    head_revision = get_expected_alembic_head()
    timeout_ms = settings.db_readiness_timeout_seconds * 1000

    engine = create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=False,
        connect_args={"connect_timeout": settings.db_readiness_timeout_seconds},
    )

    try:
        with engine.connect() as conn:
            conn.execute(text(f"SET statement_timeout = {int(timeout_ms)}"))
            conn.execute(text("SELECT 1"))

            vector_ext = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()

            has_alembic_table = conn.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version'"
                    ")"
                )
            ).scalar_one()

            current_revision: str | None = None
            if has_alembic_table:
                revs = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
                current_revision = ",".join(revs) if revs else None

        pgvector_status = "ok" if vector_ext is not None else "missing"

        if not has_alembic_table or current_revision is None:
            migrations_status = "uninitialized"
        elif head_revision is not None and current_revision == head_revision:
            migrations_status = "up_to_date"
        else:
            migrations_status = "pending"

        all_ok = pgvector_status == "ok" and migrations_status == "up_to_date"
        if all_ok:
            return DatabaseReadinessCheck(
                status="ok",
                required=True,
                connectivity="ok",
                pgvector="ok",
                migrations="up_to_date",
                current_revision=current_revision,
                head_revision=head_revision,
                detail="PostgreSQL connection, pgvector extension, and migrations are ready.",
            )

        issues: list[str] = []
        if pgvector_status != "ok":
            issues.append("pgvector extension is not enabled")
        if migrations_status == "uninitialized":
            issues.append("database migrations have not been applied")
        elif migrations_status == "pending":
            issues.append("database migration revision does not match head")

        return DatabaseReadinessCheck(
            status="degraded",
            required=True,
            connectivity="ok",
            pgvector=pgvector_status,
            migrations=migrations_status,
            current_revision=current_revision,
            head_revision=head_revision,
            detail="; ".join(issues) + ".",
        )
    except (SQLAlchemyError, OSError):
        return DatabaseReadinessCheck(
            status="unavailable",
            required=True,
            connectivity="unavailable",
            pgvector="not_checked",
            migrations="not_checked",
            current_revision=None,
            head_revision=head_revision,
            detail="Database connection could not be established within readiness timeout.",
        )
    finally:
        engine.dispose()


def check_ollama_readiness(settings: Settings) -> OllamaReadinessCheck:
    """Probe Ollama `/api/tags` reachability and active model presence without generating."""
    active_model = settings.ollama_active_model
    timeout = httpx.Timeout(
        timeout=3.0,
        connect=min(settings.ollama_connect_timeout_seconds, 2.0),
        read=2.5,
    )
    try:
        resp = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=timeout)
    except (httpx.HTTPError, OSError):
        return OllamaReadinessCheck(
            status="unavailable",
            required=False,
            reachable=False,
            active_model=active_model,
            model_installed=False,
            detail="Ollama service is unreachable at configured server URL.",
        )

    if resp.status_code >= 400:
        return OllamaReadinessCheck(
            status="unavailable",
            required=False,
            reachable=False,
            active_model=active_model,
            model_installed=False,
            detail=f"Ollama probe returned HTTP {resp.status_code}.",
        )

    try:
        payload = resp.json()
    except ValueError:
        return OllamaReadinessCheck(
            status="unavailable",
            required=False,
            reachable=False,
            active_model=active_model,
            model_installed=False,
            detail="Ollama /api/tags returned malformed JSON.",
        )

    raw_models = payload.get("models", []) if isinstance(payload, dict) else []
    installed_names = {
        str(entry.get("name") or entry.get("model") or "")
        for entry in raw_models
        if isinstance(entry, dict)
    } | {
        str(entry.get("model") or "")
        for entry in raw_models
        if isinstance(entry, dict)
    }
    model_installed = active_model in installed_names

    if model_installed:
        return OllamaReadinessCheck(
            status="ok",
            required=False,
            reachable=True,
            active_model=active_model,
            model_installed=True,
            detail=f"Ollama is reachable and '{active_model}' is installed.",
        )

    return OllamaReadinessCheck(
        status="degraded",
        required=False,
        reachable=True,
        active_model=active_model,
        model_installed=False,
        detail=f"Ollama is reachable, but configured model '{active_model}' is not installed.",
    )


def check_embedding_readiness(settings: Settings) -> EmbeddingReadinessCheck:
    """Verify SentenceTransformers installation and pinned local snapshot without blocking."""
    repo_folder = f"models--{settings.embedding_model_name.replace('/', '--')}"
    if os.environ.get("HF_HUB_CACHE"):
        hf_hub_dir = Path(os.environ["HF_HUB_CACHE"])
    elif os.environ.get("HF_HOME"):
        hf_hub_dir = Path(os.environ["HF_HOME"]) / "hub"
    else:
        hf_hub_dir = Path.home() / ".cache" / "huggingface" / "hub"
    hf_home = hf_hub_dir / repo_folder / "snapshots" / settings.embedding_model_revision
    try:
        import sentence_transformers  # noqa: F401
        pkg_ok = True
    except ImportError:
        pkg_ok = False

    if not pkg_ok:
        return EmbeddingReadinessCheck(
            status="degraded",
            required=False,
            model_name=settings.embedding_model_name,
            revision=settings.embedding_model_revision,
            dimension=settings.embedding_dimension,
            device=settings.embedding_device,
            chunking_version=settings.embedding_chunking_version,
            detail="sentence-transformers package is not installed.",
        )

    if settings.embedding_local_files_only and not hf_home.is_dir():
        return EmbeddingReadinessCheck(
            status="degraded",
            required=False,
            model_name=settings.embedding_model_name,
            revision=settings.embedding_model_revision,
            dimension=settings.embedding_dimension,
            device=settings.embedding_device,
            chunking_version=settings.embedding_chunking_version,
            detail=(
                f"Pinned embedding snapshot '{settings.embedding_model_revision}' "
                "was not found in local HuggingFace cache."
            ),
        )

    return EmbeddingReadinessCheck(
        status="ok",
        required=False,
        model_name=settings.embedding_model_name,
        revision=settings.embedding_model_revision,
        dimension=settings.embedding_dimension,
        device=settings.embedding_device,
        chunking_version=settings.embedding_chunking_version,
        detail=(
            f"Sentence Transformers '{settings.embedding_model_name}' "
            f"({settings.embedding_dimension}d, {settings.embedding_device}) ready."
        ),
    )


def check_worker_readiness(settings: Settings, *, db_ready: bool) -> WorkerReadinessCheck:
    """Inspect active background worker heartbeats and stale pending queue jobs."""
    if not db_ready:
        return WorkerReadinessCheck(
            status="not_checked",
            required=False,
            detail="Background worker status skipped while PostgreSQL is unavailable.",
        )

    from app.db.models import Job, WorkerHeartbeat

    now = datetime.now(timezone.utc)
    fresh_cutoff = now - timedelta(seconds=max(60, settings.worker_lease_seconds))
    stale_cutoff = now - timedelta(seconds=5)
    timeout_ms = settings.db_readiness_timeout_seconds * 1000
    engine = create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=False,
        connect_args={"connect_timeout": settings.db_readiness_timeout_seconds},
    )
    try:
        with engine.connect() as conn:
            conn.execute(text(f"SET statement_timeout = {int(timeout_ms)}"))
            active_workers = int(
                conn.execute(
                    select(func.count(WorkerHeartbeat.worker_id)).where(
                        WorkerHeartbeat.status != "stopped",
                        WorkerHeartbeat.last_seen_at >= fresh_cutoff,
                    )
                ).scalar_one()
                or 0
            )
            queued_jobs = int(
                conn.execute(
                    select(func.count(Job.id)).where(Job.status == "pending")
                ).scalar_one()
                or 0
            )
            stale_queued_jobs = int(
                conn.execute(
                    select(func.count(Job.id)).where(
                        Job.status == "pending",
                        Job.run_after <= stale_cutoff,
                    )
                ).scalar_one()
                or 0
            )
            oldest_queued_dt = conn.execute(
                select(func.min(Job.created_at)).where(Job.status == "pending")
            ).scalar_one()

        oldest_secs = (
            max(0.0, round((now - oldest_queued_dt).total_seconds(), 1))
            if oldest_queued_dt is not None
            else None
        )
        if active_workers > 0:
            return WorkerReadinessCheck(
                status="ok",
                required=False,
                active_workers=active_workers,
                queued_jobs=queued_jobs,
                stale_queued_jobs=stale_queued_jobs,
                oldest_queued_seconds=oldest_secs,
                detail=f"{active_workers} active background worker(s) polling queue.",
            )
        if stale_queued_jobs > 0:
            return WorkerReadinessCheck(
                status="unavailable",
                required=False,
                active_workers=0,
                queued_jobs=queued_jobs,
                stale_queued_jobs=stale_queued_jobs,
                oldest_queued_seconds=oldest_secs,
                detail=(
                    f"No active background worker detected and {stale_queued_jobs} queued job(s) "
                    "have stalled waiting for execution."
                ),
            )
        return WorkerReadinessCheck(
            status="degraded",
            required=False,
            active_workers=0,
            queued_jobs=queued_jobs,
            stale_queued_jobs=0,
            oldest_queued_seconds=oldest_secs,
            detail="No active background worker heartbeat detected (`python -m app.worker`).",
        )
    except (SQLAlchemyError, OSError):
        return WorkerReadinessCheck(
            status="degraded",
            required=False,
            detail="Unable to query worker heartbeat status cleanly.",
        )
    finally:
        engine.dispose()
