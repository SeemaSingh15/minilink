"""Application configuration loaded from environment variables.

Why Pydantic Settings?
- Fails fast at startup if an env var has the wrong type (instead of crashing mid-request).
- Centralizes defaults in one place so no magic numbers are scattered across modules.
- Normalizes cloud-provider Postgres URLs (e.g., Neon's `postgres://...`) for async SQLAlchemy.
"""

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_async_database_url(raw_url: str) -> tuple[str, bool]:
    """Convert standard Postgres URLs to `postgresql+asyncpg://` and detect SSL.

    Neon / Render / Heroku often hand out `postgres://...?sslmode=require`, whereas
    `asyncpg` expects `postgresql+asyncpg://` and uses `connect_args={"ssl": ...}`
    instead of the libpq `sslmode` query parameter.
    """
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    # Leave SQLite URLs (used in offline tests) completely untouched.
    if not url.startswith("postgresql+asyncpg://"):
        return url, False

    parts = urlsplit(url)
    query_params = dict(parse_qsl(parts.query, keep_blank_values=True))
    sslmode = query_params.pop("sslmode", "").lower()
    use_ssl = sslmode in {"require", "verify-ca", "verify-full"}

    # asyncpg rejects unknown libpq params like `sslmode` and `channel_binding`.
    query_params.pop("channel_binding", None)
    clean_query = urlencode(query_params)
    normalized = urlunsplit((parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment))
    return normalized, use_ssl


class Settings(BaseSettings):
    """Typed runtime configuration sourced from `.env` or process environment."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "minilink"
    app_env: str = "development"
    base_url: str = "http://localhost:8000"
    log_level: str = "INFO"

    database_url: str = "sqlite+aiosqlite:///./minilink_dev.db"
    redis_url: str = "redis://localhost:6379/0"

    # Redis cache-aside TTLs (seconds)
    cache_ttl_seconds: int = 3600
    negative_cache_ttl_seconds: int = 60

    # Fixed-window rate limit for POST /api/v1/urls
    rate_limit_requests: int = 30
    rate_limit_window_seconds: int = 60

    # Starting Postgres sequence value: 62^4 = 14,776,336 ensures 5-char codes from link #1.
    base62_start_id: int = 14_776_336

    # Guardrail for abuse prevention & database index efficiency
    max_url_length: int = 2048

    @field_validator("base_url")
    @classmethod
    def strip_trailing_slash(cls, value: str) -> str:
        """Keep BASE_URL normalized so `f'{base_url}/{code}'` never produces double slashes."""
        return value.rstrip("/")

    @property
    def normalized_database_url(self) -> str:
        url, _ = normalize_async_database_url(self.database_url)
        return url

    @property
    def database_requires_ssl(self) -> bool:
        _, use_ssl = normalize_async_database_url(self.database_url)
        return use_ssl


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings singleton (clear with `get_settings.cache_clear()` in tests)."""
    return Settings()
