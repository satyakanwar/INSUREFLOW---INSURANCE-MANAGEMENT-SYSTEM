# Non-functional requirements

| ID | Requirement | How it is met / measured |
|---|---|---|
| NFR-01 | p95 < 300 ms reads, < 800 ms writes via gateway on a 4 vCPU VM | Measure with a load test before go-live (not yet executed) |
| NFR-02 | 95% of events consumed within 5 s | Outbox poll 1 s, prefetch 10; monitor queue depth |
| NFR-03 | No lost events after commit | Transactional outbox + publisher confirms + durable queues + persistent messages |
| NFR-04 | At-least-once processing without duplicates | `processed_events` inbox + DB unique constraints |
| NFR-05 | 99.5% monthly availability on a single VM | Container restart policies, health checks, backups (DEPLOYMENT_GUIDE) |
| NFR-06 | RPO 24 h, RTO 4 h | Nightly pg_dump to Blob, documented restore |
| NFR-07 | Every service runs locally on Windows without Docker | PowerShell scripts, per-service .env, uvicorn factory |
| NFR-08 | Same code locally, in Docker and on Azure | Environment-only differences; adapters chosen by config |
| NFR-09 | Static typing and linting with zero errors | Ruff, Mypy (strict-ish), ESLint, tsc in CI |
| NFR-10 | No high/critical dependency vulnerabilities at release | pip-audit, npm audit in CI |
| NFR-11 | Accessible UI (keyboard, labels, contrast) | Semantic HTML, labelled inputs, focus styles; WCAG audit pending |
| NFR-12 | Observability: JSON logs with correlation IDs; health endpoints | Common middleware and logging |
