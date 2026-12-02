# API guidelines
`/api/v1/<plural-resource>`; camelCase JSON; pagination `page`, `pageSize` (max 100) -> `{items,total,page,pageSize}`; errors
`{error:{code,message,details,correlationId}}`; 401 unauthenticated, 403 forbidden, 404 not found or not yours, 409 state conflict,
422 validation/business rule, 503 dependency down. Idempotency-Key required on payment creation. `/internal/*` = service tokens only.
Reference: API_DOCUMENTATION.md (generated). Checklist: .claude/skills/create-api-endpoint.
