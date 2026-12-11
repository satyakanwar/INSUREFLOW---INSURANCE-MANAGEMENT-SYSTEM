# ADR-021: Multi-agent AI service with a LangGraph supervisor (agents explain and check, people decide)

Status: Accepted (2026-12-09). Builds on ADR-017 (knowledge-base RAG), ADR-018 (Foundry LLM layer), ADR-019 (AI claim
assessment) and ADR-020 (AI KYC validation). Plan: `AI_AGENTS_PHASE1_PLAN.md` (Project docs).

## Context
The product owner asked for three specialised AI agents and a supervisor on top of the existing application:
a Customer Support Agent (RAG answers with sources), a Document Verification Agent (type, fields, missing and
inconsistent information, unreadable files) and a Claims Analysis Agent for claims officers, coordinated by a
Supervisor built with LangGraph. Constraints: reuse the existing services and APIs, keep every decision with a human,
never expose internal analysis or other customers' data in the Client Portal, never hardcode credentials, and keep the
application working without Azure.

Much of the raw capability already existed: RAG with Azure AI Search and citations (assistant-service, ADR-017), the
Foundry chat model (ADR-018), document reading and OCR (`insureflow_common.docread`) and an AI claim assessment
(claims-service, ADR-019).

## Decision
1. **A new `agent-service` (port 8012, own `agent_db`)** that orchestrates and never duplicates business logic. Every
   tool is a read-only REST call to an existing service with the **caller's own JWT**, so ownership and RBAC are decided
   by the services that own the data. There is no write tool (no decide, assign, request-info or verify). The only
   exception is the automatic check after an upload, which uses this service's client-credentials token, like
   ADR-019/020 workers do.
2. **Customer Support Agent** calls assistant-service `/assistant/chat` (no second RAG pipeline or index; the deployed
   `text-embedding-3-large` index is kept) and product-service for catalogue comparisons (allow-listed fields).
3. **Document Verification Agent**: rules first (type, fields with page/line evidence, masked IDs), the LLM only fills
   gaps, then consistency checks against the claim / profile, review flags (edited PDF, low OCR quality, text that
   addresses an AI) and missing mandatory claim documents. Outcome `no_issues_found | review_required | unreadable`,
   never "verified". Reports are cached per file hash and stored in `document_verifications`. Customers get a reduced
   view (no flags, no extracted values).
4. **Claims Analysis Agent** (staff with `claims:read`): claim + existing ADR-019 assessment (reference only) + policy +
   plan terms + checklist + document reports → coverage checks, issues with their source, and one of
   `request_additional_information | further_investigation | human_review`. Confidence measures evidence completeness,
   not validity. Stored in `claim_analyses`; `ClaimAiAnalysisCompleted` goes to the audit trail.
5. **Supervisor (LangGraph `StateGraph`)**: `classify → resolve → [document_verification] → [claims_analysis] →
   [customer_support] → combine`, with conditional edges so only the needed agents run. Classification is the portal's
   selection, then keyword rules, then (only when unclear) an LLM label from a fixed list. **Role gates are applied
   last**, so neither a message nor the model can route a customer to claim analysis. A claim analysis always runs the
   document check first and hands its reports to the Claims Analysis Agent. Unreachable services are retried once; a
   failed agent becomes a safe sentence while the others still answer. No checkpointer: conversation memory (assistant
   thread, last document / claim) lives in `agent_conversations`. LangSmith tracing is forced off.
6. **Gateway**: `/api/v1/ai/*` → agent-service; `/api/v1/ai/claims*` staff-only; chat/verify/analyze share the strict
   LLM rate limit; `GET /api/v1/ai/health` is public; 150 s upstream timeout (nginx 160 s for AI routes).
7. **Frontends**: Client Portal "AI Assistant" (chat, sources, plan comparison table, "check a document" from the
   customer's own uploads); the existing knowledge-base page stays as "Document Q&A". Admin Portal "AI Claims Assistant"
   page and an "AI claim analysis" panel on the claim page; the existing manual decision buttons are unchanged.
8. **Configuration**: the shared `FOUNDRY_*` settings; the spec's `AZURE_OPENAI_*` and `AI_AGENT_SERVICE_URL` names
   are accepted as aliases. Without an LLM every agent runs rules-only.
9. **Docker**: `agent-service` migrates its own database at start and `agent-db-init` creates `agent_db` in an existing
   volume, so a problem in the AI service can never stop the shared `migrate` step or the other services.
   `devtool upgrade-docker-env` adds the new secrets to an existing `.env` without changing anything else.

## Consequences
- One more service, database, image and set of secrets to operate; covered by compose, CI image and the e2e harness.
- A multi-agent request can make several service calls and up to a few LLM calls; mitigated by rules-first routing,
  per-file caching, timeouts and the gateway's LLM rate limit.
- The claim assessment (ADR-019) and the claim analysis overlap in purpose; the analysis consumes the assessment as a
  reference rather than re-implementing its payout logic, and neither decides.
- LangGraph (`langgraph>=1.3,<2`) is a new dependency; the graph is small, pinned below 2 and covered by tests.
