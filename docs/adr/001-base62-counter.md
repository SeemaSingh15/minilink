# ADR-001: Postgres Sequence + Base62 Encoding

## Status
Accepted

## Context
Every newly shortened URL needs a unique, compact, URL-safe key (`[0-9a-zA-Z]`) with low write latency and zero silent collisions.

## Decision
Use a monotonically increasing PostgreSQL sequence (`url_id_seq`, starting at `14776336` = `62^4`) and encode the integer ID into Base62.

## Alternatives Considered
- **MD5 / SHA-256 truncation:** Simple, but truncating a hash to 6–7 chars introduces birthday-paradox collisions requiring read-before-write retry loops.
- **Key Generation Service (KGS):** Pre-generates unique keys in a separate DB/service. Great at multi-region hyperscale, but adds extra infrastructure, locking, and unused-key waste for a single-service deployment.
- **Snowflake / ULID:** Globally unique without DB coordination, but produces longer 11–26 character codes when encoded in Base62.

## Consequences
- **Positive:** Mathematically collision-free, zero extra services, predictable 5–6 char codes for the first 56.8B links.
- **Negative:** Raw sequence values are sequential, making link count and adjacent IDs enumerable.
- **Mitigation at scale:** Wrap the sequence ID in a reversible Feistel cipher or XOR mask before Base62 encoding, or shard sequences by worker/region.
