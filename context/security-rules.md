# Security rules
See .claude/rules/non-negotiables.md and specs/security-requirements.md. Quick checks for any change: auth dependency on every route;
ownership via `ensure_owner_or_perm`; no secrets in code/logs; no health/KYC data in events; public routes only via gateway `PUBLIC`;
uploads only through Document Service; payment status only from provider verification.
