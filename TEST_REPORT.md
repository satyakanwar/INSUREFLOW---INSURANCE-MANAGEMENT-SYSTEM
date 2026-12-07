# Test report – InsureFlow v1.0

**Date:** 2026-12-01
**Environment:** Linux build sandbox. Python 3.12, Node 22, PostgreSQL 16 (real databases: one per service plus `*_test` copies). RabbitMQ was **not available** in the sandbox.

Every result below was produced by actually running the command. The final section lists what could **not** be verified here.

## Results

| Gate | Command | Result |
|---|---|---|
| Python lint and format | `ruff check` / `ruff format --check` (backend, libs, scripts, tests, .claude) | **Pass** (0 findings) |
| Python types | `mypy` on the shared library and all 11 service packages | **Pass** (0 issues in 12 packages) |
| Security (static) | `bandit -ll` | **Pass**: 0 high, 0 medium (11 low: expected `subprocess` use in developer scripts) |
| Dependencies (Python) | `pip-audit` on all service requirements | **Pass**: no known vulnerabilities |
| Dependencies (npm, runtime) | `npm audit --audit-level=high --omit=dev`, both portals | **Pass**: 0 vulnerabilities, after upgrading Zod 3 → 4 to clear GHSA-mrhx-c7xc-m3w5 |
| Migrations | `devtool.py migrate` on fresh databases, then `alembic check` for all 10 services | **Pass**: all apply; models and migrations match |
| Python tests | `python -m pytest` (root) | **105 passed**, 0 failed, 0 skipped (14.5 s) |
| Frontend: client portal | `eslint` (0 warnings), `tsc`, `vitest`, `vite build` | **Pass**: 11 tests |
| Frontend: admin portal | same | **Pass**: 3 tests |
| Live system | 11 uvicorn processes + `scripts/smoke_test.py` through the gateway | **10 pass, 1 warn** (event-driven steps need RabbitMQ; see below) |

### Python tests by suite

| Suite | Tests | Highlights |
|---|---|---|
| insureflow-common | 10 | token tampering/expiry/foreign key; ownership rule; retry → DLQ routing; poison message; outbox survives broker outage; idempotent consumer rolls back on error |
| api-gateway | 9 | routing; 401 before upstream; `/internal` and service-token blocking; staff-only prefixes; multiple Set-Cookie headers; login rate limit (429); upstream down → 503; dashboard partial results |
| auth-service | 16 | Argon2 login; lockout; refresh rotation + reuse detection; reset flow; JWKS; service tokens; staff management; MFA |
| customer-service | 6 | duplicate event ignored; profile/nominee/family rules; KYC review; data isolation |
| product-service | 4 | seed idempotent; compare; rating versions; dated tax (0% from 2025-09-22) |
| quotation-service | 14 | pricing formula (hand-checked figures); eligibility; quote ownership; single use; renewal ages |
| policy-service | 12 | quote matching; underwriting permissions and info loop; payment → policy; KYC gate; wrong amount → compensation; free-look refund; claims eligibility; renewal reminder once; renewal term |
| payment-service | 7 | server-side verification; forged signature; idempotency; failure + retry; isolation; webhook signature + dedup; refunds manual and event-driven |
| claims-service | 6 | full lifecycle to settlement; eligibility; duplicates; assignment and high-value limit; isolation; reject reason |
| document-service | 5 | signature-based type check; size; path traversal; isolation; signed links (tampered link → 403); one PDF per term |
| notification-service | 3 | templates; failing SMS provider doesn't block in-app or email; masking; staff work items |
| audit-service | 3 | records every event once; secrets and health details stripped; admin-only; no write endpoints |
| **end-to-end** | 10 | full lifecycle through the gateway on 10 real databases (details below) |

### End-to-end scenario (tests/e2e)

All 11 apps ran in one process, each service on its own PostgreSQL database, with real HTTP between services (including service tokens). Events went through outbox → relay → topic routing → idempotent consumers.

1. Register and log in. Notification and customer profile are created from the events.
2. Browse plans. Saved quote matches the public estimate.
3. Profile, address, KYC upload and submission. Application created and submitted. Customer cannot approve their own application (403).
4. Underwriter: assign → request info → customer responds → approve.
5. Payment: idempotent; forged-signature check; verified.
   - Policy waits in PENDING_ACTIVATION until KYC is verified, then becomes ACTIVE.
   - PDF generated; downloaded through a signed link without a token.
6. Claim submitted → assigned → approved for ₹80,000 → settled. The policy's remaining sum insured drops to ₹9,20,000.
7. Renewal reminder sent once. Renewal quote → renew → pay. Term 2 starts, the claims counter resets, and a second PDF is generated.
8. Cancellation approved. The refund is calculated and processed automatically by Payment Service.
9. Authorization:
   - another customer gets 404 on the policy and application, sees 0 claims, and gets 403 on staff and audit endpoints;
   - an anonymous request gets 401;
   - `/internal` returns 404 even for a super admin.
10. Audit contains 16 required event types. The dashboard aggregates figures from every service.

### Live run (real processes)

All 11 services started with uvicorn on the real development databases and reported healthy. The smoke test passed:
- registration and login;
- plan catalogue;
- quotation, with Quotation → Product calling over HTTP using a real service token;
- KYC upload, with a fake PDF rejected (415);
- application, with Policy → Quotation and Customer;
- underwriter approval and KYC verification;
- idempotent payment;
- server-side verification, with a forged signature rejected;
- authorization boundaries (404/404/403).

With RabbitMQ unreachable:
- services stayed healthy and serving;
- consumer threads kept reconnecting;
- **22 events stayed safely in the outboxes**, waiting for the broker.

The built portals (`vite preview`) served correctly; `/api` proxied to the gateway; deep links fell back to `index.html`.

Also checked manually:
- `auth_svc` is refused a connection to `policy_db` (database ownership enforced);
- the audit trigger blocks `DELETE` ("audit_records is append-only");
- the Claude Code guard hook blocks `DROP DATABASE` (exit 2).

## Not verified in this environment (please run on your machine)

| Item | Why not | How to verify |
|---|---|---|
| Live RabbitMQ (publisher confirms, consumers, TTL retry queues, DLQ) | No broker in the sandbox. Routing logic is unit-tested with a fake channel; the same handlers ran in E2E via the in-memory broker. | Start RabbitMQ, run `scripts/smoke_test.py`: steps 10–12 should PASS. Optionally, stop a consumer service and check its `*.dlq` queue. |
| PowerShell scripts (`setup`, `start-all`, `stop-all`, `status`, `check-all`, `check-env`) | No PowerShell in the sandbox. The bash equivalents were exercised. | Run them on Windows; report any error output. |
| Windows-specific behaviour (paths, Windows services, `taskkill /T`) | Linux sandbox | DEVELOPMENT_GUIDE steps 1–7 |
| Docker images and Compose stack | No Docker in the sandbox. YAML parses and all 26 variables resolve. | `docker compose up -d --build` (DEPLOYMENT_GUIDE §1) |
| Azure VM deployment, TLS, Blob storage adapter, backups | Needs Azure | DEPLOYMENT_GUIDE §2–5 |
| Browser-level UI testing | No browser in the sandbox. Components and forms are unit-tested; builds verified. | Click through DEVELOPMENT_GUIDE §6. Adding Playwright tests is recommended. |
| Load (NFR-01) and accessibility audit (NFR-11) | Out of scope for this run | k6/Locust; axe or Lighthouse |

## Known limitations (by design for v1)

- Mock payment, email and SMS providers. Razorpay and real providers have interfaces only.
- Reimbursement claims only; settlement is recorded, not paid out.
- In-process rate limiter. That suits a single VM; use Redis if the gateway is ever scaled out.
- The frontend bundle is about 160 KB gzipped per portal (Vite warns above 500 KB uncompressed). Route-level code splitting would reduce it.

---

## Addendum 2026-12-02: Microsoft Foundry + Azure Blob Storage (ADR-018)

**Environment:** Linux build sandbox, Python 3.12, PostgreSQL 16, Node 22. Copies of `backend/assistant-service`,
`backend/document-service`, `libs/insureflow-common` and both portals. Other services, the API gateway and `tests/e2e`
were **not** re-run here: run `.\scripts\check-all.ps1` on Windows before deploying.

| Gate | Command | Result |
|---|---|---|
| Python tests | `pytest backend/assistant-service backend/document-service libs/insureflow-common/tests` | **254 passed**, 4 skipped (live Azure tests, `RUN_AZURE_LIVE_TESTS` not set) |
| Lint / format | `ruff check`, `ruff format --check` on the same folders | **Pass** |
| Types | `mypy` (common, assistant_service, document_service; repo config) | **Pass**: 0 issues |
| Security (static) | `bandit` on the same packages | 0 high, 0 medium (2 low: backoff jitter `random`, test-token constant; same kinds as before) |
| Migrations | `alembic upgrade head`, `downgrade -1`, `upgrade head` on fresh `assistant_db` and `document_db` | **Pass** (0002 in both) |
| Client portal | `eslint`, `tsc`, `vitest`, `vite build` | **Pass**: 25 tests |
| Admin portal | same | **Pass**: 19 tests |
| Socket-level check | `python -m assistant_service.llm.probe --chat` against a local OpenAI-compatible stub | **Pass** (managed_online, Bearer, 200) |

New suites: `test_foundry_llm.py` (53: endpoint shapes, auth, bodies, Responses API, retries/Retry-After, timeouts, 4xx,
content filter, parameter fallbacks, no secrets/prompts in logs, embeddings, probe), `test_rag_foundry_and_access.py`
(22: grounded answers with name/page/version, uncited answers replaced, timeout fallback, Azure AI Search + Foundry
embeddings, role-restricted STAFF documents, unauthorised access, DOCX, re-index all), document-service
`test_storage_and_dedup.py` (18: per-category private containers, downloads, legacy rows, 410/503, compensation,
duplicates, configuration), `libs/insureflow-common/tests/test_storage.py` (20: local and Azure adapters).

**Not verified here:** calls to a real Microsoft Foundry deployment, Azure AI Search or Azure Blob Storage (no
credentials in the sandbox; all Azure clients are mocked). Verify with the probe and the live tests after configuring
`.env` (RAG_IMPLEMENTATION.md section 5a).

## Addendum 2026-12-03: AI claim assessment (ADR-019)

**Environment:** Linux build sandbox, Python 3.12, PostgreSQL 16, Node 22. Copies of `backend/claims-service`,
`backend/policy-service`, `backend/document-service`, `backend/assistant-service`, `libs/insureflow-common` and both
portals. The other services, the API gateway and `tests/e2e` were **not** run here (the e2e claim test was extended
and must be run on Windows with `.\scripts\check-all.ps1`).

| Gate | Command | Result |
|---|---|---|
| claims-service tests | `pytest backend/claims-service/tests` | **21 passed** (6 existing + 15 new in `test_assessment.py`) |
| Other affected suites | policy-service, document-service, assistant-service, `libs/insureflow-common/tests` | **Pass** (12, 23, 201 + 4 skipped, 32) |
| Lint / format / types | `ruff check`, `ruff format --check`, `mypy claims_service` | **Pass** |
| Security (static) | `bandit -r claims_service` | 0 high, 0 medium (1 low, pre-existing `assert`) |
| Migrations | `alembic upgrade head`, `downgrade 0001`, `upgrade head`, `alembic check` on `claims_db` | **Pass**, no drift |
| Portals | `eslint`, `tsc`, `vitest`, `vite build` (admin and client) | **Pass** |

`test_assessment.py` covers: rules-only assessment end to end (documents fetched through the document-service client,
PDF text, classification, deductions, AI outcome AGREED / REASON_REQUIRED), automatic request for a missing receipt and
re-assessment after the customer responds, AI proposal capped by the checks (amount and confidence), waiting-period
failure forcing REJECT and an officer override, scans without OCR left for the officer and read after enabling OCR,
foreign / wrong-category documents ignored, re-used bill flagged, retries then FAILED when policy-service is down,
checklist and permissions (customers cannot see the assessment), AI switched off, check rules (sub-limit, co-payment,
sum insured, specified illness, accident exemption, critical illness, patient mismatch), guards, reading/parsing, and
the Document Intelligence client (mock transport).

**Not verified here:** calls to a real Foundry deployment or Azure Document Intelligence (mocked), and `tests/e2e`.

## Addendum 2026-12-04: AI KYC validation (ADR-020)

**Environment:** Linux build sandbox, Python 3.12, PostgreSQL 16, Node 22, with copies of customer-, claims-, policy-,
document-, assistant-service, `libs/insureflow-common` and both portals. `tests/e2e` was updated but **not run here**.

| Gate | Result |
|---|---|
| customer-service tests | **19 passed** (6 existing + 13 new in `test_kyc_ai.py`) |
| claims, policy, document, assistant, common library | **Pass** after moving document reading to `insureflow_common.docread` |
| ruff, ruff format, mypy (customer-service), bandit | **Pass** (no findings) |
| Migration `0002`: upgrade, downgrade to 0001, upgrade, `alembic check` | **Pass**, no drift |
| Portals: tsc, ESLint, Vitest, Vite build | **Pass** (admin 19 tests, client 25 tests) |
| `scripts/make_kyc_samples.py` samples through the rules | Expected result for all 8 files |

`test_kyc_ai.py` covers: clean PAN with AI (VERIFY, HIGH, fast track, queue order, AGREED, no full ID number stored),
wrong document sent back and fixed, auto re-upload limit of two, unmasked Aadhaar and last-4 mismatch with an override
that needs a reason, expired passport, name and date-of-birth mismatch kept for the underwriter, same ID on another
account and an edited PDF (flags, guard keeps NEEDS_REVIEW), scans without OCR, blurred photo (low OCR confidence),
resubmission superseding a queued check and retries when document-service is down, AI switched off and permissions,
ID format rules (PAN, Aadhaar Verhoeff, passport), name matching, guards, and OCR word confidence.

**Not verified here:** a real Foundry deployment and Azure Document Intelligence (mocked), and `tests/e2e`.

