"""Core business logic coordinating DB, Base62 encoding, cache-aside, and analytics.

Why a dedicated service layer?
- Keeps FastAPI route handlers thin (HTTP parsing + status codes only).
- Makes transaction boundaries, cache invalidation, and error types explicit.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import base62
from app.cache import CachedUrl, UrlCache
from app.config import Settings
from app.db import next_url_id
from app.models import ClickEvent, UrlMapping
from app.validators import validate_custom_alias, validate_destination_url

logger = logging.getLogger(__name__)


class ShortenerError(Exception):
    """Base domain error mapped to RFC 7807 HTTP responses by route/exception handlers."""

    status_code: int = 400
    error_type: str = "https://minilink.dev/errors/bad-request"
    title: str = "Bad Request"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class InvalidInputError(ShortenerError):
    status_code = 422
    error_type = "https://minilink.dev/errors/validation-error"
    title = "Validation Error"


class AliasConflictError(ShortenerError):
    status_code = 409
    error_type = "https://minilink.dev/errors/alias-conflict"
    title = "Alias Already Exists"


class UrlNotFoundError(ShortenerError):
    status_code = 404
    error_type = "https://minilink.dev/errors/not-found"
    title = "Short Link Not Found"


class UrlExpiredError(ShortenerError):
    status_code = 410
    error_type = "https://minilink.dev/errors/link-expired"
    title = "Short Link Expired"


@dataclass(frozen=True)
class ResolveResult:
    """Outcome of resolving a short code for the hot redirect path."""

    original_url: str
    cache_status: str  # "HIT" | "MISS" (exposed via X-Cache header for demos/debugging!)


def _to_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive datetimes (e.g., returned by SQLite) to timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_expired(expires_at: datetime | None) -> bool:
    exp = _to_utc(expires_at)
    return exp is not None and exp <= datetime.now(UTC)


async def create_short_url(
    session: AsyncSession,
    cache: UrlCache,
    settings: Settings,
    raw_url: str,
    custom_alias: str | None = None,
    expires_at: datetime | None = None,
) -> UrlMapping:
    """Validate inputs, generate or verify short code, persist in DB, and warm cache."""
    try:
        clean_url = validate_destination_url(
            raw_url,
            max_length=settings.max_url_length,
            base_url=settings.base_url,
        )
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc

    exp_utc = _to_utc(expires_at)
    if exp_utc is not None and exp_utc <= datetime.now(UTC):
        raise InvalidInputError("Expiration timestamp must be in the future.")

    is_custom = custom_alias is not None and custom_alias.strip() != ""
    if is_custom:
        try:
            short_code = validate_custom_alias(custom_alias or "")
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc
        # Allocate a normal PK row without touching the Base62 code.
        mapping = UrlMapping(
            short_code=short_code,
            original_url=clean_url,
            is_custom=True,
            expires_at=exp_utc,
        )
    else:
        # Collision-free sequence -> Base62 code (see docs/adr/001-base62-counter.md).
        generated_id = await next_url_id(session, settings.base62_start_id)
        short_code = base62.encode(generated_id)
        mapping = UrlMapping(
            id=generated_id,
            short_code=short_code,
            original_url=clean_url,
            is_custom=False,
            expires_at=exp_utc,
        )

    session.add(mapping)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AliasConflictError(f"Short code '{short_code}' is already taken.") from exc

    await session.refresh(mapping)

    # Warm Redis immediately so the very first click is already a cache HIT.
    await cache.set_mapping(mapping.short_code, mapping.original_url, mapping.expires_at)
    return mapping


async def resolve_short_url(
    session: AsyncSession,
    cache: UrlCache,
    short_code: str,
) -> ResolveResult:
    """Resolve `short_code` using Redis cache-aside with negative caching and expiry checks."""
    cached = await cache.get(short_code)

    if cached == "NOT_FOUND":
        raise UrlNotFoundError(f"No URL found for code '{short_code}'.")

    if isinstance(cached, CachedUrl):
        if _is_expired(cached.expires_at):
            await cache.delete(short_code)
            raise UrlExpiredError(f"Short link '{short_code}' has expired.")
        return ResolveResult(original_url=cached.original_url, cache_status="HIT")

    # Cache miss (or Redis temporarily offline) -> single indexed DB lookup.
    stmt = select(UrlMapping).where(UrlMapping.short_code == short_code)
    result = await session.execute(stmt)
    mapping = result.scalar_one_or_none()

    if mapping is None:
        # Negative cache prevents random-code 404 floods from hammering Postgres.
        await cache.set_not_found(short_code)
        raise UrlNotFoundError(f"No URL found for code '{short_code}'.")

    if _is_expired(mapping.expires_at):
        await cache.delete(short_code)
        raise UrlExpiredError(f"Short link '{short_code}' has expired.")

    await cache.set_mapping(mapping.short_code, mapping.original_url, mapping.expires_at)
    return ResolveResult(original_url=mapping.original_url, cache_status="MISS")


async def record_click_event(
    session_factory: async_sessionmaker[AsyncSession],
    short_code: str,
    referer: str | None,
    user_agent: str | None,
) -> None:
    """Increment total clicks and append an analytics row in a fresh background session.

    Important FastAPI rule: NEVER reuse the request-scoped DB session inside a
    `BackgroundTask` because it closes as soon as the response finishes streaming.
    """
    try:
        async with session_factory() as session:
            # Atomic SQL increment avoids lost updates under concurrent redirects.
            await session.execute(
                update(UrlMapping)
                .where(UrlMapping.short_code == short_code)
                .values(click_count=UrlMapping.click_count + 1)
            )
            session.add(
                ClickEvent(
                    short_code=short_code,
                    referer=referer[:500] if referer else None,
                    user_agent=user_agent[:255] if user_agent else None,
                )
            )
            await session.commit()
    except Exception:
        # Analytics must never crash the process or retroactively affect a completed redirect.
        logger.exception("Failed to record background click event", extra={"fields": {"short_code": short_code}})


async def list_recent_urls(
    session: AsyncSession,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[UrlMapping], int]:
    """Return newest URL mappings alongside total count for the dashboard table."""
    total_result = await session.execute(select(func.count()).select_from(UrlMapping))
    total = int(total_result.scalar_one())

    items_result = await session.execute(
        select(UrlMapping)
        .order_by(UrlMapping.created_at.desc(), UrlMapping.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(items_result.scalars().all()), total


async def get_url_stats(
    session: AsyncSession,
    short_code: str,
    recent_limit: int = 20,
) -> tuple[UrlMapping, list[ClickEvent]]:
    """Return URL metadata plus its latest click events (uses composite index)."""
    mapping_result = await session.execute(
        select(UrlMapping).where(UrlMapping.short_code == short_code)
    )
    mapping = mapping_result.scalar_one_or_none()
    if mapping is None:
        raise UrlNotFoundError(f"No URL found for code '{short_code}'.")

    events_result = await session.execute(
        select(ClickEvent)
        .where(ClickEvent.short_code == short_code)
        .order_by(ClickEvent.clicked_at.desc(), ClickEvent.id.desc())
        .limit(recent_limit)
    )
    return mapping, list(events_result.scalars().all())


async def delete_short_url(
    session: AsyncSession,
    cache: UrlCache,
    short_code: str,
) -> None:
    """Delete a URL mapping from Postgres (cascading click events) and evict from Redis."""
    result = await session.execute(select(UrlMapping).where(UrlMapping.short_code == short_code))
    mapping = result.scalar_one_or_none()
    if mapping is None:
        raise UrlNotFoundError(f"No URL found for code '{short_code}'.")

    await session.delete(mapping)
    await session.commit()
    # Explicit invalidation keeps redirects from serving a deleted link until TTL expires.
    await cache.delete(short_code)
