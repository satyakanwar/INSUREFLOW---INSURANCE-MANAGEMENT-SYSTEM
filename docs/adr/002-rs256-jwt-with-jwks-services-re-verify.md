# ADR-002: RS256 JWT with JWKS; services re-verify

Status: Accepted (2026-12-01)

## Context
Avoid a shared signing secret across 11 processes; keep defence in depth.

## Decision
Auth signs with a private key; gateway and services verify using /.well-known/jwks.json (cached, refreshed on unknown kid).

## Consequences
Key rotation via kid. Services can be called internally without trusting the gateway alone.
