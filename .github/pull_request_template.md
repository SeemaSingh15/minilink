## Summary
<!-- Briefly describe what this PR changes and why. -->

## Type of change
- [ ] `feat`: new feature
- [ ] `fix`: bug fix
- [ ] `docs`: documentation / ADR
- [ ] `chore`: CI, tooling, deployment, or refactor

## System Design Impact
- [ ] Affects hot redirect path (`GET /{short_code}`)
- [ ] Changes database schema or indexes
- [ ] Changes Redis cache keys, TTLs, or invalidation
- [ ] Changes public API contract (`/api/v1/*`)

## Verification
- [ ] `ruff check app tests` passes
- [ ] `pytest` passes
- [ ] Added/updated tests and inline "why" comments for non-obvious trade-offs
