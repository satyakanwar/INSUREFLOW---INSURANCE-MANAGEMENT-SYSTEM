# ADR-008: Hyphenated folders, uvicorn --factory --app-dir

Status: Accepted (2026-12-01)

## Context
Readable folder names; avoid import-time side effects.

## Decision
backend/<name>-service/<name>_service; run `uvicorn <pkg>.main:create_application --factory --app-dir backend/<name>-service`.

## Consequences
Tests build apps with injected test settings; the spec's example command is adjusted.
