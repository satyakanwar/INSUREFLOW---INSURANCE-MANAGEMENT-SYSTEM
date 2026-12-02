# ADR-005: Policy Service orchestrates the purchase

Status: Accepted (2026-12-01)

## Context
A separate saga service adds moving parts.

## Decision
Policy reacts to PaymentSucceeded/KycVerified; failures emit PolicyCreationFailed and Payment refunds automatically.

## Consequences
Simple, testable compensation; Policy owns the lifecycle.
