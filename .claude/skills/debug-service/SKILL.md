---
name: debug-service
description: Systematic debugging of a failing InsureFlow service, request or event flow on a local Windows setup.
---
# Debug a service

1. `.\scripts\status.ps1` - which services are down? Read `var\logs\<service>.err.log`.
2. Find the request: every response has `X-Correlation-ID`; search all logs for it: `Select-String -Path var\logs\*.log -Pattern <id>`.
3. HTTP errors carry `error.code` - grep the code in backend/ to find where it is raised.
4. Event not processed? Check RabbitMQ UI (http://localhost:15672): queue `<service>.events` consumers > 0; messages in `<service>.events.dlq`
   (headers show `x-last-error`); unpublished rows: `SELECT count(*) FROM outbox_events WHERE published_at IS NULL` in the producer DB.
5. Auth errors: `TOKEN_EXPIRED` (refresh), `INVALID_TOKEN` (key mismatch - restart services after regenerating keys), `AUTH_UNAVAILABLE` (auth-service down).
6. Reproduce with a failing test first, then fix, then run the suite.
7. Debug in VS Code: Run and Debug > choose the service (or "All backend"), set breakpoints.
