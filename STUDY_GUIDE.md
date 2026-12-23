# Complete Study Guide — How This URL Shortener Works (Explained Like a Kid)

> **Why this file exists:** `README.md` is short and clean for GitHub visitors and recruiters.
> **This file (`STUDY_GUIDE.md`) is your private notebook** so you can come back months later and understand *every single file*, *every important line*, *how to run it*, and *how to debug it when something breaks*.

---

## 0. First: What is `sn1p`?

`sn1p` is just a **placeholder project name** — a playful spelling of **"snip"** (cutting a long URL short, replacing `i` with `1` so it looks like a short code).

It's **not** a library, framework, or secret tool. If you want a different name before pushing to GitHub (like `shorty`, `tiny`, `linkly`, or your own brand), it's a quick search-and-replace across `config.py`, `main.py`, `index.html`, `README.md`, `render.yaml`, and `pyproject.toml`.

---

## 1. The Whole Architecture — Explained Like a Post Office

Imagine you run a super busy **post office** with three helpers:

| Real Tech | Kid-Friendly Analogy | Job |
|---|---|---|
| **FastAPI** (`app/`) | **The front-desk clerk** | Talks to visitors, checks their forms, hands back answers. |
| **PostgreSQL** (`urls`, `click_events`) | **The giant permanent filing cabinet** | Remembers *every* short link and *every* click forever, even after a power outage. |
| **Redis** (`url:{code}`, `rl:{ip}:{window}`) | **The clerk's sticky notes on the desk** | Keeps the most popular links right next to the clerk (super fast!) and counts how many slips each person handed in this minute (rate limit). |
| **Base62** (`app/base62.py`) | **A compact numbering stamp** | Turns big ticket numbers (`14776336`) into tiny 5-letter codes (`10000`) using `0-9`, `a-z`, `A-Z`. |
| **BackgroundTask** | **The clerk's side notepad** | After sending you to your destination, the clerk quietly adds `+1` to the click tally so you never have to wait. |

### The Two Things This App Ever Does

```mermaid
flowchart TD
    subgraph WRITE["1. Creating a Short Link (POST /api/v1/urls)"]
        W1["User pastes long URL"] --> W2["Rate Limiter (Redis Lua script)"]
        W2 -->|Too many in 60s| W429["Return 429 Too Many Requests"]
        W2 -->|Allowed| W3["Validator checks http/https, length, alias"]
        W3 -->|Bad input| W422["Return 422 Validation Error"]
        W3 -->|Valid| W4["Postgres gives next unique ticket # -> Base62 code"]
        W4 --> W5["Save row in Postgres (urls table)"]
        W5 --> W6["Put sticky note in Redis (warm cache!)"]
        W6 --> W201["Return 201 Created + short URL"]
    end

    subgraph READ["2. Clicking a Short Link (GET /10000)"]
        R1["Visitor opens /10000"] --> R2{"Check Redis sticky note"}
        R2 -->|Found '__NOT_FOUND__'| R404A["Instant 404 (blocks bot floods)"]
        R2 -->|Found URL (HIT!)| R5["Check if expired"]
        R2 -->|Not on desk (MISS)| R3["Look up B-tree index in Postgres"]
        R3 -->|Not in cabinet| R4["Put '__NOT_FOUND__' note (60s) -> 404"]
        R3 -->|Found| R6["Put sticky note in Redis -> check expiry"]
        R5 -->|Expired| R410["Delete sticky note -> 410 Gone"]
        R6 -->|Expired| R410
        R5 -->|Valid| R7["Queue BackgroundTask: +1 click & log event"]
        R6 -->|Valid| R7
        R7 --> R302["Return 302 Found + X-Cache: HIT/MISS"]
    end
```

### Why `302 Found` instead of `301 Moved Permanently`?
- **`301`:** The browser says *"Cool, permanent! I'll remember this forever and never ask your server again."* Great for speed, **terrible for analytics** — your click counter stays stuck at `1`!
- **`302` + `Cache-Control: no-store`:** The browser asks our server every time. Our click counter stays accurate, **and** Redis makes answering feel almost instant anyway.

---

## 2. How to Run It (Windows PowerShell)

### Option A — Full Real Stack (FastAPI + PostgreSQL + Redis via Docker)
1. Open **Docker Desktop** and wait until the whale icon shows it's running.
2. In PowerShell inside this folder:
   ```powershell
   docker compose up --build
   ```
3. Open in your browser:
   - Web UI: `http://localhost:8000`
   - Interactive API docs (Swagger): `http://localhost:8000/docs`
   - Live health check: `http://localhost:8000/readyz` (should show `"status": "ready", "database": "ok", "cache": "ok"`)
4. Watch Redis cache work live in a second terminal:
   ```powershell
   # Create a link, copy the short_code, then hit it twice:
   curl.exe -i http://localhost:8000/10000
   ```
   Look for the `X-Cache: HIT` header (or `MISS` right after cache eviction)!
5. Run the load test against it:
   ```powershell
   .\.venv\Scripts\python.exe scripts\load_test.py --base-url http://localhost:8000 --requests 200 --concurrency 20
   ```
6. Stop everything:
   ```powershell
   docker compose down
   ```

### Option B — Quick Run Without Docker (Uses Local SQLite File)
Great when you just want to poke at the UI or code without turning on Docker!
```powershell
# 1. Start the server (Redis is offline, so cache/limiter safely "fail open")
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```
- Open `http://localhost:8000`.
- Notice the tiny status dot at the top right says **`db:ok · cache:degraded`** in amber! That *proves* fail-open resilience is working — Redis isn't running, yet creating and clicking links still works from SQLite (`sn1p_dev.db`).
- Run tests & linter anytime:
  ```powershell
  .\.venv\Scripts\ruff.exe check app tests scripts
  .\.venv\Scripts\pytest.exe
  ```

---

## 3. Every File in the Repo (All 42 Files Explained)

### A. The Brain — `app/`

#### 1. `app/__init__.py`
Empty marker file that tells Python: *"The `app/` folder is a package you can import from (like `from app import base62`)."*

#### 2. `app/config.py` — Settings & Cloud URL Fixer
Reads environment variables (like `DATABASE_URL`, `REDIS_URL`, `BASE_URL`) once and checks their types using **Pydantic Settings**.
- **`normalize_async_database_url(raw_url)`**: Free Postgres hosts like Neon give you `postgres://user:pass@host/db?sslmode=require`. Python's async driver (`asyncpg`) wants `postgresql+asyncpg://` *without* `?sslmode=require` — instead it wants `connect_args={"ssl": True}`. This function translates automatically so the **same code** works on Docker, Neon, and SQLite.
- **`strip_trailing_slash`**: Turns `https://site.com/` into `https://site.com` so joining `f"{base_url}/{code}"` never makes `https://site.com//10000`.
- **`base62_start_id = 14_776_336`**: Because `62^4 = 14,776,336`, the very first generated short code is `10000` (5 chars) instead of ugly 1-char codes like `1` or `2`.
- **`get_settings()` with `@lru_cache(maxsize=1)`**: Reads `.env` only once instead of re-reading the disk on every request.

#### 3. `app/logging_config.py` — Structured JSON Logs
Instead of messy text logs, every log line is one clean JSON object containing `timestamp`, `level`, `logger`, `message`, and `request_id`.
- **`ContextVar("request_id")`**: Think of it like a sticky badge pinned to *one* visitor's request. Because FastAPI handles many visitors at the same time (`async`), a normal global variable would mix their IDs up — `ContextVar` keeps every visitor's badge separate!

#### 4. `app/base62.py` — The Compact Numbering Stamp
Converts whole numbers into short URL-safe strings using 62 characters:
`0-9` (10) + `a-z` (26) + `A-Z` (26) = **62 characters**.
- **`encode(number)`**: Just like converting decimal to binary by dividing by 2, we divide by **62** using `divmod(remaining, 62)`!
  - Example: `encode(62)` → `62 ÷ 62 = 1` remainder `0` (`'0'`), then `1 ÷ 62 = 0` remainder `1` (`'1'`). Reverse `['0', '1']` → `"10"`.
  - Example: `encode(14_776_336)` → `"10000"`.
- **`decode(code)`**: Does the exact opposite (`value = value * 62 + digit`), proving it is **bijective** (1-to-1, zero collisions).
- **Interview gotcha:** Raw increasing numbers make codes guessable (`10000`, `10001`, `10002`). In production you'd scramble the integer with a reversible math mixer (Feistel cipher) before calling `encode()`.

#### 5. `app/validators.py` — The Bouncer at the Door
Checks untrusted user input *before* it touches the database or redirects a browser:
- **`ALLOWED_SCHEMES = {"http", "https"}`**: Blocks hackers from shortening `javascript:alert(1)` or `data:` links that could run evil scripts when clicked.
- **`max_length = 2048`**: Stops someone from stuffing a 50 MB essay into our database.
- **No whitespace check**: Catches broken URLs like `https://example.com/a b`.
- **Self-redirect loop guard**: Stops someone from shortening our own URL (`sn1p.onrender.com/abc`) inside itself, preventing infinite loops.
- **`ALIAS_PATTERN` & `RESERVED_ALIASES`**: Ensures custom aliases are 3–32 safe characters and can't hijack real app routes like `/docs`, `/api`, `/healthz`, or `/readyz`.

#### 6. `app/db.py` — Filing Cabinet Connection
Sets up **async SQLAlchemy** (so waiting on Postgres doesn't freeze other users).
- **`pool_pre_ping=True`**: Neon's free Postgres goes to sleep after 5 min idle. `pool_pre_ping` checks *"hey, are you still awake?"* before running a query and silently reconnects if needed.
- **`pool_size=5, max_overflow=10`**: Keeps open DB connections small so we don't blow past free-tier Postgres limits.
- **`init_db()`**: Creates tables (`create_all`) and, on Postgres, creates `CREATE SEQUENCE IF NOT EXISTS url_id_seq START WITH 14776336`.
- **`next_url_id()`**:
  - On Postgres: calls `SELECT nextval('url_id_seq')` — guaranteed atomic even if 100 servers ask at the exact same millisecond!
  - On SQLite (tests/local fallback): `SELECT COALESCE(MAX(id), start_id - 1) + 1 FROM urls`.
- **`session_generator()`**: Gives each HTTP request its own DB session and automatically rolls back changes if an error explodes halfway through.

#### 7. `app/models.py` — Filing Cabinet Drawers (Tables)
Defines the two database tables:
- **`UrlMapping` (`urls` table):**
  - `id` (PK), `short_code` (`UNIQUE` — Postgres auto-builds a B-tree index on UNIQUE columns, so we do *not* add a duplicate index!), `original_url`, `is_custom`, `click_count`, `created_at`, `expires_at`.
- **`ClickEvent` (`click_events` table):**
  - `id` (PK), `short_code` (FK → `urls.short_code` with `ON DELETE CASCADE`, so deleting a link auto-deletes its click logs), `clicked_at`, `referer`, `user_agent` (**no raw IP stored for privacy**).
  - Composite B-tree index `(short_code, clicked_at)` so fetching *"latest 20 clicks for link X"* is super fast.
- **`BigIntPK = Integer().with_variant(BigInteger, "postgresql")`**: Clever compatibility trick — Postgres gets 64-bit `BIGINT`, while SQLite gets `INTEGER` (because SQLite only auto-increments `INTEGER PRIMARY KEY`!).

#### 8. `app/cache.py` — Redis Sticky Notes (Cache-Aside)
Wraps Redis cleanly with three pro patterns:
1. **Cache-aside:** `get(code)` checks Redis first (`url:{code}`). On `MISS`, caller reads Postgres and calls `set_mapping()`.
2. **Dynamic TTL capping:** If a link expires in 30 seconds, we store it in Redis with a 30-second TTL — *not* 1 hour.
3. **Negative caching (`__NOT_FOUND__`):** If someone requests `/garbage123`, we stick `"__NOT_FOUND__"` in Redis for 60 seconds so a bot spamming random codes never overwhelms Postgres.
4. **Fail-open (`try/except RedisError`):** If Redis dies, we log a warning and return `"MISS"` so redirects keep working from Postgres!

#### 9. `app/rate_limiter.py` — Redis Bouncer (Atomic Lua Script)
Prevents one IP from creating 10,000 links per second.
- Why a **Lua script** (`FIXED_WINDOW_LUA`)? Normally you'd run two commands: `INCR` then `EXPIRE`. If your server crashes *between* those two lines, the counter lives forever and permanently locks out that user! Running both inside one Redis Lua script guarantees **both happen together or neither does**.
- Key format: `rl:{client_ip}:{current_minute_bucket}`.
- If Redis is down, it **fails open** (`allowed=True`) so real users aren't locked out during a cache blip.

#### 10. `app/schemas.py` — Form Shapes (Pydantic V2)
Defines the exact JSON going *in* and coming *out* of every API endpoint (which FastAPI also uses to auto-generate `/docs` Swagger!):
- `ShortenRequest` (input)
- `UrlSummaryResponse`, `UrlListResponse`, `ClickEventItem`, `UrlStatsResponse` (outputs)
- `ProblemDetails` — follows the industry standard **RFC 7807** error format (`type`, `title`, `status`, `detail`, `instance`).

#### 11. `app/service.py` — The Playbook (Business Logic)
Keeps HTTP route files tiny and readable by putting all rules here:
- **Custom error classes** (`InvalidInputError` 422, `AliasConflictError` 409, `UrlNotFoundError` 404, `UrlExpiredError` 410).
- **`create_short_url()`**: Validates → allocates Base62 ID (or checks custom alias) → saves to Postgres (unique constraint catches race conditions with `IntegrityError` → `409 Conflict`) → **warms Redis immediately** so the very first click is already a `HIT`!
- **`resolve_short_url()`**: Checks Redis → handles `__NOT_FOUND__` → handles expiry (evicts cache & raises `410`) → on miss, reads Postgres → populates Redis.
- **`record_click_event()`**: Runs in the background! Notice it opens a **brand-new DB session** from `session_factory()` (reusing the request's session inside a background task crashes because FastAPI already closed it!) and uses atomic SQL `click_count = click_count + 1` so two simultaneous clicks never overwrite each other.
- **`list_recent_urls()`**, **`get_url_stats()`**, **`delete_short_url()`** (deletes DB row *and* explicitly deletes the Redis key!).

#### 12. `app/routes/` — The Front-Desk Windows
- **`__init__.py`**: Marks `routes/` as a Python package.
- **`health.py`**:
  - `/healthz` = *"Is the Python app alive?"* (fast, no DB call — used by Render/Kubernetes liveness probe).
  - `/readyz` = *"Are Postgres AND Redis reachable right now?"* (returns `503` only if Postgres is down; returns `200` `"degraded"` if only Redis is down because we fail open!).
- **`urls.py`**: The REST API under `/api/v1/urls`:
  - `POST /api/v1/urls` (rate limit check → shorten → returns `201` + `X-RateLimit-Remaining`).
  - `GET /api/v1/urls` (recent links list).
  - `GET /api/v1/urls/{code}/stats` (total clicks + recent events).
  - `DELETE /api/v1/urls/{code}` (returns `204 No Content`).
  - `_client_ip()` checks `X-Forwarded-For` because cloud hosts (Render) sit behind a reverse proxy.
- **`redirect.py`**: The hot path `GET /{short_code}`:
  - Calls `resolve_short_url()` → queues `record_click_event()` via `BackgroundTasks` → returns `302 Found` with `Cache-Control: no-store` and `X-Cache: HIT|MISS`.

#### 13. `app/main.py` — Wiring Everything Together
The assembly line that creates the FastAPI app:
- **`create_app(settings_override, redis_client_override)`**: Factory pattern so tests can plug in fake Redis and a temp SQLite DB cleanly!
- **`lifespan`**: Runs `init_db()` on startup; cleanly closes DB pool + Redis client on shutdown.
- **Middleware (`observability_and_security_headers`)**: Gives every request a 12-char `X-Request-ID`, times it in milliseconds, adds security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), and logs one JSON line.
- **Exception handler**: Turns any `ShortenerError` into standard RFC 7807 `application/problem+json`.
- **Router order matters!** `/static`, `/`, `/healthz`, `/readyz`, and `/api/v1/urls` are registered **before** `/{short_code}`. If `/{short_code}` were registered first, it would try to look up a link literally named `"healthz"`!

---

### B. The Minimal Web UI — `app/static/`

- **`index.html`**: Clean semantic HTML structure — header + status dot, URL form with optional alias & expiry, result strip, recent links table, inline analytics drawer, OpenAPI link footer.
- **`styles.css`**: Flat Swiss-editorial design (off-white drafting paper `#F6F5F1`, dark ink `#141412`, hairline `1px` borders, vermilion `#C84326` accent dot/hover, monospace short codes). Zero external fonts or frameworks.
- **`app.js`**: Talks directly to `/readyz` and `/api/v1/urls` using `fetch()`.
  - **Security detail:** Uses `textContent` (never `innerHTML` with user data!) so a malicious URL or referer string can never inject HTML/JS (XSS protection).

---

### C. Tests — `tests/`

- **`__init__.py`**: Marks `tests/` as a package.
- **`conftest.py`**: Gives every test a fresh temporary SQLite database and a fresh `FakeRedis` so tests never step on each other.
- **`test_base62.py`**: Checks Base62 math, round-trip encode/decode, invalid inputs, and Neon URL normalization.
- **`test_validators.py`**: Checks valid URLs, XSS schemes (`javascript:`, `data:`), spaces, oversized URLs, self-redirect loops, and reserved aliases.
- **`test_cache_and_limiter.py`**: Includes `FakeRedis` + tests cache HIT/MISS, dynamic TTL cap, negative caching, fail-open when Redis throws `ConnectionError`, and rate-limit `429`.
- **`test_api.py`**: Full end-to-end HTTP tests using `httpx.AsyncClient` — health probes, create → `302` (`HIT`) → evict → `302` (`MISS`) → stats count == 2, alias `409` conflict, invalid URL `422`, expiry `410` + cache eviction, delete `204` + `404`, negative caching, rate limit `429`, list endpoint, and UI static asset serving.

---

### D. DevOps, Deploy, Scripts & Docs

- **`Dockerfile`**: Two-stage slim Python 3.12 build. Stage 1 installs packages; Stage 2 copies only what's needed and runs as unprivileged `appuser` (never `root`). Respects Render's `$PORT` env var.
- **`docker-compose.yml`**: Runs 3 containers locally (`postgres:16-alpine`, `redis:7-alpine`, `api`) with healthchecks so `api` waits until DB and Redis are actually ready. Redis uses `allkeys-lru` eviction policy (auto-evicts least-recently-used links when full).
- **`render.yaml`**: Blueprint for permanent free Render deployment paired with Neon + Upstash.
- **`.dockerignore`**: Keeps `.git`, `.venv`, tests, docs, and `.env` out of the Docker image (smaller + safer).
- **`.gitignore`**: Stops secrets (`.env`), `.venv/`, `__pycache__/`, and local `*.db` files from ever being committed.
- **`.env.example`**: Safe template showing every environment variable with comments (never commit real passwords!).
- **`pyproject.toml`**: Configures `ruff` linter rules and `pytest` async mode.
- **`requirements.txt` / `requirements-dev.txt`**: Pinned runtime vs test/lint dependencies (so Docker stays tiny).
- **`.github/workflows/ci.yml`**: GitHub Actions pipeline that runs `ruff` + `pytest` + Docker build on every push & PR.
- **`.github/pull_request_template.md`**: Corporate PR checklist shown automatically when opening a PR on GitHub.
- **`scripts/load_test.py`**: Async benchmark measuring `req/s`, `p50`/`p95`/`p99` latency, and cache `HIT`/`MISS` ratio, then cleans up its test link.
- **`docs/design.md`**: Formal spec with functional/non-functional requirements and capacity math (how many links fit in 6 Base62 chars, 5-year storage).
- **`docs/adr/001-base62-counter.md`**: Architecture Decision Record — why Base62 + sequence over MD5/Snowflake/KGS.
- **`docs/adr/002-302-vs-301.md`**: ADR — why `302` over `301`.
- **`docs/adr/003-cache-aside-redis.md`**: ADR — why Redis cache-aside + negative caching over DB-only / in-memory LRU.
- **`README.md`**: Clean recruiter-facing overview.
- **`STUDY_GUIDE.md`**: This deep-dive guide!

---

## 4. How to Debug It (Real-World Playbook)

When something goes wrong, start at the **top** of this checklist and move down:

| Symptom | Where to Look First | Exact Check / Fix |
|---|---|---|
| **App won't start at all** | Terminal traceback + `app/config.py` | Usually a typo in `.env` (`DATABASE_URL` or `REDIS_URL`). Compare every key against `.env.example`. |
| **Top-right dot says `db:unavailable` or `/readyz` returns `503`** | `app/routes/health.py`, `app/db.py` | Postgres isn't running or URL is wrong. In Docker run `docker compose ps` and `docker compose logs postgres`. On Neon, check the URL includes `?sslmode=require`. |
| **Top-right dot says `cache:degraded` (amber)** | `app/cache.py`, `docker-compose.yml` | Redis is unreachable (totally normal in local SQLite mode!). In Docker check `docker compose logs redis`. On Upstash make sure `REDIS_URL` starts with `rediss://` (two `s`'s = TLS!). |
| **Click returns `X-Cache: MISS` every time** | `app/cache.py`, `app/routes/redirect.py` | Check logs for `"Redis GET failed"` or `"Redis SET failed"`. If Redis is healthy, confirm you didn't set `CACHE_TTL_SECONDS=0`. |
| **Click count stays `0` after clicking** | `app/service.py` (`record_click_event`) | 1) Confirm response status is `302` (not cached `301`). 2) Search JSON logs for `"Failed to record background click event"`. 3) Refresh UI table (`Refresh` button). |
| **Getting `429 Too Many Requests`** | `app/rate_limiter.py` | You hit `RATE_LIMIT_REQUESTS` (default 30/min). Check `Retry-After` response header or bump the value in `.env`. |
| **Getting `409 Alias Already Exists`** | `app/service.py` (`create_short_url`) | Someone already claimed that `custom_alias`. Pick a new alias or `DELETE /api/v1/urls/{alias}` first. |
| **Getting `410 Short Link Expired`** | `app/service.py` (`_is_expired`) | The link's `expires_at` passed (always compared in UTC). |
| **Getting `422 Validation Error`** | `app/validators.py` | Check the JSON `detail` field — common causes: missing `https://`, reserved alias (`docs`/`api`/`healthz`), or shortening the app's own domain. |
| **Frontend shows error or blank table** | Browser DevTools (`F12` → Network & Console) | Inspect the failing request to `/api/v1/urls`, read its RFC 7807 `detail`, and copy its `X-Request-ID` header to find the exact matching JSON log line in the server terminal! |
| **A test fails** | Output of `pytest` | Run just that one test with `.\.venv\Scripts\pytest.exe tests/test_api.py -k name -s` to see print/log output. |

### Pro Debugging Habit: Trace One Request by ID
1. Every HTTP response comes back with a header like `X-Request-ID: a1b2c3d4e5f6`.
2. In your server logs, search for `a1b2c3d4e5f6` — you'll instantly see the exact method, path, status code, duration in ms, and any warnings/errors from that single request!
