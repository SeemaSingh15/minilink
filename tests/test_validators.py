"""Unit tests for URL and custom alias boundary validators."""

import pytest

from app.validators import validate_custom_alias, validate_destination_url


def test_accepts_valid_http_and_https_urls() -> None:
    assert validate_destination_url("  https://example.com/path?a=1  ") == "https://example.com/path?a=1"
    assert validate_destination_url("http://sub.domain.org/hello") == "http://sub.domain.org/hello"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://files.example.com/a",
        "https://",
        "https://example.com/has space",
    ],
)
def test_rejects_invalid_or_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_destination_url(bad_url)


def test_rejects_oversized_url() -> None:
    url = "https://example.com/" + "a" * 2048
    with pytest.raises(ValueError, match="maximum allowed length"):
        validate_destination_url(url, max_length=2048)


def test_rejects_self_redirect_loop() -> None:
    with pytest.raises(ValueError, match="this shortener itself"):
        validate_destination_url("https://minilink.onrender.com/abc12", base_url="https://minilink.onrender.com")


def test_accepts_valid_custom_alias() -> None:
    assert validate_custom_alias("my-link_01") == "my-link_01"


@pytest.mark.parametrize("bad_alias", ["ab", "a" * 33, "bad space", "bad/slash", "api", "DOCS", "healthz"])
def test_rejects_invalid_or_reserved_alias(bad_alias: str) -> None:
    with pytest.raises(ValueError):
        validate_custom_alias(bad_alias)
