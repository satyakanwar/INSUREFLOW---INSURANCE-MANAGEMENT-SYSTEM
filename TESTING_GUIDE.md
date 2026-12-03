# Testing guide

## Layers

| Layer | What it proves | Command |
|---|---|---|
| Shared library (10 tests) | Token verification, ownership rule, topic routing, retry -> DLQ routing, outbox survives broker outage, idempotent consumer | `cd libs\insureflow-common; ..\..\.venv\Scripts\python -m pytest` |
| Service tests (86 tests in 11 suites) | Each service's API, rules, permissions, isolation and events against its real `*_test` PostgreSQL database | `cd backend\<service>; ..\..\.venv\Scripts\python -m pytest` |
| End-to-end (10 tests) | All 11 apps through the gateway: register -> quote -> KYC -> apply -> underwrite -> pay -> policy -> PDF -> claim -> settle -> renew -> cancel/refund -> audit/dashboard + authorization boundaries | `.\.venv\Scripts\python -m pytest tests\e2e` |
| Knowledge-base assistant | PDF extraction, chunking, embeddings and Azure AI Search queries (fakes), ingestion lifecycle, chat grounding/citations/abstention, prompt-injection fencing, audience isolation, conversation privacy (BR-KB) | `cd backend\assistant-service; ..\..\.venv\Scripts\python -m pytest` |
| Live Azure (opt-in) | Real embedding size, hybrid search with audience filter, private blob round trip; skipped unless `RUN_AZURE_LIVE_TESTS=1` | `.\.venv\Scripts\python -m pytest backend\assistant-service\tests\test_azure_live.py -v` |
| Live smoke | Real processes, ports, JWKS, service tokens; event-driven steps if RabbitMQ is running | `.\.venv\Scripts\python scripts\smoke_test.py` |
| Frontend (14 tests) | Formatting, error mapping, components, form validation, role permissions | `npm test` in each portal |
| Static gates | Ruff, Mypy, Bandit, pip-audit, ESLint, tsc, builds | `.\scripts\check-all.ps1` |

Run everything: `.\.venv\Scripts\python -m pytest` from the repo root (105 Python tests), or `.\scripts\check-all.ps1` for all gates.

## Test data and safety
- Each service's `.env` has `TEST_DATABASE_URL` pointing at `<service>_db_test`. Override with `<SERVICE>_TEST_DATABASE_URL` if needed.
- Helpers refuse to reset or truncate a database whose name does not end in `_test`.
- Tests generate their own RSA keys and tokens (`TokenFactory`); no real secrets are used.
- Events in tests use the in-memory broker; deliver them with the `deliver` fixture (same `process_event` code as RabbitMQ).

## Writing tests
- One behaviour per test, named for the behaviour. Include the negative cases: wrong role (403), someone else's record (404), invalid state (409), rule violation (422).
- Add every new acceptance criterion to specs/acceptance-criteria.md with its test.
- Cross-service changes need an E2E assertion.

## Reports
`check-all.ps1` writes JUnit XML to `reports\`. CI uploads them as artifacts. The current results are in TEST_REPORT.md.
