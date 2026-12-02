# ADR-007: Shared library for plumbing only

Status: Accepted (2026-12-01)

## Context
Consistency without coupling business models.

## Decision
libs/insureflow-common: settings, DB helpers, errors, logging, security, events, bus, HTTP client, app factory.

## Consequences
Services remain independently deployable; no shared business models.
