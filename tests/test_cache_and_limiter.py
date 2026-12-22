"""Unit tests for Redis cache-aside, negative caching, fail-open, and rate limiting."""

from datetime import UTC, datetime, timedelta

from redis.exceptions import ConnectionError as RedisConnectionError

from app.cache import NOT_FOUND_SENTINEL, CachedUrl, UrlCache
from app.rate_limiter import RateLimiter


class FakeRedis:
    """Minimal in-memory async Redis stub for fast, deterministic unit tests."""

    def __init__(self, fail: bool = False) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail = fail

    def _maybe_fail(self) -> None:
        if self.fail:
            raise RedisConnectionError("redis unavailable")

    async def get(self, key: str) -> str | None:
        self._maybe_fail()
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self._maybe_fail()
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def delete(self, key: str) -> int:
        self._maybe_fail()
        self.ttls.pop(key, None)
        return 1 if self.store.pop(key, None) is not None else 0

    async def ping(self) -> bool:
        self._maybe_fail()
        return True

    async def eval(self, _script: str, _numkeys: int, key: str, window_seconds: str) -> list[int]:
        self._maybe_fail()
        count = int(self.store.get(key, "0")) + 1
        self.store[key] = str(count)
        if count == 1:
            self.ttls[key] = int(window_seconds)
        return [count, self.ttls.get(key, int(window_seconds))]


async def test_cache_miss_set_hit_and_delete() -> None:
    fake = FakeRedis()
    cache = UrlCache(fake, default_ttl_seconds=600, negative_ttl_seconds=30)

    assert await cache.get("abc12") == "MISS"

    expires = datetime.now(UTC) + timedelta(minutes=2)
    await cache.set_mapping("abc12", "https://example.com", expires)
    hit = await cache.get("abc12")
    assert isinstance(hit, CachedUrl)
    assert hit.original_url == "https://example.com"
    # TTL must be capped to the link's remaining lifetime (<= 120s), not 600s.
    assert 0 < fake.ttls["url:abc12"] <= 120

    await cache.delete("abc12")
    assert await cache.get("abc12") == "MISS"


async def test_negative_caching_sentinel() -> None:
    fake = FakeRedis()
    cache = UrlCache(fake, negative_ttl_seconds=45)

    await cache.set_not_found("missing")
    assert fake.store["url:missing"] == NOT_FOUND_SENTINEL
    assert fake.ttls["url:missing"] == 45
    assert await cache.get("missing") == "NOT_FOUND"


async def test_cache_fails_open_when_redis_is_down() -> None:
    cache = UrlCache(FakeRedis(fail=True))
    assert await cache.get("abc12") == "MISS"
    await cache.set_mapping("abc12", "https://example.com", None)
    await cache.set_not_found("abc12")
    await cache.delete("abc12")
    assert await cache.ping() is False


async def test_rate_limiter_enforces_limit_and_fails_open() -> None:
    limiter = RateLimiter(FakeRedis(), limit=2, window_seconds=60)
    first = await limiter.check("1.2.3.4")
    second = await limiter.check("1.2.3.4")
    third = await limiter.check("1.2.3.4")

    assert first.allowed is True and first.remaining == 1
    assert second.allowed is True and second.remaining == 0
    assert third.allowed is False and third.retry_after_seconds > 0

    down_limiter = RateLimiter(FakeRedis(fail=True), limit=1, window_seconds=60)
    assert (await down_limiter.check("1.2.3.4")).allowed is True
