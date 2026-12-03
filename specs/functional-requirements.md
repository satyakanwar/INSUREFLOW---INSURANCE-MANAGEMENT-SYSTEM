# Functional requirements

| ID | Requirement | Service / portal |
|---|---|---|
| FR-AUTH-01 | Customer registration, email verification link, login, logout | Auth, Client |
| FR-AUTH-02 | Staff login with optional/required TOTP MFA; separate admin portal | Auth, Admin |
| FR-AUTH-03 | Token refresh with rotation; per-portal HttpOnly refresh cookie | Auth, both portals |
| FR-AUTH-04 | Forgot/reset password, change password | Auth, both |
| FR-AUTH-05 | Staff account creation, role assignment, activation/deactivation, role-permission view | Auth, Admin |
| FR-AUTH-06 | Service-to-service tokens via client credentials; JWKS endpoint | Auth |
| FR-CUS-01 | Profile, addresses, nominees, family members | Customer, Client |
| FR-CUS-02 | KYC submission and staff verification/rejection | Customer, Document, both |
| FR-CUS-03 | Customer search/filter and 360 view for staff; insurance history | Customer, Admin |
| FR-PRD-01 | Plan catalogue with search, filter by type, detail, compare (2-4) | Product, Client |
| FR-PRD-02 | Plan create/update/activate/deactivate; coverage, eligibility, waiting periods, exclusions | Product, Admin |
| FR-PRD-03 | Versioned rating tables; dated tax settings | Product, Admin |
| FR-QUO-01 | Public premium estimate; saved quotations with breakdown, number and expiry | Quotation, Client |
| FR-QUO-02 | Renewal quotations at current rates and ages | Quotation |
| FR-POL-01 | Application: members, health declarations, nominee, supporting documents, declarations, submit, withdraw | Policy, Client |
| FR-POL-02 | Underwriting queue: assign, request info, customer response, approve/reject | Policy, both |
| FR-POL-03 | Policy issuance from verified payment; KYC-gated activation; policy numbers | Policy |
| FR-POL-04 | Policy list/detail/history; renewal; cancellation request and decision | Policy, both |
| FR-POL-05 | Daily job: approval expiry, policy expiry, renewal reminders | Policy |
| FR-PAY-01 | Initiate payment (idempotent), mock checkout, server-side verification, webhook | Payment, Client |
| FR-PAY-02 | Payment history, PDF receipts, refunds (manual and automatic) | Payment, both |
| FR-CLM-01 | Claim submission with documents and eligibility check | Claims, Client |
| FR-CLM-02 | Claims queue: assign, request info, response, approve (amount)/reject, settlement initiate/complete | Claims, both |
| FR-DOC-01 | Secure upload, verification, download (owner/staff), short-lived links | Document, both |
| FR-DOC-02 | Policy schedule PDF per term | Document |
| FR-NOT-01 | In-app notifications (read/unread), email and SMS (mock) for key events | Notification, Client |
| FR-AUD-01 | Append-only audit trail, search by user/date/action/record, CSV export | Audit, Admin |
| FR-ADM-01 | Dashboard and reports (applications, policies, payments, claims, revenue, recent activity), CSV export | Gateway, Admin |
| FR-AST-01 | Help assistant chat widget (bottom-right, client portal): answers questions from help articles (bundled or Azure Blob Storage) and the public plan catalogue with sources, using Azure OpenAI or Claude; works without an LLM (extractive) | Assistant, Client |
| FR-KB-01 | AI Knowledge Base (admin portal, `knowledge:manage`): upload PDFs with document type, audience and optional plan code; view status, errors and metadata; edit metadata, replace file, re-index, delete (BR-KB-01..06) | Assistant, Admin |
| FR-KB-02 | AI Assistant page (client portal, signed in): ask questions answered only from authorised uploaded documents with document name + page citations, abstain when nothing relevant is found, keep/list/delete own conversations (BR-KB-07..12) | Assistant, Client |
| FR-GW-01 | Single entry point, JWT check, coarse RBAC, rate limiting, correlation IDs, health aggregation | Gateway |
