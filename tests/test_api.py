"""End-to-end API tests covering shorten, 302 redirect, cache status, expiry, stats, delete, and 429."""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from tests.test_cache_and_limiter import FakeRedis


async def test_health_and_ready_endpoints(client: AsyncClient) -> None:
    health = await client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    ready = await client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "database": "ok", "cache": "ok"}


async def test_shorten_redirect_and_analytics_flow(client: AsyncClient, fake_redis: FakeRedis) -> None:
    create = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/system-design"},
    )
    assert create.status_code == 201
    body = create.json()
    code = body["short_code"]
    assert len(code) == 5  # starts at 62^4 = 14,776,336 -> "10000"
    assert body["short_url"] == f"http://testserver/{code}"
    assert body["is_custom"] is False

    # First redirect hits warm Redis cache (written on create).
    redir = await client.get(
        f"/{code}",
        follow_redirects=False,
        headers={"Referer": "https://news.ycombinator.com/"},
    )
    assert redir.status_code == 302
    assert redir.headers["location"] == "https://example.com/system-design"
    assert redir.headers["cache-control"] == "no-store"
    assert redir.headers["x-cache"] == "HIT"

    # Evict cache manually to verify DB fallback path returns MISS and repopulates Redis.
    fake_redis.store.pop(f"url:{code}", None)
    redir_miss = await client.get(f"/{code}", follow_redirects=False)
    assert redir_miss.status_code == 302
    assert redir_miss.headers["x-cache"] == "MISS"
    assert f"url:{code}" in fake_redis.store

    # Background tasks have already executed inside ASGITransport.
    stats = await client.get(f"/api/v1/urls/{code}/stats")
    assert stats.status_code == 200
    stats_body = stats.json()
    assert stats_body["click_count"] == 2
    assert stats_body["recent_clicks"][0]["referer"] in {
        "https://news.ycombinator.com/",
        None,
    }


async def test_custom_alias_and_conflict(client: AsyncClient) -> None:
    first = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/one", "custom_alias": "my-demo"},
    )
    assert first.status_code == 201
    assert first.json()["short_code"] == "my-demo"
    assert first.json()["is_custom"] is True

    dup = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/two", "custom_alias": "my-demo"},
    )
    assert dup.status_code == 409
    assert dup.headers["content-type"].startswith("application/problem+json")


async def test_rejects_invalid_url_and_reserved_alias(client: AsyncClient) -> None:
    bad_url = await client.post("/api/v1/urls", json={"url": "javascript:alert(1)"})
    assert bad_url.status_code == 422

    reserved = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com", "custom_alias": "docs"},
    )
    assert reserved.status_code == 422


async def test_expired_link_returns_410_and_evicts_cache(
    client: AsyncClient, fake_redis: FakeRedis
) -> None:
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    reject_past = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/past", "expires_at": past},
    )
    assert reject_past.status_code == 422

    # Create a valid link, then simulate expiry inside Redis cache to assert 410 + eviction.
    soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    created = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/soon", "custom_alias": "temp-link", "expires_at": soon},
    )
    assert created.status_code == 201

    import json

    fake_redis.store["url:temp-link"] = json.dumps(
        {
            "original_url": "https://example.com/soon",
            "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
        }
    )
    expired = await client.get("/temp-link", follow_redirects=False)
    assert expired.status_code == 410
    assert expired.headers["content-type"].startswith("application/problem+json")
    assert "url:temp-link" not in fake_redis.store


async def test_delete_url_evicts_cache_and_returns_404(
    client: AsyncClient, fake_redis: FakeRedis
) -> None:
    created = await client.post(
        "/api/v1/urls",
        json={"url": "https://example.com/bye", "custom_alias": "bye-link"},
    )
    assert created.status_code == 201
    assert "url:bye-link" in fake_redis.store

    assert (await client.delete("/api/v1/urls/bye-link")).status_code == 204
    assert "url:bye-link" not in fake_redis.store
    missing = await client.get("/bye-link", follow_redirects=False)
    assert missing.status_code == 404


async def test_negative_caching_for_unknown_code(client: AsyncClient, fake_redis: FakeRedis) -> None:
    first = await client.get("/does-not-exist", follow_redirects=False)
    assert first.status_code == 404
    assert fake_redis.store["url:does-not-exist"] == "__NOT_FOUND__"

    second = await client.get("/does-not-exist", follow_redirects=False)
    assert second.status_code == 404


async def test_rate_limiting_returns_429_with_retry_after(client: AsyncClient) -> None:
    for i in range(5):
        resp = await client.post("/api/v1/urls", json={"url": f"https://example.com/{i}"})
        assert resp.status_code == 201

    blocked = await client.post("/api/v1/urls", json={"url": "https://example.com/blocked"})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert blocked.headers["content-type"].startswith("application/problem+json")


async def test_list_urls_endpoint(client: AsyncClient) -> None:
    await client.post("/api/v1/urls", json={"url": "https://example.com/a"})
    await client.post("/api/v1/urls", json={"url": "https://example.com/b"})

    resp = await client.get("/api/v1/urls?limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["items"]) == 2


async def test_serves_minimal_ui_assets(client: AsyncClient) -> None:
    index = await client.get("/")
    assert index.status_code == 200
    assert "minilink" in index.text
    assert (await client.get("/static/styles.css")).status_code == 200
    assert (await client.get("/static/app.js")).status_code == 200
