"""Input boundary validators for URLs and custom aliases.

Security principle:
Validate strictly at the API boundary so bad schemes (`javascript:`, `data:`),
oversized payloads, path-shadowing aliases (`/docs`, `/api`), and redirect loops
never reach storage or browsers.
"""

import re
from urllib.parse import urlsplit

# Only allow web navigation schemes — prevents XSS via `javascript:` or `data:` redirects.
ALLOWED_SCHEMES = frozenset({"http", "https"})

# Custom alias format: 3-32 URL-safe characters (allows hyphens/underscores unlike Base62).
ALIAS_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{3,32}$")

# Routes owned by the application itself — users cannot claim them as short codes.
RESERVED_ALIASES = frozenset(
    {
        "api",
        "docs",
        "redoc",
        "openapi.json",
        "healthz",
        "readyz",
        "static",
        "admin",
        "favicon.ico",
    }
)


def validate_destination_url(raw_url: str, max_length: int = 2048, base_url: str = "") -> str:
    """Validate and return a normalized destination URL, or raise `ValueError`."""
    url = raw_url.strip()
    if not url:
        raise ValueError("URL cannot be empty.")
    if len(url) > max_length:
        raise ValueError(f"URL exceeds maximum allowed length of {max_length} characters.")
    if any(ch.isspace() for ch in url):
        raise ValueError("URL must not contain whitespace.")

    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("Only http:// and https:// URLs are allowed.")
    if not parsed.hostname:
        raise ValueError("URL must include a valid hostname.")

    # Prevent accidental self-redirect loops (e.g., shortening our own shortener link).
    if base_url:
        base_host = urlsplit(base_url).hostname
        if base_host and parsed.hostname.lower() == base_host.lower():
            raise ValueError("Cannot shorten a URL pointing to this shortener itself.")

    return url


def validate_custom_alias(raw_alias: str) -> str:
    """Validate a user-supplied custom alias, or raise `ValueError`."""
    alias = raw_alias.strip()
    if not ALIAS_PATTERN.fullmatch(alias):
        raise ValueError("Alias must be 3-32 characters using letters, numbers, '-' or '_'.")
    if alias.lower() in RESERVED_ALIASES:
        raise ValueError(f"Alias '{alias}' is reserved.")
    return alias
