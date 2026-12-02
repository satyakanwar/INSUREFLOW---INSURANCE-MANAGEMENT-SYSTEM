---
name: create-api-endpoint
description: Checklist for adding a REST endpoint to an InsureFlow service, including authorization, validation, events, tests and docs.
---
# Add an API endpoint

1. Find the requirement and business rules in specs/; decide the URL under `/api/v1/<resource>` (plural nouns, camelCase JSON).
2. **Schema:** request/response models extend `ApiModel`; validate with `Field` constraints; never return internal fields.
3. **Auth:** pick the dependency: `CustomerPrincipal`, `require_permissions("x:y")`, `StaffPrincipal`, or `ServicePrincipal` for `/internal/*`.
   For records owned by customers call `ensure_owner_or_perm(principal, owner_id, "perm")` (foreign records -> 404).
4. **Logic** goes in `service.py`; raise `BusinessRuleError` / `ConflictError` / `NotFoundError` with a stable `code`.
5. **Events:** `record_event(session, OutboxEvent, ...)` in the same transaction; then `db.commit()` once in the route.
6. **Gateway:** if the endpoint must be public, add it to `PUBLIC` in backend/api-gateway/api_gateway/routing.py (default is authenticated).
7. **Tests:** happy path, validation failure, forbidden role, other customer's record (404), and emitted event types.
8. **Docs:** `python scripts/gen_docs.py` refreshes API_DOCUMENTATION.md and specs/api-contracts.md.
