"""SQLAlchemy ORM models for URL mappings and click analytics events.

Indexing decisions (PostgreSQL):
- `urls.short_code` has a UNIQUE constraint, which automatically creates a B-tree index.
  We do NOT add a duplicate `index=True` to avoid wasted write overhead and disk space.
- `click_events` has a composite B-tree index on `(short_code, clicked_at DESC)` so
  fetching the most recent clicks for a short link is a fast index scan with no sort step.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# SQLite only auto-increments `INTEGER PRIMARY KEY`, not `BIGINT PRIMARY KEY`.
# Using `with_variant` gives us 64-bit BIGINT in Postgres and working autoincrement in SQLite.
BigIntPK = Integer().with_variant(BigInteger, "postgresql")


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class UrlMapping(Base):
    """Stores one shortened URL and its denormalized total click count."""

    __tablename__ = "urls"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    short_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    click_count: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ClickEvent(Base):
    """Append-only analytics event recorded asynchronously after each 302 redirect.

    Privacy note: we intentionally do NOT store raw client IP addresses.
    """

    __tablename__ = "click_events"
    __table_args__ = (
        Index("ix_click_events_code_clicked_at", "short_code", "clicked_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    short_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("urls.short_code", ondelete="CASCADE"),
        nullable=False,
    )
    clicked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    referer: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
