# Testing strategy

| Layer | Scope | Tooling | Location |
|---|---|---|---|
| Unit | Pure rules: pricing, refunds, renewal window, token verification, topic routing, retry/DLQ routing | pytest | `*/tests/test_pricing.py`, `test_domain.py`, libs tests |
| Service integration | Each service's HTTP API against its real PostgreSQL `*_test` DB; events via `process_event`; external services stubbed | pytest + FastAPI TestClient | `backend/<service>/tests` |
| Gateway | Routing, auth gate, staff-only, internal blocking, rate limit, upstream failure, dashboard composition | pytest + httpx MockTransport | `backend/api-gateway/tests` |
| End-to-end | All 11 apps in-process, real DBs, in-memory broker, through the gateway: purchase, KYC gating, claims, renewal, cancellation/refund, authorization, audit | pytest | `tests/e2e` |
| Live smoke | Real processes + ports + JWKS + service tokens through the gateway | `scripts/smoke_test.py` | run after start-all |
| Frontend | Utilities, components, form validation | Vitest + Testing Library | `frontend/*/src/test` |
| Static | Lint, types, security, dependencies | Ruff, Mypy, ESLint, tsc, Bandit, pip-audit, npm audit | CI + `check-all.ps1` |

Test data is synthetic. Test databases must end with `_test`; helpers refuse anything else. Every acceptance criterion maps to a test
(acceptance-criteria.md). Gaps to close before production: live RabbitMQ integration test (broker in CI service container), browser E2E
(Playwright) for both portals, load test (NFR-01), accessibility audit (NFR-11).
