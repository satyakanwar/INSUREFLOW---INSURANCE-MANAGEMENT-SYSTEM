# agent-service: multi-agent AI (ADR-021)

The AI layer on top of the existing InsureFlow services. It **reuses** them through their REST APIs: it never reads
another service's database, never runs SQL, and never approves, rejects or changes a policy, claim or application.

| Phase | Part | Status |
|---|---|---|
| 2 | Customer Support Agent: answers from the knowledge base (assistant-service RAG, page sources), plan comparison from the approved catalogue (product-service) | done |
| 3 | Document Verification Agent: document type, key details with evidence, missing fields, consistency with the claim / profile, review flags, missing mandatory claim documents; on request and automatically after upload | done |
| 4 | Claims Analysis Agent (claims staff only): claim summary, coverage checks, document findings, missing documents, issues with their source, suggested next step, confidence; never decides | done |
| 5 | Supervisor Agent (LangGraph): routes each chat message to the agents it needs, passes results between them, retries, combines | done |
| 6 | Client Portal "AI Assistant" page; Admin Portal "AI Claims Assistant" page and panel on the claim page | done |
| 7 | Gateway route, Docker Compose service, CI image, docs | done |

```
Client / Admin portal -> nginx -> api-gateway /api/v1/ai/* -> agent-service
  POST /chat -> Supervisor (LangGraph)
     classify (portal selection > keyword rules > LLM label only if unclear; role gate last)
     resolve  (claim number -> id; asks "which document / claim?" instead of guessing)
     [document_verification] -> [claims_analysis] -> [customer_support] -> combine
```

## API (port 8012; through the gateway at `/api/v1/ai/*`)

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/api/v1/ai/chat` | customer, staff | `{message, conversationId?, documentId?, claimId?}` returns `{answer, agent, route[], verified, degraded, sources[], data, conversationId}` |
| GET | `/api/v1/ai/conversations` | owner | own conversations, newest first |
| GET | `/api/v1/ai/conversations/{id}` | owner | messages with sources (another user's id is a 404) |
| DELETE | `/api/v1/ai/conversations/{id}` | owner | delete a conversation |
| POST | `/api/v1/ai/documents/verify` | customer (own), staff (`documents:read`) | `{documentId, force?}` returns the verification report (staff: full; customer: what to fix) |
| GET | `/api/v1/ai/documents/{id}/verification` | customer (own), staff | latest check, including the automatic ones after upload |
| POST | `/api/v1/ai/claims/analyze` | claims staff (`claims:read`) | `{claimId}` returns the explainable claim analysis |
| GET | `/api/v1/ai/claims/{id}/analysis` | claims staff | latest analysis |
| GET | `/api/v1/ai/health` | public | agent availability; no URLs, keys or model names |

- `verified` is true only when every answer part is grounded in retrieved documents, catalogue data or a document check.
- `degraded` is true when a dependency was down. The agent says so; it never guesses from the model's own knowledge.
- `route` lists the agents the supervisor ran; `agent` is that agent, or `supervisor` when several contributed.

## Supervisor routing (Phase 5)

| Message / selection | Customer | Claims staff |
|---|---|---|
| A question ("What does my plan cover?") | Customer Support | Customer Support |
| "Check my bill" + selected document, or a document id in the message | Document Verification (own documents only) | Document Verification |
| "Check my bill" with no document | asks which one, listing **only their own** recent uploads | same |
| "Analyse claim CLM-2026-000042", or a selected claim | not allowed: explains that the claims team reviews claims, answers the procedure question | Document Verification of the claim's files, then Claims Analysis with those reports |
| Both ("check my bill and does my plan cover X?") | both, combined in one reply | both |
| "Check the document again" | the document from earlier in the same conversation | same (also the last claim) |

- The keyword rules decide almost everything without a model call. An LLM label (a fixed list; the message is passed as
  quoted data) is used only when the rules find nothing specific and the message mentions an id.
- Role rules are applied after the rules and the model, so neither the message nor the model can unlock an agent.
- A service that cannot be reached is retried once (`AGENT_RETRIES`); a refusal (404 / 403) is not retried. One failed
  agent becomes a safe sentence in the reply and the others still answer. A single-agent request keeps the service's
  HTTP status (for example 404 for another customer's document).
- No LangGraph checkpointer: the graph is stateless; conversation memory (assistant thread, last document / claim) is in
  `agent_conversations.context`. LangSmith tracing is forced off.

## Document checks (Phase 3)

- **Reading:** the file comes from document-service (the caller's token; the service token for automatic checks) and
  is read with the shared `docread` (pypdf; Azure Document Intelligence OCR when `OCR_PROVIDER` is set).
- **Extraction:** keyword/regex rules first. The LLM, if configured, only adds fields the rules missed (`source: "ai"`,
  flagged for review). Every value keeps its evidence: page and line. ID numbers are stored masked (last 4 only).
- **Checks:** required fields per document type; consistency with the claim (patient, hospital, amount, dates) or the
  profile (name, date of birth, family members); future dates; low scan quality; edited-PDF hints; text that addresses
  an AI ("ignore previous instructions..."), which is flagged and never followed.
- **Outcome:** `no_issues_found` | `review_required` | `unreadable`. Never "verified": staff still verify in document-service.
- **Customers** see only what helps them fix an upload: status, missing details, plain problems, missing claim documents.
  Edited-PDF and injection flags, extracted values and internal notes are staff-only.
- **Automatic checks** after upload need this service's client credentials known to auth-service. Run
  `python scripts\devtool.py init-env --service auth-service --force` once (it regenerates auth-service's `.env` with
  every service client), or add `"agent-service":"<SERVICE_CLIENT_SECRET from agent-service/.env>"` to
  `SERVICE_CLIENTS` in `backend\auth-service\.env` by hand. Docker: `python3 scripts/devtool.py upgrade-docker-env`.

## Claim analysis (Phase 4)

Reads the claim, the existing AI claim assessment (ADR-019, shown as a reference only), the policy, the plan's
exclusions and waiting periods, the claim checklist and every claim document (checked by the Document Verification
Agent). Returns coverage checks, document findings, missing documents, issues with their source, and one of three next
steps: `request_additional_information`, `further_investigation` or `human_review`. Confidence measures how complete
the evidence is, not how likely the claim is to be valid. There is no tool that decides, assigns or requests
information: the officer does that on the claim page as before.

## Security

- **The caller's own JWT** is forwarded on every tool call, so the called services apply their usual ownership and
  RBAC rules. Service tokens cannot use the agents. The gateway also blocks `/api/v1/ai/claims*` for customers.
- Conversations are owner-only. Every request writes an `agent_runs` row (route, tool calls, timings, status). It never
  stores message text.
- Plan comparisons use an allow-list of catalogue fields; nothing else from the product record is forwarded.

## Run locally (no Docker)

```powershell
pip install -r backend\agent-service\requirements.txt   # once (adds LangGraph)
python scripts\devtool.py setup-db          # creates agent_db + agent_db_test (and the role agent_svc)
python scripts\devtool.py init-env --service agent-service
python scripts\devtool.py migrate
cd backend\agent-service
uvicorn agent_service.main:create_application --factory --port 8012
```

`.\scripts\start-all.ps1` starts it with the others. It needs auth (8001), product (8003), document (8008), claims
(8007), customer (8002), policy (8005) and assistant (8011). LLM settings: copy the `FOUNDRY_*` values from
`backend\assistant-service\.env` into `backend\agent-service\.env`; without them every agent works rules-only.

## Docker

`docker-compose.yml` has `agent-db-init` (creates `agent_db` in an existing database volume, never changes anything
else) and `agent-service` (migrates its own database, then starts; health check on `/health/ready`). If it is not
configured, every other service still starts. Existing `.env`: run `python3 scripts/devtool.py upgrade-docker-env`.

## Tests

`pytest` in this folder (or from the repo root). The other services are faked with `httpx.MockTransport`, so no
Azure and no network are needed. The test database `agent_db_test` must exist (`devtool setup-db`).
