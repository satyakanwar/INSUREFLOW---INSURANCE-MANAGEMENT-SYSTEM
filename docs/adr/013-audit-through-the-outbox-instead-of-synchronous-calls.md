# ADR-013: Audit through the outbox instead of synchronous calls

Status: Accepted (2026-12-01)

## Context
A synchronous audit call can fail after the business change commits.

## Decision
Every business change records its event in the same transaction; Audit consumes all events; DB trigger makes audit_records append-only.

## Consequences
Audit is atomic with the action (stronger than a separate call). Supersedes the 'synchronous audit' idea in the Phase 1 draft.
