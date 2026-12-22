"""Redis cache-aside layer with negative caching and fail-open resilience.

Why cache-aside?
- Reads check Redis first (`GET url:{code}`). Most URL shorteners are 10:1 to 100:1 read-heavy.
- Cache misses query PostgreSQL and backfill Redis with a bounded TTL.
- Missing keys store a short-TTL sentinel (`__NOT_FOUND__`) so bots spamming random
  codes cannot hammer Postgres (cache penetration protection).
- Every Redis call catches transient failures and fails open to Postgres — Redis
  being temporarily down should slow reads slightly, never take redirects offline.
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

CACHE_KEY_PREFIX = "url:"
NOT_FOUND_SENTINEL = "__NOT_FOUND__"


@dataclass(frozen=True)
class CachedUrl:
    """Minimal payload stored in Redis for fast redirect resolution."""

    original_url: str
    expires_at: datetime | None


CacheLookupResult = CachedUrl | Literal["MISS", "NOT_FOUND"]


def _cache_key(short_code: str) -> str:
    return f"{CACHE_KEY_PREFIX}{short_code}"


class UrlCache:
    """Async Redis wrapper for URL redirect lookups and invalidation."""

    def __init__(
        self,
        client: Redis | None,
        default_ttl_seconds: int = 3600,
        negative_ttl_seconds: int = 60,
    ) -> None:
        self._client = client
        self._default_ttl = default_ttl_seconds
        self._negative_ttl = negative_ttl_seconds

    async def get(self, short_code: str) -> CacheLookupResult:
        """Return cached URL, `NOT_FOUND` sentinel, or `MISS` (also on Redis outage)."""
        if self._client is None:
            return "MISS"

        try:
            raw = await self._client.get(_cache_key(short_code))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis GET failed; falling back to database", extra={"fields": {"short_code": short_code, "error": str(exc)}})
            return "MISS"

        if raw is None:
            return "MISS"
        if raw == NOT_FOUND_SENTINEL:
            return "NOT_FOUND"

        try:
            data = json.loads(raw)
            expires_raw = data.get("expires_at")
            expires_at = datetime.fromisoformat(expires_raw) if expires_raw else None
            return CachedUrl(original_url=str(data["original_url"]), expires_at=expires_at)
        except (ValueError, KeyError, TypeError):
            # Corrupt cache entry — treat as miss so DB refreshes it cleanly.
            return "MISS"

    async def set_mapping(
        self,
        short_code: str,
        original_url: str,
        expires_at: datetime | None,
    ) -> None:
        """Cache a resolved URL mapping, capping TTL to the link's expiration time."""
        if self._client is None:
            return

        ttl = self._default_ttl
        if expires_at is not None:
            exp_utc = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
            remaining = int((exp_utc - datetime.now(UTC)).total_seconds())
            if remaining <= 0:
                # Never cache an already-expired link.
                await self.delete(short_code)
                return
            ttl = min(ttl, remaining)

        payload = json.dumps(
            {
                "original_url": original_url,
                "expires_at": expires_at.isoformat() if expires_at else None,
            }
        )
        try:
            await self._client.set(_cache_key(short_code), payload, ex=ttl)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis SET failed", extra={"fields": {"short_code": short_code, "error": str(exc)}})

    async def set_not_found(self, short_code: str) -> None:
        """Store a short-TTL negative-cache sentinel to dampen random-code 404 floods."""
        if self._client is None:
            return
        try:
            await self._client.set(
                _cache_key(short_code), NOT_FOUND_SENTINEL, ex=self._negative_ttl
            )
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis negative SET failed", extra={"fields": {"short_code": short_code, "error": str(exc)}})

    async def delete(self, short_code: str) -> None:
        """Invalidate a cached mapping (called on delete or observed expiry)."""
        if self._client is None:
            return
        try:
            await self._client.delete(_cache_key(short_code))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis DELETE failed", extra={"fields": {"short_code": short_code, "error": str(exc)}})

    async def ping(self) -> bool:
        """Health check used by `/readyz`."""
        if self._client is None:
            return False
        try:
            return bool(await self._client.ping())
        except (RedisError, OSError, TimeoutError):
            return False
