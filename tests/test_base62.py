"""Unit tests for the Base62 codec and Neon/Postgres URL normalization."""

import pytest

from app.base62 import ALPHABET, BASE, decode, encode
from app.config import normalize_async_database_url


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (0, "0"),
        (1, "1"),
        (61, "Z"),
        (62, "10"),
        (14_776_336, "10000"),  # 62^4 -> first 5-character generated code
        (916_132_832, "100000"),  # 62^5 -> first 6-character generated code
    ],
)
def test_encode_known_values(number: int, expected: str) -> None:
    assert encode(number) == expected


@pytest.mark.parametrize("number", [0, 7, 62, 1024, 14_776_336, 56_800_235_583])
def test_round_trip(number: int) -> None:
    assert decode(encode(number)) == number


def test_alphabet_is_unique_and_base_62() -> None:
    assert BASE == 62
    assert len(set(ALPHABET)) == 62


def test_encode_rejects_negative_and_non_int() -> None:
    with pytest.raises(ValueError):
        encode(-1)
    with pytest.raises(TypeError):
        encode(True)  # type: ignore[arg-type]


def test_decode_rejects_empty_and_invalid_chars() -> None:
    with pytest.raises(ValueError):
        decode("")
    with pytest.raises(ValueError):
        decode("abc-def")


def test_normalize_neon_postgres_url() -> None:
    raw = "postgres://user:pass@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require"
    normalized, use_ssl = normalize_async_database_url(raw)
    assert normalized == "postgresql+asyncpg://user:pass@ep-cool.neon.tech/neondb"
    assert use_ssl is True


def test_normalize_leaves_sqlite_untouched() -> None:
    raw = "sqlite+aiosqlite:///:memory:"
    normalized, use_ssl = normalize_async_database_url(raw)
    assert normalized == raw
    assert use_ssl is False
