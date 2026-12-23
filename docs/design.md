# System Design Specification — minilink URL Shortener

## 1. Requirements

### Functional
- Shorten any valid `http://` or `https://` URL into a short Base62 code.
- Support optional custom alias (`3–32` chars, `[a-zA-Z0-9_-]`) and optional expiration timestamp.
- Redirect `GET /{short_code}` to the original URL with HTTP `302 Found`.
- Expose click analytics (`GET /api/v1/urls/{short_code}/stats`), recent links (`GET /api/v1/urls`), and deletion (`DELETE /api/v1/urls/{short_code}`).
- Return RFC 7807 `application/problem+json` error payloads.
- Serve a minimal Swiss-editorial web UI from the same FastAPI process.

### Non-Functional
- **Read-heavy optimization:** Typical URL shorteners see ~10:1 to 100:1 reads vs writes. Hot redirects hit Redis first.
- **Availability over strict analytics consistency:** If Redis fails, the service fails open to PostgreSQL. If click-tracking fails in the background, the user still gets redirected.
- **Zero-cost cloud deployment:** Runs as a single Docker service on Render backed by Neon (Postgres) and Upstash (Redis).

## 2. Capacity Estimation (Back-of-the-Envelope)

Assume a mid-scale target of **100M new URLs/month** (~40 writes/s) and **10B redirects/month** (~4,000 reads/s, 100:1 read:write):
- **Storage (5 years):** `100M * 12 * 5 = 6B` URLs. At ~500 bytes/row (short code, URL, timestamps, metadata) ≈ **3 TB**.
- **Short-code length:** Base62 (`[0-9a-zA-Z]`) gives:
  - 5 chars: `62^5 = 916M` URLs
  - 6 chars: `62^6 = 56.8B` URLs (plenty for 5+ years of 100M/mo)
  - 7 chars: `62^7 = 3.5T` URLs
- **Hot cache (80/20 rule):** Caching the top 20% of daily links (~3.3M daily active reads × 20% × 500 bytes) fits comfortably in a few hundred MB of Redis RAM.

## 3. Data Model

### `urls`
| Column | Type | Notes |
|---|---|---|
| `id` | `BIGINT` PK | Assigned from `url_id_seq` (starts at `14776336` = `62^4`) |
| `short_code` | `VARCHAR(32)` UNIQUE | Auto-indexed (B-tree) for O(log n) lookup |
| `original_url` | `TEXT` | Validated `http`/`https`, max 2048 chars |
| `is_custom` | `BOOLEAN` | True when user provided `custom_alias` |
| `click_count` | `BIGINT` | Denormalized counter updated atomically in background |
| `created_at` | `TIMESTAMPTZ` | Creation timestamp (UTC) |
| `expires_at` | `TIMESTAMPTZ` NULL | Optional expiration timestamp (UTC) |

### `click_events`
| Column | Type | Notes |
|---|---|---|
| `id` | `BIGINT` PK | Auto-increment event ID |
| `short_code` | `VARCHAR(32)` FK | References `urls.short_code` (`ON DELETE CASCADE`) |
| `clicked_at` | `TIMESTAMPTZ` | Event timestamp (UTC) |
| `referer` | `TEXT` NULL | Truncated HTTP `Referer` header |
| `user_agent` | `VARCHAR(255)` NULL | Truncated HTTP `User-Agent` header |

Composite B-tree index: `(short_code, clicked_at DESC)` to serve recent-click lookups without sorting.

## 4. Request Flows

### Write path (`POST /api/v1/urls`)
1. Rate limiter executes atomic Lua fixed-window check in Redis (`rl:{ip}:{window}`).
2. Pydantic + custom validators enforce scheme allowlist, max length, self-redirect guard, and reserved alias blocklist.
3. If no custom alias: fetch next value from Postgres sequence `url_id_seq` and encode with Base62.
4. Persist row in `urls` (unique constraint rejects colliding custom aliases with `409 Conflict`).
5. Warm Redis cache key `url:{short_code}` (optional write-through on creation saves the first read miss).

### Read path (`GET /{short_code}`)
1. Check Redis key `url:{short_code}`.
   - If sentinel `__NOT_FOUND__`: immediately return `404` (stops cache penetration).
   - If cached JSON: check expiration; if expired, evict key and return `410 Gone`.
2. On cache miss: query Postgres by `short_code` (B-tree index lookup).
   - If missing: write `__NOT_FOUND__` sentinel to Redis with short TTL (60s) and return `404`.
   - If expired: return `410 Gone`.
   - Otherwise: populate Redis with TTL `min(CACHE_TTL_SECONDS, seconds_until_expiry)`.
3. Schedule FastAPI `BackgroundTask` to increment `click_count` and record `click_events`.
4. Return `302 Found` with `Location: {original_url}` and `Cache-Control: no-store`.

## 5. Failure Modes & Mitigations
- **Redis outage:** Both cache and rate limiter catch `RedisError`, log a warning, and fail open so redirects continue serving from Postgres.
- **Cache penetration (random 404 floods):** Negative caching stores `__NOT_FOUND__` for 60s.
- **Background task crash:** Redirect response is already flushed; errors are logged without failing the user request.
- **Cold starts on free hosting:** `/healthz` stays lightweight for platform liveness probes; `/readyz` explicitly reports Postgres and Redis connectivity.
