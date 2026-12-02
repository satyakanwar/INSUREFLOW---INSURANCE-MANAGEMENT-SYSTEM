# Requirements overview

InsureFlow is a health-insurance management platform (Life and Vehicle later) with a Client Portal, an Admin Portal, an API Gateway and
ten microservices. This folder is the specification baseline (Specification-Driven Development):

| File | Contents |
|---|---|
| functional-requirements.md | What each service and portal must do (FR IDs) |
| non-functional-requirements.md | Performance, availability, security, maintainability targets (NFR IDs) |
| business-rules.md | Every rule with an ID and where it is enforced (BR IDs) |
| user-stories.md | Stories per role, linked to FRs |
| acceptance-criteria.md | Testable criteria with the test that proves each one |
| api-contracts.md | Endpoints and schemas (generated from code) |
| database-design.md | Tables per service database (generated from code) |
| event-contracts.md | Events, routing keys, producers, consumers, example payloads (generated) |
| security-requirements.md | Security controls (SEC IDs) |
| testing-strategy.md | Test layers, data, tools, gates |
| deployment-requirements.md | Local, Docker and Azure VM requirements |

## Scope (this release)
- Health insurance: Individual, Family Floater, Senior Citizen, Critical Illness plans (synthetic rates).
- New business, underwriting (manual), mock payments, policy issuance, KYC-gated activation, renewals, cancellations with refunds,
  reimbursement claims with recorded settlement, documents, notifications (mock email/SMS + in-app), audit, dashboards.

## Out of scope (documented future work)
Cashless/hospital network and TPA integration; real payment provider (Razorpay interface prepared); real email/SMS providers;
instalment premiums; Life and Vehicle products (extension points ready); AI features (spec section 18).

## Assumptions
A1-A10 in ARCHITECTURE.md section 1, all implemented as configurable rules in business-rules.md. Change requests update business-rules.md first.
