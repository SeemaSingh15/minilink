"""Pydantic V2 request, response, and RFC 7807 error schemas."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ShortenRequest(BaseModel):
    """Payload accepted by `POST /api/v1/urls`."""

    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(..., min_length=1, max_length=2048, examples=["https://example.com/articles/system-design"])
    custom_alias: str | None = Field(default=None, min_length=3, max_length=32, examples=["sys-design"])
    expires_at: datetime | None = Field(default=None, description="Optional UTC ISO-8601 expiration timestamp.")


class UrlSummaryResponse(BaseModel):
    """Representation of a shortened link returned across create/list/get endpoints."""

    model_config = ConfigDict(from_attributes=True)

    short_code: str
    short_url: str
    original_url: str
    is_custom: bool
    click_count: int
    created_at: datetime
    expires_at: datetime | None


class UrlListResponse(BaseModel):
    """Paginated-style list response for recent links shown in the dashboard."""

    items: list[UrlSummaryResponse]
    total: int


class ClickEventItem(BaseModel):
    """Single anonymized analytics event (no client IP stored)."""

    model_config = ConfigDict(from_attributes=True)

    clicked_at: datetime
    referer: str | None
    user_agent: str | None


class UrlStatsResponse(BaseModel):
    """Aggregated analytics + recent click log for one short code."""

    short_code: str
    short_url: str
    original_url: str
    click_count: int
    created_at: datetime
    expires_at: datetime | None
    recent_clicks: list[ClickEventItem]


class ProblemDetails(BaseModel):
    """RFC 7807 Problem Details envelope for consistent error responses."""

    type: str
    title: str
    status: int
    detail: str
    instance: str | None = None
