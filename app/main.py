"""FastAPI application factory, lifecycle wiring, middleware, and RFC 7807 handlers."""

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from app.cache import UrlCache
from app.config import Settings, get_settings
from app.db import build_engine, build_session_factory, init_db
from app.logging_config import configure_logging, request_id_var
from app.rate_limiter import RateLimiter
from app.routes import health, redirect, urls
from app.schemas import ProblemDetails
from app.service import ShortenerError

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


def create_app(
    settings_override: Settings | None = None,
    redis_client_override: Redis | None = None,
) -> FastAPI:
    """Build and configure a FastAPI instance (supports clean overrides in tests)."""
    settings = settings_override or get_settings()
    configure_logging(settings.log_level)

    engine = build_engine(settings)
    session_factory = build_session_factory(engine)

    # Use injected stub in tests; otherwise connect to REDIS_URL (works with `redis://` and Upstash `rediss://`).
    owns_redis = redis_client_override is None
    redis_client: Redis | None = redis_client_override
    if redis_client is None:
        redis_client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await init_db(engine, start_id=settings.base62_start_id)
        logger.info("Application started", extra={"fields": {"env": settings.app_env}})
        yield
        await engine.dispose()
        if owns_redis and redis_client is not None:
            await redis_client.aclose()
        logger.info("Application stopped")

    app = FastAPI(
        title="minilink — URL Shortener API",
        version="1.0.0",
        description="System design URL shortener built with FastAPI, PostgreSQL, and Redis.",
        lifespan=lifespan,
    )

    # Attach shared singletons on app.state for explicit, testable dependency injection.
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.cache = UrlCache(
        redis_client,
        default_ttl_seconds=settings.cache_ttl_seconds,
        negative_ttl_seconds=settings.negative_cache_ttl_seconds,
    )
    app.state.rate_limiter = RateLimiter(
        redis_client,
        limit=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )

    @app.middleware("http")
    async def observability_and_security_headers(request: Request, call_next):
        """Attach correlation ID, measure latency, and set baseline security headers."""
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        token = request_id_var.set(req_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            request_id_var.reset(token)

        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer-when-downgrade"

        if not request.url.path.startswith("/static"):
            logger.info(
                "HTTP request",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                        "request_id": req_id,
                    }
                },
            )
        return response

    @app.exception_handler(ShortenerError)
    async def handle_shortener_error(request: Request, exc: ShortenerError) -> JSONResponse:
        problem = ProblemDetails(
            type=exc.error_type,
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            instance=str(request.url.path),
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=problem.model_dump(),
            media_type="application/problem+json",
        )

    # Serve the minimal Swiss-editorial UI directly from the same service (single free Render deploy).
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_ui() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    # Registration order matters: specific routes MUST precede the `/{short_code}` catch-all.
    app.include_router(health.router)
    app.include_router(urls.router)
    app.include_router(redirect.router)

    return app


app = create_app()
