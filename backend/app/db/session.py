"""
SQLAlchemy database engine, session factory, and base class.
Business logic must never import engine/session directly;
use the get_db() dependency instead.
"""
from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import get_settings


def _build_engine():
    settings = get_settings()
    connect_args: dict = {}
    return create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        connect_args=connect_args,
    )


engine = _build_engine()

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)

# Service-level pipeline tests use the same session factory as API routes while
# allowing isolated SQLite sessions. Production continues to use SessionLocal.
_session_factory = SessionLocal


def get_session_factory():
    return _session_factory


def set_session_factory(factory) -> None:
    global _session_factory
    _session_factory = factory


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""
    pass


def get_db():
    """FastAPI dependency that yields a DB session and closes it after use."""
    db = _session_factory()
    try:
        yield db
    finally:
        db.close()


def check_db_connection() -> str:
    """Return 'ok' if DB is reachable, otherwise a short error string."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"
