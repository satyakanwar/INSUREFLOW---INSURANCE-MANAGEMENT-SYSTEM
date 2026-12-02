# ADR-014: Contact details allowed in identity events only

Status: Accepted (2026-12-01)

## Context
Notification needs email/phone without reading another service's database.

## Decision
CustomerRegistered / StaffUserCreated / CustomerProfileUpdated carry name, email and phone; health/KYC details never appear in events.

## Consequences
Notification keeps its own recipient directory.
