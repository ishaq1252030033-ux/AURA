"""Explicit SQLAlchemy engine, session factory, and transaction helpers."""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

_engines: dict[str, Engine] = {}
_session_factories: dict[str, sessionmaker[Session]] = {}


def create_db_engine(settings: Settings | None = None, *, url_override: str | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine from application settings."""
    cfg = settings or get_settings()
    target_url = url_override or cfg.sqlalchemy_database_url
    return create_engine(
        target_url,
        pool_pre_ping=True,
        pool_size=cfg.db_pool_size,
        max_overflow=cfg.db_max_overflow,
        pool_timeout=cfg.db_pool_timeout_seconds,
        pool_recycle=cfg.db_pool_recycle_seconds,
        echo=cfg.db_echo,
        connect_args={"connect_timeout": cfg.db_connect_timeout_seconds},
    )


def get_engine(settings: Settings | None = None) -> Engine:
    """Return a cached Engine keyed by effective database URL."""
    cfg = settings or get_settings()
    key = cfg.sqlalchemy_database_url
    if key not in _engines:
        _engines[key] = create_db_engine(cfg)
    return _engines[key]


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return a cached sessionmaker bound to the configured Engine."""
    cfg = settings or get_settings()
    key = cfg.sqlalchemy_database_url
    if key not in _session_factories:
        _session_factories[key] = sessionmaker(
            bind=get_engine(cfg),
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factories[key]


def dispose_engines() -> None:
    """Dispose all cached engines (useful for test teardown or shutdown)."""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
    _session_factories.clear()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding an explicit, short-lived database session."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def transaction_scope(session: Session) -> Iterator[Session]:
    """Run short-lived database work inside an explicit transaction boundary.

    Never hold this transaction open while waiting on an LLM call or external tool.
    """
    if session.in_transaction():
        with session.begin_nested():
            yield session
    else:
        with session.begin():
            yield session
