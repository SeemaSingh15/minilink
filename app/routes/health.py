"""Health and readiness probe endpoints.

Kubernetes / Render convention:
- `/healthz` (liveness): lightweight process check; returns 200 if FastAPI is serving.
- `/readyz`  (readiness): verifies live dependencies (PostgreSQL & Redis) and reports
  degraded cache clearly (API stays ready if Postgres is up because cache fails open!).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache import UrlCache

router = APIRouter(tags=["Health"])


def get_cache(request: Request) -> UrlCache:
    return request.app.state.cache


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.session_factory


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness probe (PostgreSQL + Redis)")
async def readyz(
    response: Response,
    cache: Annotated[UrlCache, Depends(get_cache)],
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> dict[str, str]:
    db_ok = False
    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    redis_ok = await cache.ping()

    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        overall = "unavailable"
    elif not redis_ok:
        # Cache fails open, so DB-only operation is degraded, not dead.
        overall = "degraded"
    else:
        overall = "ready"

    return {
        "status": overall,
        "database": "ok" if db_ok else "error",
        "cache": "ok" if redis_ok else "degraded",
    }
