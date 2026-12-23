"""Shared pytest fixtures spinning up an isolated in-memory SQLite DB + FakeRedis."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.db import init_db
from app.main import create_app
from tests.test_cache_and_limiter import FakeRedis


@pytest.fixture
async def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
async def client(tmp_path: Path, fake_redis: FakeRedis) -> AsyncIterator[AsyncClient]:
    """Provide an async HTTPX client wired to a fresh per-test SQLite DB and FakeRedis."""
    db_file = tmp_path / "test_minilink.db"
    settings = Settings(
        base_url="http://testserver",
        database_url=f"sqlite+aiosqlite:///{db_file}",
        rate_limit_requests=5,
        rate_limit_window_seconds=60,
    )
    app = create_app(settings_override=settings, redis_client_override=fake_redis)  # type: ignore[arg-type]
    await init_db(app.state.engine, start_id=settings.base62_start_id)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client

    await app.state.engine.dispose()
