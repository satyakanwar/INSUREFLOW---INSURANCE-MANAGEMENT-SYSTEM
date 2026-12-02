# ADR-006: Snapshots for quotes, policies and claims

Status: Accepted (2026-12-01)

## Context
Product or policy changes must not alter issued contracts.

## Decision
Applications store the quote snapshot; policies copy members; claims store a policy snapshot.

## Consequences
Reproducible decisions and audit.
