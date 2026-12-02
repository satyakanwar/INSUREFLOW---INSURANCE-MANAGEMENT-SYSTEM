# ADR-009: One shared venv locally, per-service requirements

Status: Accepted (2026-12-01)

## Context
Eleven venvs on Windows are slow to manage.

## Decision
Single .venv for development; CI and Docker install each service's requirements in isolation.

## Consequences
Fast local setup without hiding missing dependencies.
