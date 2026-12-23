"""Versioned REST API endpoints (`/api/v1/urls`)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import service
from app.cache import UrlCache
from app.config import Settings
from app.db import session_generator
from app.models import UrlMapping
from app.rate_limiter import RateLimiter
from app.schemas import (
    ClickEventItem,
    ProblemDetails,
    ShortenRequest,
    UrlListResponse,
    UrlStatsResponse,
    UrlSummaryResponse,
)

router = APIRouter(prefix="/api/v1/urls", tags=["URLs"])


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_cache_dep(request: Request) -> UrlCache:
    return request.app.state.cache


def get_limiter_dep(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


async def get_db_dep(request: Request):
    async for session in session_generator(request.app.state.session_factory):
        yield session


DbDep = Annotated[AsyncSession, Depends(get_db_dep)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
CacheDep = Annotated[UrlCache, Depends(get_cache_dep)]
LimiterDep = Annotated[RateLimiter, Depends(get_limiter_dep)]


def _to_summary(mapping: UrlMapping, base_url: str) -> UrlSummaryResponse:
    return UrlSummaryResponse(
        short_code=mapping.short_code,
        short_url=f"{base_url}/{mapping.short_code}",
        original_url=mapping.original_url,
        is_custom=mapping.is_custom,
        click_count=mapping.click_count,
        created_at=mapping.created_at,
        expires_at=mapping.expires_at,
    )


def _client_ip(request: Request) -> str:
    """Extract client IP respecting Render/proxy `X-Forwarded-For` header."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post(
    "",
    response_model=UrlSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a shortened URL",
    responses={
        409: {"model": ProblemDetails, "description": "Custom alias already exists"},
        422: {"model": ProblemDetails, "description": "Invalid URL or alias"},
        429: {"model": ProblemDetails, "description": "Rate limit exceeded"},
    },
)
async def shorten_url(
    payload: ShortenRequest,
    request: Request,
    response: Response,
    db: DbDep,
    cache: CacheDep,
    limiter: LimiterDep,
    settings: SettingsDep,
):
    limit_result = await limiter.check(_client_ip(request))
    if not limit_result.allowed:
        problem = ProblemDetails(
            type="https://minilink.dev/errors/rate-limit-exceeded",
            title="Too Many Requests",
            status=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded. Retry in {limit_result.retry_after_seconds} seconds.",
            instance=str(request.url.path),
        )
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content=problem.model_dump(),
            media_type="application/problem+json",
            headers={"Retry-After": str(limit_result.retry_after_seconds)},
        )

    mapping = await service.create_short_url(
        session=db,
        cache=cache,
        settings=settings,
        raw_url=payload.url,
        custom_alias=payload.custom_alias,
        expires_at=payload.expires_at,
    )
    response.headers["X-RateLimit-Remaining"] = str(limit_result.remaining)
    return _to_summary(mapping, settings.base_url)


@router.get("", response_model=UrlListResponse, summary="List recent shortened URLs")
async def list_urls(
    db: DbDep,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UrlListResponse:
    items, total = await service.list_recent_urls(db, limit=limit, offset=offset)
    return UrlListResponse(
        items=[_to_summary(item, settings.base_url) for item in items],
        total=total,
    )


@router.get(
    "/{short_code}/stats",
    response_model=UrlStatsResponse,
    summary="Fetch click analytics for a short URL",
    responses={404: {"model": ProblemDetails}},
)
async def url_stats(
    short_code: str,
    db: DbDep,
    settings: SettingsDep,
    recent_limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> UrlStatsResponse:
    mapping, events = await service.get_url_stats(db, short_code, recent_limit=recent_limit)
    return UrlStatsResponse(
        short_code=mapping.short_code,
        short_url=f"{settings.base_url}/{mapping.short_code}",
        original_url=mapping.original_url,
        click_count=mapping.click_count,
        created_at=mapping.created_at,
        expires_at=mapping.expires_at,
        recent_clicks=[ClickEventItem.model_validate(event) for event in events],
    )


@router.delete(
    "/{short_code}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a short URL and invalidate its cache entry",
    responses={404: {"model": ProblemDetails}},
)
async def delete_url(short_code: str, db: DbDep, cache: CacheDep) -> Response:
    await service.delete_short_url(db, cache, short_code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
