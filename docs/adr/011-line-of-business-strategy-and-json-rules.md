# ADR-011: Line of business strategy + JSON rules

Status: Accepted (2026-12-01)

## Context
Life and Vehicle must be addable without new services.

## Decision
`line` on every record; pricing/eligibility data in versioned JSON rating tables; plan types map to rules.

## Consequences
Adding a line means new rating strategy + forms, not new infrastructure.
