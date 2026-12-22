"""Base62 encoder/decoder for converting unique integer IDs into short URL codes.

Why Base62 instead of MD5/SHA hashing?
- Alphabet is strictly URL-safe (`0-9`, `a-z`, `A-Z`) -> no percent-encoding needed.
- Bijective (1-to-1) mapping between integers and strings -> mathematically zero collisions
  when fed by a unique Postgres sequence or distributed ID generator.
- Compact growth: 6 chars hold 62^6 = 56.8 billion links; 7 chars hold 3.5 trillion links.

Trade-off to remember for interviews:
- Sequential input IDs produce sequential Base62 strings, which lets outsiders guess
  adjacent links or estimate total link count. At scale you can wrap the integer in a
  reversible permutation (e.g., Feistel cipher) before calling `encode()`.
"""

ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASE = len(ALPHABET)  # 62
CHAR_TO_INDEX = {char: idx for idx, char in enumerate(ALPHABET)}


def encode(number: int) -> str:
    """Encode a non-negative integer into its Base62 string representation."""
    if not isinstance(number, int) or isinstance(number, bool):
        raise TypeError("Base62 encode expects an integer.")
    if number < 0:
        raise ValueError("Base62 encode only supports non-negative integers.")
    if number == 0:
        return ALPHABET[0]

    # Repeatedly extract base-62 digits from least significant to most significant,
    # then reverse once at the end (O(log_62 n) time, tiny fixed-size output).
    digits: list[str] = []
    remaining = number
    while remaining > 0:
        remaining, remainder = divmod(remaining, BASE)
        digits.append(ALPHABET[remainder])
    return "".join(reversed(digits))


def decode(code: str) -> int:
    """Decode a Base62 string back into its original non-negative integer."""
    if not code:
        raise ValueError("Base62 decode expects a non-empty string.")

    value = 0
    for char in code:
        digit = CHAR_TO_INDEX.get(char)
        if digit is None:
            raise ValueError(f"Invalid Base62 character: {char!r}")
        value = value * BASE + digit
    return value
