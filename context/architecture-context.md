# Architecture context
Read ARCHITECTURE.md (diagrams, catalogue, flows) and docs/adr/. Key facts an assistant must not get wrong:
- Database per service; cross-service data only via `/internal/*` APIs (service token) or events.
- Purchase: Quote -> Application (DRAFT->SUBMITTED) -> underwriting -> APPROVED -> Payment (idempotent, verified) -> PaymentSucceeded ->
  Policy created -> ACTIVE if KYC verified else PENDING_ACTIVATION -> PolicyActivated -> Document PDF + notifications.
- Failures compensate: PolicyCreationFailed -> automatic refund. PolicyCancelled -> refund.
- Gateway: routing/auth/rate limit/dashboard composition only.
