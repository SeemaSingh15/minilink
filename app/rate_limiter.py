"""Redis fixed-window rate limiter using an atomic Lua script.

Why Lua?
- Running `INCR` and conditional `EXPIRE` inside a single Redis script guarantees
  atomicity: even if our API pod crashes mid-request, the counter never gets stuck
  without a TTL permanently blocking a client IP.

Trade-off vs sliding window / token bucket:
- Fixed window uses O(1) memory (one integer per IP) and one Redis round-trip.
- Downside: up to 2x burst across a window boundary — acceptable for link-creation
  abuse protection while staying simple and cheap on Upstash's free command quota.
"""

import logging
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# Atomic fixed-window counter: increments key, sets expiry on first hit, returns [count, ttl].
FIXED_WINDOW_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of a single rate-limit check."""

    allowed: bool
    remaining: int
    retry_after_seconds: int


class RateLimiter:
    """Per-client fixed-window limiter backed by Redis (fails open on outage)."""

    def __init__(self, client: Redis | None, limit: int = 30, window_seconds: int = 60) -> None:
        self._client = client
        self._limit = limit
        self._window_seconds = window_seconds

    async def check(self, client_key: str) -> RateLimitResult:
        """Check whether `client_key` may perform a write in the current time window."""
        if self._client is None:
            return RateLimitResult(allowed=True, remaining=self._limit, retry_after_seconds=0)

        window_bucket = int(time.time()) // self._window_seconds
        redis_key = f"rl:{client_key}:{window_bucket}"

        try:
            raw = await self._client.eval(
                FIXED_WINDOW_LUA,
                1,
                redis_key,
                str(self._window_seconds),
            )
            current_count = int(raw[0])
            ttl = max(int(raw[1]), 1)
        except (RedisError, OSError, TimeoutError) as exc:
            # Fail open: prefer availability over strict throttling if Redis blips.
            logger.warning(
                "Redis rate limiter failed; failing open",
                extra={"fields": {"error": str(exc)}},
            )
            return RateLimitResult(allowed=True, remaining=self._limit, retry_after_seconds=0)

        allowed = current_count <= self._limit
        remaining = max(self._limit - current_count, 0)
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=0 if allowed else ttl,
        )
