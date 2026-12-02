# ADR-004: Transactional outbox in every producer

Status: Accepted (2026-12-01)

## Context
Publishing after commit can lose events if the broker is down.

## Decision
Events written to outbox_events in the same transaction; a relay thread publishes with confirms (SKIP LOCKED).

## Consequences
Verified: with RabbitMQ down, 22 events stayed safely in outboxes during the live run.
