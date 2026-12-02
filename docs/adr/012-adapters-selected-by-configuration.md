# ADR-012: Adapters selected by configuration

Status: Accepted (2026-12-01)

## Context
Same code locally and on Azure.

## Decision
StorageBackend (local/Azure Blob), PaymentGateway (mock/Razorpay), Email/SMS providers (mock/real).

## Consequences
Local development needs no cloud accounts.
