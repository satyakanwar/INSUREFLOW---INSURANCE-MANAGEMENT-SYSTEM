# ADR-015: Stateless RAG help assistant service

Status: Accepted (2026-12-02). Partly superseded by ADR-017 (the knowledge-base chat has a database, events and stored conversations; the help widget below is unchanged).

## Context
Customers need quick answers about plans, quotes, KYC, payments, renewals and claims from inside the client portal. The answers
already exist in the business rules and the plan catalogue. An LLM call needs an API key, adds cost and latency, and must not
see customer health, KYC or financial data (non-negotiable 5).

## Decision
- New **assistant-service** (:8011), stateless: no database, no events, no service token. It owns its help articles
  (`assistant_service/knowledge/*.md`) and reads the public plan catalogue through product-service's API, cached for 5 minutes.
- **Retrieval:** chunk articles by `##` section and plans one per chunk; rank with in-process BM25. No embedding service or
  vector database: the corpus is small, and this keeps local runs and tests offline.
- **Generation:** adapter chosen by configuration (ADR-012). `ClaudeGenerator` (Anthropic SDK, `claude-opus-5-5`, effort `low`,
  server-side refusal fallback) when `ANTHROPIC_API_KEY` is set; otherwise `ExtractiveGenerator`, which returns the best
  passage. API errors fall back to extractive.
- **Exposure:** gateway routes `/api/v1/assistant`; only `POST /ask` is public, with its own per-IP rate limit.
- Questions are never stored or logged; the assistant has no access to customer records.

## Consequences
- The widget works on every portal page, including sign-in, with or without an API key.
- Help articles are code: changing a business rule means updating the matching article in the same change (rule 10).
- If the corpus grows to thousands of documents, replace BM25 with embeddings behind the same `KnowledgeBase.search` interface.
- Enabling Claude sends the question and retrieved public help text to Anthropic's API; no customer data is included.
