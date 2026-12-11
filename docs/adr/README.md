# Architecture decision records

- ADR-001: Database per service on one PostgreSQL server
- ADR-002: RS256 JWT with JWKS; services re-verify
- ADR-003: RabbitMQ topic exchange, per-service queues, TTL retry, DLQ
- ADR-004: Transactional outbox in every producer
- ADR-005: Policy Service orchestrates the purchase
- ADR-006: Snapshots for quotes, policies and claims
- ADR-007: Shared library for plumbing only
- ADR-008: Hyphenated folders, uvicorn --factory --app-dir
- ADR-009: One shared venv locally, per-service requirements
- ADR-010: Gateway dashboard aggregation
- ADR-011: Line of business strategy + JSON rules
- ADR-012: Adapters selected by configuration
- ADR-013: Audit through the outbox instead of synchronous calls
- ADR-014: Contact details allowed in identity events only
- ADR-015: Stateless RAG help assistant service
- ADR-016: Azure OpenAI and Azure Blob Storage for the help assistant
- ADR-017: Knowledge-base RAG over uploaded PDFs, with Azure AI Search and saved conversations (partly supersedes ADR-015)
- ADR-018: Microsoft Foundry LLM layer (gpt-oss-20b) and shared Azure Blob Storage adapters
- ADR-019: AI claim assessment inside claims-service (the AI proposes, a claims officer decides)
- ADR-020: AI KYC validation inside customer-service (the AI checks, an underwriter decides)
- ADR-021: Multi-agent AI service with a LangGraph supervisor (agents explain and check, people decide)

Add new decisions as `NNN-title.md` (context, decision, consequences). Never rewrite an accepted ADR; supersede it.
