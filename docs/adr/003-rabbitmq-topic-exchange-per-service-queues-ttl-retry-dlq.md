# ADR-003: RabbitMQ topic exchange, per-service queues, TTL retry, DLQ

Status: Accepted (2026-12-01)

## Context
Need reliable async messaging that is easy to inspect.

## Decision
Exchange insureflow.events; queue <svc>.events; retry queues 10s/60s/5m back to the main queue; <svc>.events.dlq after 3 retries.

## Consequences
Standard, observable in the management UI. Retry logic unit-tested; live broker test still to add to CI.
