# ADR-001: Database per service on one PostgreSQL server

Status: Accepted (2026-12-01)

## Context
Services must own their data without running ten servers on one VM.

## Decision
One PostgreSQL instance, one database and one login role per service; REVOKE CONNECT FROM PUBLIC.

## Consequences
Real isolation (verified: auth_svc cannot connect to policy_db). Moving a service to its own server later is a connection-string change.
