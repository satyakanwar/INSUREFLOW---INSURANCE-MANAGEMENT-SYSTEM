---
name: review-security
description: Security review checklist for InsureFlow changes (authz, data protection, uploads, payments, secrets, logging).
---
# Security review

Run: `bandit -q -c pyproject.toml -r backend libs scripts -ll`, `pip-audit -r <combined requirements>`, `npm audit --audit-level=high` in each portal.

Then check the diff for:
- **Authorization:** every new route has an auth dependency; ownership enforced for customer data; staff actions require a permission; `/internal` only for `ServicePrincipal`.
- **Input:** Pydantic constraints on every field; no raw SQL string building; file uploads go through Document Service checks (signature, size, type).
- **Money/payments:** amounts come from the server (payables), payment success only after provider status + signature check, idempotency keys honoured.
- **Data protection:** no health/KYC details or tokens in events, logs (`SENSITIVE_KEYS`), audit summaries (`DROP_KEYS`) or error messages.
- **Secrets:** none in code, tests use generated keys; `.env`, keys and `var/` are git-ignored.
- **Gateway:** new public routes are deliberate and listed in `PUBLIC`; rate limits apply to auth endpoints.
Report each finding with file:line, impact, and fix.
