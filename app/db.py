"""Async SQLAlchemy engine, session management, and Postgres sequence helper.

Design notes:
- Uses `pool_pre_ping=True` so stale connections closed by serverless Postgres (Neon)
  after scale-to-zero are transparently replaced instead of throwing errors.
- Supports SQLite seamlessly for zero-Docker unit tests while using PostgreSQL
  native sequences (`nextval('url_id_seq')`) in Docker Compose and production.
"""

from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import Settings

URL_ID_SEQUENCE = "url_id_seq"


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""


def build_engine(settings: Settings) -> AsyncEngine:
    """Create the async SQLAlchemy engine tailored to the active database dialect."""
    db_url = settings.normalized_database_url
    kwargs: dict[str, Any] = {"echo": False}

    if db_url.startswith("postgresql+asyncpg://"):
        kwargs["pool_pre_ping"] = True
        # Keep pool small so free-tier Postgres (Neon) connection limits aren't exhausted.
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 10
        if settings.database_requires_ssl:
            kwargs["connect_args"] = {"ssl": True}
    else:
        # SQLite needs no TCP pool tuning; disable same-thread restriction just in case.
        kwargs["connect_args"] = {"check_same_thread": False}

    return create_async_engine(db_url, **kwargs)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return an async session factory with `expire_on_commit=False` for safe async reads."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db(engine: AsyncEngine, start_id: int) -> None:
    """Create schema tables and (on PostgreSQL) initialize the Base62 ID sequence.

    Note: In a larger multi-service codebase, Alembic migrations replace `create_all`.
    For a single-service portfolio project, idempotent startup DDL keeps deployment simple.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "postgresql":
            # `start_id` is typed as int from Settings; still cast explicitly for safety.
            safe_start = int(start_id)
            await conn.execute(
                text(
                    f"CREATE SEQUENCE IF NOT EXISTS {URL_ID_SEQUENCE} "
                    f"START WITH {safe_start} INCREMENT BY 1 NO CYCLE"
                )
            )


async def next_url_id(session: AsyncSession, start_id: int) -> int:
    """Fetch the next unique integer ID used to compute a Base62 short code.

    - PostgreSQL: atomic lock-free `nextval('url_id_seq')` (safe across N API replicas).
    - SQLite (offline tests only): `COALESCE(MAX(id), start_id - 1) + 1`.
    """
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        result = await session.execute(text(f"SELECT nextval('{URL_ID_SEQUENCE}')"))
        return int(result.scalar_one())

    result = await session.execute(
        text("SELECT COALESCE(MAX(id), :floor_id) + 1 FROM urls"),
        {"floor_id": start_id - 1},
    )
    return int(result.scalar_one())


async def session_generator(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Yield one request-scoped DB session and roll back automatically on errors."""
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
