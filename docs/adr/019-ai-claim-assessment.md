# ADR-019: AI claim assessment inside claims-service (the AI proposes, a claims officer decides)

Status: Accepted (2026-12-03). Builds on ADR-018 (Foundry LLM layer), which moves to `libs/insureflow-common/insureflow_common/llm/`.

## Context
The product owner wants every claim to be checked automatically: the customer uploads the documents for the claim
type, the system reads each document, pulls out the important data, checks it against the policy and proposes whether
the claim should be paid and how much. The **final decision stays with a human** claims officer.

Decisions confirmed with the product owner on 2026-12-03: build it **inside claims-service** (no new microservice);
cover **all claim types** (HOSPITALISATION, DAY_CARE, CRITICAL_ILLNESS, OTHER); **OCR is optional** (Azure AI Document
Intelligence when configured; otherwise scanned files are left for the officer).

## Decision
**Pipeline** (`claims_service/assessment/`), run by a background worker over a database queue (`claim_assessments`,
`FOR UPDATE SKIP LOCKED`, retries with backoff, stale-run recovery; no transaction is held during downloads or model calls):

1. **Fetch** each claim document through document-service's API with the claims-service service token
   (`GET /api/v1/documents/{id}` and `/content`). claims-service never reads another service's database or storage.
   Documents not owned by the claimant, not uploaded as CLAIM or MEDICAL, or rejected by staff are ignored and flagged.
2. **Read** text: typed PDFs with pypdf; scanned PDFs and photos with Document Intelligence `prebuilt-read` when
   `OCR_PROVIDER=azure_document_intelligence`, otherwise marked `NOT_MACHINE_READABLE` for the officer.
3. **Classify and extract** (`extract.py`): one model call per document returns strict JSON (document type, patient,
   hospital, dates, diagnosis, bill number/total/line items, amount paid, pre-existing hints) validated by Pydantic.
   Without a model, or if the call fails, a keyword/regex extractor is used and the run is marked accordingly.
4. **Deterministic checks** (`checks.py`, code not AI): required documents per claim type (BR-CL-07), policy in force
   for the member, patient and hospital match, treatment dates, minimum stay, waiting periods from the plan (initial,
   specified illnesses, maternity, pre-existing; accidents exempt from the initial period), exclusion keywords, documents
   re-used in another claim (file hash, document id, hospital + bill number), bill arithmetic, receipts vs bills, claimed
   vs billed, non-payable items, plan sub-limits (ambulance), co-payment, remaining sum insured. Result: a rule-based
   proposal and `max_payable`.
5. **Proposal** (`recommend.py`): the model receives the structured facts and checks (not the raw documents) and writes
   the recommendation and reasons. **Guards:** missing/unreadable documents → `NEED_INFO`; a hard failure (policy not in
   force, waiting period) → `REJECT`; amount ≤ `max_payable`; APPROVE below the claimed amount becomes PARTIAL; the model's
   confidence can never exceed the rule-based confidence (any warning → at most MEDIUM; any failure, rule-only
   extraction, or a document the system could not read → LOW). No model configured → the rule-based proposal (`RULES_ONLY`).

**Human in the loop**
- The assessment never approves, rejects or pays anything. It writes a `claim_assessments` row and the
  `ClaimAssessmentCompleted` event. The only state change it may make: when documents are missing or unreadable, the
  claim is still `SUBMITTED` and no officer is assigned, it sends the customer an information request listing what is
  needed (`ClaimInfoRequested`, at most twice per claim; `CLAIM_AI_AUTO_REQUEST_DOCUMENTS=false` turns this off).
  When the customer responds, the claim returns to `SUBMITTED` (or `UNDER_REVIEW` if an officer is assigned) and a new run is queued.
- The officer sees the assessment in the admin portal, can re-run it, and can pre-fill the decision from it.
  When the decision is made, the claim records `ai_recommendation`, `ai_recommended_amount` and `ai_outcome`
  (`AGREED`, `CHANGED` amount, `OVERRIDDEN`, `NO_AI`). Differing from the AI needs a reason (≥ 5 characters).
  All existing rules still apply (assigned officer, high-value limit, amounts re-checked against the policy).
- Customers never see the AI assessment (`GET /claims/{id}/assessment` needs `claims:read` and a staff token).

**Privacy and safety**
- Document text is sent only to the configured Foundry deployment (same resource and data terms as ADR-018) and is
  never stored or logged; the assessment stores structured fields only. Logs carry counts, modes and outcomes, no PII.
- Document text is fenced and the model is told it is data; everything the model returns is schema-validated and bounded
  by the guards, so instructions hidden in an upload cannot raise the payable amount or bypass a failed check.

**API** (claims-service)
- `GET /api/v1/claims/document-checklist?claimType=` - any signed-in user (shown in the client portal).
- `GET /api/v1/claims/{id}/assessment` - staff with `claims:read`: latest run, latest completed run, outcome.
- `POST /api/v1/claims/{id}/assessment/rerun` - `claims:decide`; 202; 409 if a run is in progress or AI is off.

**Additive changes elsewhere:** policy eligibility returns `planId`, `planCode`, `firstStartDate` (continuity for
waiting periods); document-service `DocumentOut` includes `sha256`; `ServiceClient.get_bytes`; event catalogue entry
`ClaimAssessmentCompleted` (`claims.claim.assessment_completed`).

## Consequences
- The claim flow works unchanged without a model (rules-only) or with `CLAIM_AI_ENABLED=false`.
- Confidence and amounts are explainable: every deduction and failed check is listed with its reason.
- Keyword screens (exclusions, specified illnesses, pre-existing hints) can produce false positives; they are warnings
  or failures that the officer reviews, never automatic rejections.
- The plan's waiting periods and limits are read from product-service at assessment time; if it is unreachable,
  standard waiting periods are used and the run says so (`planTermsAvailable=false`).
- Cost: one model call per readable document plus one per run; documents are truncated to
  `CLAIM_AI_MAX_CHARS_PER_DOCUMENT` and `CLAIM_AI_MAX_PAGES`.
