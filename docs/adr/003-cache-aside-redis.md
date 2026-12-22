# ADR-003: Redis Cache-Aside with Negative Caching

## Status
Accepted

## Context
URL shorteners are heavily read-skewed (often 100:1 reads to writes) and vulnerable to repeated lookups of nonexistent codes (cache penetration).

## Decision
Use Redis with **cache-aside** on reads, explicit invalidation on deletes, a short-TTL sentinel value (`__NOT_FOUND__`, 60s) for missing codes, and fail-open degradation if Redis is unreachable.

## Alternatives Considered
- **No cache (DB only):** Simplest, but Postgres becomes the bottleneck under read spikes and free-tier Neon compute hours drain faster.
- **Strict write-through only:** Guarantees newly written keys are cached, but doesn't handle eviction or missing-key penetration without read-side fallback anyway.
- **In-process LRU cache:** Fast, zero network hop, **but** diverges across multiple replicas and resets on every deploy/sleep.

## Consequences
- **Positive:** Sub-millisecond cache hits, protects Postgres from 404 floods, works across multiple stateless API workers.
- **Negative:** Brief window of eventual consistency if a row is modified out-of-band outside the API; mitigated by bounded TTL (`CACHE_TTL_SECONDS`).
