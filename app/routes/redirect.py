"""Hot redirect route (`GET /{short_code}`).

Kept deliberately minimal and registered LAST so API/health/static routes match first.
Returns HTTP `302 Found` with `Cache-Control: no-store` (see docs/adr/002-302-vs-301.md)
so returning browsers keep hitting our server and click analytics stay accurate.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import service
from app.cache import UrlCache
from app.db import session_generator

router = APIRouter(tags=["Redirect"])


def get_cache_dep(request: Request) -> UrlCache:
    return request.app.state.cache


async def get_db_dep(request: Request):
    async for session in session_generator(request.app.state.session_factory):
        yield session


@router.get(
    "/{short_code}",
    status_code=status.HTTP_302_FOUND,
    summary="Redirect a short code to its destination URL",
    responses={
        302: {"description": "Temporary redirect to original URL"},
        404: {"description": "Short code not found"},
        410: {"description": "Short code has expired"},
    },
)
async def redirect_short_url(
    short_code: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db_dep)],
    cache: Annotated[UrlCache, Depends(get_cache_dep)],
) -> RedirectResponse:
    result = await service.resolve_short_url(session=db, cache=cache, short_code=short_code)

    # Record click analytics asynchronously so the redirect finishes with minimal latency.
    background_tasks.add_task(
        service.record_click_event,
        request.app.state.session_factory,
        short_code,
        request.headers.get("referer"),
        request.headers.get("user-agent"),
    )

    return RedirectResponse(
        url=result.original_url,
        status_code=status.HTTP_302_FOUND,
        headers={
            # Ensures browsers don't skip our server on repeat clicks (preserves analytics).
            "Cache-Control": "no-store",
            # Useful for study/demos: run `curl -i` to watch MISS turn into HIT!
            "X-Cache": result.cache_status,
        },
    )
