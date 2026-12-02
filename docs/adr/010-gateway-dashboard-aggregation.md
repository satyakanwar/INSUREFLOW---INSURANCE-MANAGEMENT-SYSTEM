# ADR-010: Gateway dashboard aggregation

Status: Accepted (2026-12-01)

## Context
Admin dashboard needs cross-service figures.

## Decision
Gateway composes /internal/stats from each service with a service token; read-only, no business rules.

## Consequences
No extra reporting service; partial results when a service is down.
