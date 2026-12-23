# minilink — URL Shortener

A minimal, production-style URL shortener built as a **system design study project** with FastAPI, PostgreSQL, and Redis. Every source file includes short comments explaining *why* each decision was made.

## What is a URL Shortener?

A service that maps a long URL (up to 2048 chars) to a compact, unique code (e.g. `minilink.dev/10000`) and redirects visitors back to the original URL. Reads typically outnumber writes **10:1 to 100:1**, making key generation, caching, and redirect semantics the core design challenges.

## System Design (What We Built)

```mermaid
flowchart LR
    Client["Client / Browser"] -->|POST /api/v1/urls| API["FastAPI (API + Minimal UI)"]
    Client -->|GET /:code| API
    API -->|1. Check rate limit / cache-aside| Redis[("Redis\nCache + Rate Limit")]
    API -->|2. Miss / Write / Sequence ID| Postgres[("PostgreSQL\nurls + click_events")]
    API -->|3. Async BackgroundTask| Postgres
    API -->|302 Found + no-store| Client
```

- **Key generation:** Atomic PostgreSQL sequence (`url_id_seq`, starts at `62^4 = 14,776,336`) → **Base62** (`[0-9a-zA-Z]`). Zero collisions, 5–6 chars for 56.8B links.
- **Hot read path:** **Redis cache-aside** with dynamic TTL, **negative caching** (`__NOT_FOUND__` for 60s against 404 floods), and **fail-open** fallback if Redis goes down.
- **Redirect status:** **`302 Found`** with `Cache-Control: no-store` so browsers keep hitting the server and click analytics stay accurate.
- **Rate limiting:** Atomic **Lua fixed-window** counter in Redis returning `429` + `Retry-After` (RFC 7807 JSON).
- **Analytics:** Async `BackgroundTask` atomically increments `click_count` and appends anonymized `click_events` (composite index on `(short_code, clicked_at)`).
- **Observability:** Structured JSON logs with `X-Request-ID`, `/healthz` (liveness), `/readyz` (DB + cache status), and `X-Cache: HIT|MISS` header.

Deep dives: [docs/design.md](docs/design.md) · [ADR-001 Base62](docs/adr/001-base62-counter.md) · [ADR-002 302 vs 301](docs/adr/002-302-vs-301.md) · [ADR-003 Cache-Aside](docs/adr/003-cache-aside-redis.md)

## Approaches We Didn't Use (and Why)

| Topic | Alternative Considered | Why We Skipped It |
|---|---|---|
| **ID generation** | MD5 / SHA-256 truncation | Birthday-paradox collisions require retry loops on write. |
| **ID generation** | Key Generation Service (KGS) | Extra service + pre-allocated key locking; overkill for single-region deploy. |
| **ID generation** | Snowflake / ULID | Globally unique, but produces longer 11–26 char codes in Base62. |
| **Redirect code** | `301 Moved Permanently` | Browsers cache permanently and bypass our server — breaks analytics and expiry. |
| **Database** | NoSQL (DynamoDB / MongoDB) | Postgres gives ACID unique constraints, native sequences, and free Neon tier. |
| **Caching** | In-process LRU cache | Fast, but drifts across replicas and disappears on every deploy/sleep. |
| **Analytics** | Kafka / SQS worker queue | Great at hyperscale, unnecessary ops overhead for one service (`BackgroundTask` suffices). |
| **Rate limiter** | Sliding-window log (sorted set) | More accurate boundaries, but O(N) memory/commands vs O(1) Lua counter. |
| **Code hiding** | Raw counter vs Feistel/XOR | Kept raw sequence for clarity; add a Feistel permutation before Base62 to hide ID order. |

## Quickstart (Local)

```bash
# Full stack (FastAPI + PostgreSQL 16 + Redis 7)
docker compose up --build
# UI: http://localhost:8000  |  OpenAPI: http://localhost:8000/docs
```

Run tests & linter locally without Docker (uses SQLite + FakeRedis):

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt   # Linux/macOS: source .venv/bin/activate
.venv\Scripts\ruff check app tests scripts
.venv\Scripts\pytest
```

Benchmark redirect latency (with server running):

```bash
python scripts/load_test.py --base-url http://localhost:8000 --requests 200 --concurrency 20
```

## Deploy Free (\$0/month, No Credit Card)

1. **PostgreSQL — [Neon](https://neon.tech):** Create a free project and copy its `postgres://...?sslmode=require` URL. *(Avoid Render's free Postgres—it expires after 30 days.)*
2. **Redis — [Upstash](https://upstash.com):** Create a free Redis DB with TLS enabled and copy its `rediss://...` URL.
3. **API + UI — [Render](https://render.com):** Connect this GitHub repo (uses `render.yaml` + `Dockerfile`). Set `BASE_URL`, `DATABASE_URL`, and `REDIS_URL`. *(Note: Render free web services sleep after 15 min idle, ~15–50s cold start.)*

## API Overview

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/v1/urls` | Shorten a URL (optional `custom_alias`, `expires_at`) |
| `GET` | `/api/v1/urls` | List recent links |
| `GET` | `/api/v1/urls/{code}/stats` | Total clicks + recent anonymized click events |
| `DELETE` | `/api/v1/urls/{code}` | Delete link and invalidate Redis cache |
| `GET` | `/{code}` | `302 Found` redirect (`X-Cache: HIT\|MISS`) |
| `GET` | `/healthz` · `/readyz` | Liveness and dependency readiness probes |

## Known Next Steps (Study Extensions)

- Wrap `url_id_seq` in a reversible Feistel cipher so short codes aren't enumerable.
- Replace startup `create_all` with **Alembic** migrations.
- Batch analytics writes via Redis Streams / Kafka if write volume grows.
