# InsureFlow – System Architecture

| | |
|---|---|
| Document | `ARCHITECTURE.md` (Phase 1) |
| Version | 1.0-draft · 2026-12-01 |
| Status | **Implemented** (v1.0, 2026-12-01). See section 18 for how the build differs from the Phase 1 draft |
| Scope | Health insurance first; Life and Vehicle added later without structural change |

---

## Contents

1. Assumptions adopted
2. Architecture principles
3. System context
4. Container view
5. Service catalogue
6. Inside a microservice
7. Data architecture
8. Domain state machines
9. Event architecture
10. Key flows (sequence diagrams)
11. Security architecture
12. Cross-cutting concerns
13. Deployment views (local · Docker · Azure)
14. Extensibility (new insurance lines, AI)
15. Non-functional targets
16. Architecture decision records
17. Risks and open items

---

## 1. Assumptions adopted

These are the defaults proposed in the Phase 0 review. Each one becomes a business rule in `specs/business-rules.md` and can be changed before Phase 2.

| # | Topic | Assumption |
|---|---|---|
| A1 | Pricing | A synthetic, admin-editable, **versioned** rating table: base rate by age band × sum-insured slab, a member factor, and loadings/discounts. Tax is a dated, configurable setting. **No figure is an insurer-approved rate.** |
| A2 | Term and payment | 1-year policy term, annual single premium |
| A3 | KYC | KYC can be submitted any time. It must be **VERIFIED before policy activation** (application and payment may happen before) |
| A4 | Underwriting | Always manual (UNDERWRITER or ADMIN) |
| A5 | Approval validity | An approval is valid for 15 days and a quote for 30 days. After expiry the customer must re-quote and re-apply |
| A6 | Claims | Reimbursement only. Settlement is **recorded** (reference, amount, date); no real payout. Officers decide only claims assigned to them. Amounts above a configurable limit need ADMIN co-approval |
| A7 | Cancellation | Free-look period (configurable, default 30 days from activation) gives a full refund minus configurable charges. After that, a pro-rata refund on unexpired days if no claim was paid |
| A8 | Accounts | Customer email verification is required at registration. Staff accounts require TOTP MFA |
| A9 | Dashboards | The gateway exposes one read-only aggregation endpoint that fans out to each service's `/internal/stats` |
| A10 | Currency and time | INR only, stored as `NUMERIC(14,2)`; all timestamps UTC `timestamptz`, shown in IST |

## 2. Architecture principles

1. **Each service owns its data.** It has its own database and DB role. Others access its data via the REST API or events only.
2. **Business logic lives in services.** The gateway handles routing, security and composition only.
3. **Commands use REST; facts use events.** Ask with HTTP; announce what happened with a RabbitMQ event.
4. **No event is lost.** Events are written to an outbox in the same DB transaction and relayed afterwards. Delivery is at-least-once with idempotent consumers.
5. **The server decides money and status.** Prices, payable amounts, payment success and authorization are never taken from the frontend.
6. **Snapshots preserve contracts.** Quotes, policies and claims store the values they were based on.
7. **Same code everywhere.** Local, Docker and Azure differ only in environment variables and injected adapters (storage, payment, email/SMS).
8. **Every rule is testable.** Each requirement traces to a spec ID, then to code, then to a test.

## 3. System context

```mermaid
flowchart TB
    cust(["Customer<br/>browser / mobile"])
    staff(["Staff<br/>Admin · Underwriter · Claims Officer · Super Admin"])

    subgraph IF["InsureFlow platform"]
        cp["Client Portal"]
        ap["Admin Portal"]
        core["API Gateway + 10 microservices"]
    end

    pay["Payment provider<br/>Mock now · Razorpay later"]
    mail["Email provider<br/>Mock now"]
    sms["SMS provider<br/>Mock now"]
    blob["File storage<br/>Local FS · Azure Blob"]

    cust --> cp --> core
    staff --> ap --> core
    core --> pay
    pay -. "webhook (verified server-side)" .-> core
    core --> mail
    core --> sms
    core --> blob
```

## 4. Container view

```mermaid
flowchart LR
    subgraph FE["Frontends"]
        CP["Client Portal<br/>React · :5173"]
        AP["Admin Portal<br/>React · :5174"]
    end

    GW["API Gateway :8000<br/>routing · JWT · coarse RBAC<br/>rate limit · correlation ID<br/>dashboard aggregation"]

    CP --> GW
    AP --> GW

    subgraph SVC["Business services"]
        AUTH["Auth :8001"]
        CUS["Customer :8002"]
        PRD["Product :8003"]
        QUO["Quotation :8004"]
        POL["Policy :8005"]
        PAY["Payment :8006"]
        CLM["Claims :8007"]
        DOC["Document :8008"]
        NOT["Notification :8009"]
        AUD["Audit :8010"]
        AST["Assistant :8011<br/>(RAG: help widget + knowledge base)"]
    end

    GW --> AUTH & CUS & PRD & QUO & POL & PAY & CLM & DOC & NOT & AUD & AST
    AST -->|"public plan catalogue"| PRD
    AST -->|"PDFs (private)"| BLOB[("Azure Blob Storage")]
    AST -->|"hybrid search"| SRCH[("Azure AI Search")]
    AST -->|"chat + embeddings"| AOAI(["Azure OpenAI / Foundry"])

    QUO -->|"plans, rating rules"| PRD
    POL -->|"quote snapshot"| QUO
    POL -->|"KYC status"| CUS
    PAY -->|"payable amount"| POL
    POL -->|"verify payment"| PAY
    CLM -->|"eligibility"| POL
    DOC -->|"ownership check"| POL
    DOC -->|"ownership check"| CLM

    MQ{{"RabbitMQ<br/>insureflow.events"}}
    AUTH & CUS & POL & PAY & CLM & DOC & AST -.->|"outbox relay"| MQ
    MQ -.-> CUS & POL & PAY & DOC & NOT & AUD

    PG[("PostgreSQL<br/>11 databases")]
    SVC --- PG
```

Solid arrows are synchronous HTTP calls; dotted arrows are asynchronous events.

## 5. Service catalogue

| Service | Port | Database | Main API resources (`/api/v1`) | Publishes | Consumes |
|---|---|---|---|---|---|
| **API Gateway** | 8000 | – | proxies all routes · `/health`, `/health/services`, `/admin/dashboard` | – | – |
| **Auth** | 8001 | `auth_db` | `/auth/register`, `/auth/verify-email`, `/auth/customer/login`, `/auth/staff/login`, `/auth/mfa/*`, `/auth/refresh`, `/auth/logout`, `/auth/password/*`, `/users` (staff mgmt), `/roles`, `/.well-known/jwks.json`, `/auth/service-token` | CustomerRegistered, UserActivated, UserDeactivated, PasswordResetRequested, StaffUserCreated | – |
| **Customer** | 8002 | `customer_db` | `/customers/me`, `/customers/me/addresses`, `/customers/me/nominees`, `/customers/me/family-members`, `/customers/me/kyc`, `/customers` (staff), `/customers/{id}/kyc` (staff) | KycSubmitted, KycVerified, KycRejected | CustomerRegistered, DocumentVerified, UserDeactivated, PolicyActivated |
| **Product** | 8003 | `product_db` | `/categories`, `/products`, `/plans`, `/plans/{id}`, `/plans/compare`, `/plans/{id}/rating-tables` (staff, versioned), `/tax-settings` (staff) | ProductPublished, ProductDeactivated | – |
| **Quotation** | 8004 | `quotation_db` | `/quotes` (create/list), `/quotes/{id}`, `/quotes/renewal` | QuoteGenerated | – |
| **Policy** | 8005 | `policy_db` | `/applications`, `/applications/{id}/submit`, `/applications/{id}/respond`, `/applications/{id}/assign`, `/applications/{id}/decision`, `/policies`, `/policies/{id}`, `/policies/{id}/eligibility`, `/policies/{id}/renew`, `/policies/{id}/cancellation`, `/policies/{id}/payable` | ApplicationSubmitted, ApplicationApproved, ApplicationRejected, AdditionalInformationRequested, PolicyCreated, PolicyActivated, PolicyActivationBlocked, PolicyRenewalDue, PolicyRenewed, PolicyCancelled, PolicyCreationFailed | PaymentSucceeded, PaymentFailed, KycVerified, DocumentUploaded |
| **Payment** | 8006 | `payment_db` | `/payments` (Idempotency-Key header), `/payments/{id}`, `/payments/{id}/verify`, `/payments/webhooks/{provider}`, `/refunds`, `/payments/{id}/receipt` | PaymentInitiated, PaymentSucceeded, PaymentFailed, RefundProcessed | PolicyCancelled, PolicyCreationFailed |
| **Claims** | 8007 | `claims_db` | `/claims`, `/claims/{id}`, `/claims/{id}/assign`, `/claims/{id}/request-info`, `/claims/{id}/respond`, `/claims/{id}/decision`, `/claims/{id}/settlement` | ClaimSubmitted, ClaimInfoRequested, ClaimApproved, ClaimRejected, ClaimSettled | DocumentUploaded, PolicyCancelled |
| **Document** | 8008 | `document_db` | `/documents` (upload; duplicate check BR-D-04), `/documents/{id}`, `/documents/{id}/download-link`, `/documents/{id}/verify`, `/documents/{id}/reject`. Files via `insureflow_common.storage`: local folder or private Azure Blob containers per category (customer / claim / generated policy), managed identity (BR-D-05, ADR-018) | DocumentUploaded, DocumentVerified, DocumentRejected, PolicyDocumentGenerated | PolicyActivated, PolicyRenewed |
| **Notification** | 8009 | `notification_db` | `/notifications/me`, `/notifications/{id}/read`, `/notifications/me/read-all`, `/notification-templates` (staff) | – | almost all events |
| **Audit** | 8010 | `audit_db` | `/audit-records` (search, staff), `/audit-records/export`, `POST /internal/audit-records` (service token only) | – | all events |
| **Assistant** | 8011 | `assistant_db` | `POST /assistant/ask` (public, own rate limit): help widget, RAG over help articles + public `/plans` (ADR-015, ADR-016) · `POST /assistant/chat`, `/assistant/conversations` (signed-in users): RAG over uploaded PDF/DOCX with document/page/version citations and saved conversations (Client Portal *AI Assistant*, Admin Portal *AI Knowledge Assistant*) · `/assistant/documents` (`knowledge:manage`): upload, metadata, allowed staff roles, replace file, re-index, re-index all, delete. Background ingestion worker (database work queue); Azure Blob + Azure AI Search + Microsoft Foundry (gpt-oss-20b for answers, a separate embedding deployment) through the `llm` provider layer, or local fallbacks (ADR-017, ADR-018, RAG_IMPLEMENTATION.md) | KnowledgeDocumentUploaded, KnowledgeDocumentUpdated, KnowledgeDocumentIndexed, KnowledgeDocumentIndexingFailed, KnowledgeDocumentDeleted | – |

| **Agent** (ADR-021) | 8012 | `agent_db` | `POST /ai/chat` (LangGraph supervisor → Customer Support / Document Verification / Claims Analysis agents), `/ai/conversations`, `POST /ai/documents/verify`, `/ai/documents/{id}/verification`, `POST /ai/claims/analyze` and `/ai/claims/{id}/analysis` (claims staff), `GET /ai/health` (public). Read-only tools over the other services' APIs with the caller's JWT; never decides (Client Portal *AI Assistant*, Admin Portal *AI Claims Assistant*) | DocumentAiVerificationCompleted, ClaimAiAnalysisCompleted | DocumentUploaded (automatic checks) |

Every service also exposes `/health/live`, `/health/ready` (checks DB and broker) and `/internal/stats` (service token only).

## 6. Inside a microservice

All services follow one template, so any service can be read and tested the same way. As built, the layers are modules rather than packages (smaller services did not need folders).

```mermaid
flowchart TB
    R["api/ – FastAPI routers<br/>HTTP only: parse, auth dependency, status codes"]
    S["schemas/ – Pydantic v2 request/response models"]
    D["domain/ – business rules, state machines, pricing<br/>pure Python, no I/O"]
    SV["services/ – use cases<br/>one transaction per command, writes outbox"]
    RP["repositories/ – SQLAlchemy 2 queries"]
    M["models/ – ORM tables"]
    C["clients/ – HTTPX clients to other services"]
    E["events/ – publishers, consumers, schemas"]
    A["adapters/ – storage, payment, email, SMS interfaces"]

    R --> S
    R --> SV
    SV --> D
    SV --> RP --> M
    SV --> C
    SV --> E
    SV --> A
```

```text
backend/policy-service/
├── policy_service/
│   ├── main.py        # create_application(...) factory: routers, handlers, scheduler
│   ├── config.py      # pydantic-settings, reads backend/policy-service/.env
│   ├── db.py          # this service's own Base + outbox/inbox/sequence tables
│   ├── models.py      # SQLAlchemy models
│   ├── schemas.py     # Pydantic request/response models (camelCase)
│   ├── domain.py      # pure rules (term dates, refunds, renewal window)
│   ├── service.py     # use cases, authorization, record_event(...)
│   ├── routes.py      # thin FastAPI routers (public + /internal)
│   └── handlers.py    # event consumers
├── migrations/        # Alembic (own history, own database)
├── tests/
├── alembic.ini · requirements.txt · .env.example · pyproject.toml (pytest)
```

**Shared library `libs/insureflow-common`** (installed as a package, versioned). It holds only technical plumbing and **no business models and no DB access to other services**:
- JWT verification via JWKS, and permission dependencies
- correlation-ID middleware and JSON structured logging
- standard error envelope and exception handlers
- event envelope model, outbox table mixin and relay, idempotent consumer base, RabbitMQ topology declaration
- HTTPX client factory (timeouts, retries, service-token injection)
- health-check helpers

## 7. Data architecture

### 7.1 Ownership

```mermaid
flowchart LR
    subgraph PG["PostgreSQL server"]
        a[("auth_db<br/>role auth_svc")]
        b[("customer_db<br/>role customer_svc")]
        c[("product_db<br/>role product_svc")]
        d[("quotation_db<br/>role quotation_svc")]
        e[("policy_db<br/>role policy_svc")]
        f[("payment_db<br/>role payment_svc")]
        g[("claims_db<br/>role claims_svc")]
        h[("document_db<br/>role document_svc")]
        i[("notification_db<br/>role notification_svc")]
        j[("audit_db<br/>role audit_svc<br/>INSERT/SELECT only")]
    end
```

- `REVOKE CONNECT ... FROM PUBLIC` on every database. Each role connects only to its own.
- Cross-service references are plain UUID columns with an index, with **no foreign key**: `customer_id`, `policy_id`, `document_id` and so on.
- Every service database contains `outbox_events` and `processed_events`.

### 7.2 Identity across services

`auth.users.id` is the single identity. The same UUID is used as `customer.customers.id` (created by consuming `CustomerRegistered`) and as `customer_id` everywhere else.

### 7.3 Core entity models (main tables)

**Policy service**

```mermaid
erDiagram
    APPLICATION ||--o{ APPLICATION_MEMBER : covers
    APPLICATION ||--o{ UNDERWRITING_DECISION : has
    APPLICATION ||--o{ INFO_REQUEST : has
    APPLICATION ||--o| POLICY : becomes
    POLICY ||--|{ POLICY_TERM : has
    POLICY ||--o{ POLICY_EVENT_HISTORY : logs
    POLICY ||--o| CANCELLATION_REQUEST : may_have

    APPLICATION {
        uuid id PK
        string application_no UK
        uuid customer_id
        uuid plan_id
        uuid quote_id
        jsonb quote_snapshot
        string status
        uuid assigned_underwriter_id
        timestamptz submitted_at
        timestamptz approval_expires_at
    }
    APPLICATION_MEMBER {
        uuid id PK
        uuid application_id FK
        string relationship
        date date_of_birth
        jsonb health_declaration
    }
    UNDERWRITING_DECISION {
        uuid id PK
        uuid application_id FK
        string decision
        string reason
        uuid decided_by
        timestamptz decided_at
    }
    INFO_REQUEST {
        uuid id PK
        uuid application_id FK
        string message
        string status
    }
    POLICY {
        uuid id PK
        string policy_no UK
        uuid application_id UK
        uuid customer_id
        string status
        numeric sum_insured
    }
    POLICY_TERM {
        uuid id PK
        uuid policy_id FK
        int term_no
        date start_date
        date end_date
        numeric premium_total
        uuid payment_id UK
        string status
    }
    POLICY_EVENT_HISTORY {
        uuid id PK
        uuid policy_id FK
        string event
        uuid actor_id
        timestamptz at
    }
    CANCELLATION_REQUEST {
        uuid id PK
        uuid policy_id FK
        string status
        numeric refund_amount
    }
```

**Payment service**

```mermaid
erDiagram
    PAYMENT ||--o{ PAYMENT_ATTEMPT : has
    PAYMENT ||--o{ REFUND : may_have
    PAYMENT ||--o{ GATEWAY_WEBHOOK_LOG : receives

    PAYMENT {
        uuid id PK
        string idempotency_key UK
        uuid customer_id
        string purpose
        uuid reference_id
        numeric amount
        string currency
        string status
        string provider
        string provider_order_id UK
    }
    PAYMENT_ATTEMPT {
        uuid id PK
        uuid payment_id FK
        string provider_payment_id
        string status
        timestamptz verified_at
    }
    REFUND {
        uuid id PK
        uuid payment_id FK
        numeric amount
        string reason
        string status
        uuid approved_by
    }
    GATEWAY_WEBHOOK_LOG {
        uuid id PK
        uuid payment_id FK
        string provider_event_id UK
        boolean signature_valid
        jsonb payload_redacted
    }
```

**Claims service**

```mermaid
erDiagram
    CLAIM ||--o{ CLAIM_STATUS_HISTORY : logs
    CLAIM ||--o{ CLAIM_INFO_REQUEST : has
    CLAIM ||--o{ CLAIM_DOCUMENT_LINK : has
    CLAIM ||--o| CLAIM_DECISION : has
    CLAIM ||--o| SETTLEMENT : has

    CLAIM {
        uuid id PK
        string claim_no UK
        uuid policy_id
        uuid customer_id
        uuid insured_member_id
        jsonb policy_snapshot
        date incident_date
        numeric claimed_amount
        string status
        uuid assigned_officer_id
    }
    CLAIM_STATUS_HISTORY {
        uuid id PK
        uuid claim_id FK
        string from_status
        string to_status
        uuid actor_id
        timestamptz at
    }
    CLAIM_INFO_REQUEST {
        uuid id PK
        uuid claim_id FK
        string message
        string status
    }
    CLAIM_DOCUMENT_LINK {
        uuid claim_id FK
        uuid document_id
    }
    CLAIM_DECISION {
        uuid id PK
        uuid claim_id FK
        string decision
        numeric approved_amount
        uuid decided_by
        uuid co_approved_by
    }
    SETTLEMENT {
        uuid id PK
        uuid claim_id FK
        numeric amount
        string reference_no
        date settled_on
    }
```

Full schemas for every service (Auth, Customer, Product, Quotation, Document, Notification, Audit), with indexes and constraints, are written in Phase 2 in `specs/database-design.md`.

### 7.4 Integrity rules enforced by the database

- `policies.application_id UNIQUE` means one policy per application, even if `PaymentSucceeded` is delivered twice.
- `policy_terms.payment_id UNIQUE` means a payment can't fund two terms.
- `payments.idempotency_key UNIQUE` means a double-clicked Pay creates one payment.
- `processed_events.event_id PRIMARY KEY` means a duplicate event is ignored.
- `CHECK` constraints keep amounts ≥ 0, `approved_amount ≤ claimed_amount` and `end_date > start_date`.
- Status columns use `CHECK (status IN (...))`, mirrored by Python enums.

## 8. Domain state machines

**Application**

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED : customer submits
    DRAFT --> WITHDRAWN : customer withdraws
    SUBMITTED --> UNDER_REVIEW : underwriter assigned
    UNDER_REVIEW --> INFO_REQUESTED : request info
    INFO_REQUESTED --> UNDER_REVIEW : customer responds
    UNDER_REVIEW --> APPROVED
    UNDER_REVIEW --> REJECTED
    APPROVED --> PAID : PaymentSucceeded
    APPROVED --> EXPIRED : 15 days, unpaid
    PAID --> CONVERTED : policy created
    REJECTED --> [*]
    EXPIRED --> [*]
    WITHDRAWN --> [*]
    CONVERTED --> [*]
```

**Policy**

```mermaid
stateDiagram-v2
    [*] --> PENDING_ACTIVATION : created after payment
    PENDING_ACTIVATION --> ACTIVE : KYC verified
    ACTIVE --> CANCELLATION_REQUESTED : customer requests
    CANCELLATION_REQUESTED --> ACTIVE : request rejected
    CANCELLATION_REQUESTED --> CANCELLED : approved, refund issued
    ACTIVE --> ACTIVE : renewed, new term
    ACTIVE --> EXPIRED : end date passed, not renewed
    EXPIRED --> [*]
    CANCELLED --> [*]
```

`PENDING_ACTIVATION` exists because of assumption A3: a customer may pay before KYC is verified. Activation happens automatically when `KycVerified` arrives.

**Claim** (statuses from the spec, plus the transitions)

```mermaid
stateDiagram-v2
    [*] --> SUBMITTED
    SUBMITTED --> UNDER_REVIEW : officer assigned
    UNDER_REVIEW --> ADDITIONAL_INFO_REQUIRED
    ADDITIONAL_INFO_REQUIRED --> UNDER_REVIEW : customer responds
    UNDER_REVIEW --> APPROVED
    UNDER_REVIEW --> REJECTED
    APPROVED --> SETTLEMENT_PENDING
    SETTLEMENT_PENDING --> SETTLED : settlement recorded
    REJECTED --> [*]
    SETTLED --> [*]
```

**Payment**

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PENDING : order created at provider
    PENDING --> SUCCEEDED : verified server-side
    PENDING --> FAILED : provider failure or timeout
    FAILED --> PENDING : retry, same idempotency key
    SUCCEEDED --> PARTIALLY_REFUNDED
    SUCCEEDED --> REFUNDED
    PARTIALLY_REFUNDED --> REFUNDED
```

KYC and Document follow `PENDING → VERIFIED | REJECTED` (a rejected item can be re-uploaded as a new pending one).

## 9. Event architecture

### 9.1 Topology

```mermaid
flowchart LR
    P1["Producer service<br/>business txn + outbox row"] --> R["Outbox relay<br/>publisher confirms"]
    R --> X{{"insureflow.events<br/>topic exchange, durable"}}
    X -->|"bindings"| Q["notification.events<br/>durable queue"]
    Q --> C["Consumer<br/>idempotent handler"]
    C -->|"fail, retries left"| RQ["notification.events.retry<br/>TTL 10s / 60s / 5m"]
    RQ -->|"TTL expired"| X
    C -->|"retries exhausted or poison"| DLX{{"insureflow.dlx"}}
    DLX --> DLQ["notification.events.dlq"]
    DLQ -. "inspect · replay script" .-> OPS(["Operator"])
```

Every consuming service has the same trio of queues: `<svc>.events`, `<svc>.events.retry` and `<svc>.events.dlq`. Messages are persistent (`delivery_mode=2`), consumers use manual ack with `prefetch=10`, and a message is acked only after its handler's DB transaction commits.

### 9.2 Envelope (version 1)

```json
{
  "event_id": "7f3c…", "event_type": "ApplicationApproved", "event_version": 1,
  "occurred_at": "2026-12-01T09:00:00Z", "producer": "policy-service",
  "correlation_id": "c1a9…", "causation_id": "b22e…",
  "actor": {"user_id": "…", "role": "UNDERWRITER"},
  "payload": {"application_id": "…", "customer_id": "…", "approval_expires_at": "…"}
}
```

Routing key: `<domain>.<entity>.<action>.v<version>`, e.g. `policy.application.approved.v1`. Breaking changes publish a `v2` alongside `v1` until all consumers migrate. Payloads contain IDs, statuses and amounts only. **No health, KYC or contact details go on the bus**: consumers fetch what they need through APIs with service tokens.

### 9.3 Event catalogue

> Design-time list. The authoritative, generated list (actual producers, consumers and example payloads) is specs/event-contracts.md.

| Event | Producer | Consumers |
|---|---|---|
| CustomerRegistered | Auth | Customer, Notification, Audit |
| UserActivated / UserDeactivated | Auth | Customer, Notification, Audit |
| PasswordResetRequested | Auth | Notification, Audit |
| StaffUserCreated | Auth | Notification, Audit |
| KycSubmitted | Customer | Notification, Audit |
| KycVerified / KycRejected | Customer | Policy, Notification, Audit |
| QuoteGenerated | Quotation | Audit |
| ProductPublished / ProductDeactivated | Product | Audit |
| ApplicationSubmitted | Policy | Notification, Audit |
| AdditionalInformationRequested | Policy | Notification, Audit |
| ApplicationApproved / ApplicationRejected | Policy | Notification, Audit |
| PaymentInitiated | Payment | Audit |
| PaymentSucceeded | Payment | Policy, Notification, Audit |
| PaymentFailed | Payment | Policy, Notification, Audit |
| PolicyCreated | Policy | Audit |
| PolicyActivated | Policy | Document, Customer, Notification, Audit |
| PolicyActivationBlocked | Policy | Notification, Audit |
| PolicyCreationFailed | Policy | Payment (auto-refund), Notification, Audit |
| PolicyRenewalDue | Policy | Notification, Audit |
| PolicyRenewed | Policy | Document, Notification, Audit |
| PolicyCancelled | Policy | Payment (refund), Claims, Notification, Audit |
| RefundProcessed | Payment | Notification, Audit |
| ClaimSubmitted | Claims | Notification, Audit |
| ClaimInfoRequested | Claims | Notification, Audit |
| ClaimApproved / ClaimRejected / ClaimSettled | Claims | Notification, Audit |
| DocumentUploaded | Document | Customer, Policy, Claims, Audit |
| DocumentVerified / DocumentRejected | Document | Customer, Notification, Audit |
| PolicyDocumentGenerated | Document | Notification, Audit |

## 10. Key flows

### 10.1 Login, token refresh and request authorization

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant FE as Portal
    participant GW as Gateway
    participant AU as Auth
    participant S as Any service

    U->>FE: email + password
    FE->>GW: POST /auth/customer/login
    GW->>AU: forward
    AU->>AU: Argon2id verify, lockout check
    AU-->>FE: access JWT (15 min) + refresh cookie (HttpOnly, per-portal name)
    FE->>GW: GET /policies (Bearer access JWT)
    GW->>GW: verify signature via cached JWKS, check route policy
    GW->>S: forward + X-Correlation-ID
    S->>S: verify JWT again, check permission + ownership
    S-->>FE: 200 data
    Note over FE,AU: on 401 expired
    FE->>GW: POST /auth/refresh (cookie)
    GW->>AU: forward
    AU->>AU: rotate refresh token (reuse of an old one revokes the whole family)
    AU-->>FE: new access JWT + new refresh cookie
```

### 10.2 Insurance purchase

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant QUO as Quotation
    participant PRD as Product
    participant POL as Policy
    participant UW as Underwriter
    participant PAY as Payment
    participant PG as Mock gateway
    participant MQ as RabbitMQ
    participant DOC as Document

    C->>QUO: POST /quotes (plan, members, sum insured)
    QUO->>PRD: GET plan + active rating table vN
    QUO-->>C: quote Q (breakdown, valid 30 days)
    C->>POL: POST /applications (quote Q, declarations)
    POL->>QUO: GET /quotes/Q (owner + validity check)
    POL->>POL: store quote_snapshot, status SUBMITTED
    POL-->>MQ: ApplicationSubmitted
    UW->>POL: POST /applications/A/decision APPROVE
    POL-->>MQ: ApplicationApproved
    C->>PAY: POST /payments {application A} Idempotency-Key K
    PAY->>POL: GET /policies/payable?application=A
    POL-->>PAY: amount from snapshot (approved, not expired)
    PAY->>PG: create order
    PAY-->>C: checkout details
    C->>PG: pay (mock)
    PG-->>PAY: callback / webhook
    PAY->>PG: fetch status + verify signature
    PAY-->>MQ: PaymentSucceeded
    MQ-->>POL: PaymentSucceeded
    POL->>POL: approved? amount equal? → create policy + term 1
    alt KYC verified
        POL-->>MQ: PolicyCreated, PolicyActivated
    else KYC pending
        POL-->>MQ: PolicyCreated, PolicyActivationBlocked
        Note over POL: activates later on KycVerified
    end
    MQ-->>DOC: PolicyActivated → generate PDF
    DOC-->>MQ: PolicyDocumentGenerated
```

### 10.3 Duplicate payment protection

```mermaid
sequenceDiagram
    autonumber
    participant FE as Portal
    participant PAY as Payment
    participant DB as payment_db

    FE->>PAY: POST /payments, Idempotency-Key K
    PAY->>DB: INSERT payment (key K UNIQUE)
    DB-->>PAY: ok
    PAY-->>FE: 201 payment P
    FE->>PAY: POST /payments, Idempotency-Key K (double click / retry)
    PAY->>DB: INSERT payment (key K)
    DB-->>PAY: unique violation
    PAY->>DB: SELECT payment by key K
    PAY-->>FE: 200 same payment P (no new transaction)
```

The same key with a **different** request body returns `409 Conflict`.

### 10.4 Claim processing

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant CLM as Claims
    participant POL as Policy
    participant DOC as Document
    actor O as Claims officer
    participant MQ as RabbitMQ

    C->>CLM: POST /claims (policy, member, incident date, amount)
    CLM->>POL: GET /policies/P/eligibility?member&date
    POL-->>CLM: eligible, remaining sum insured, snapshot
    CLM->>CLM: save SUBMITTED + policy_snapshot
    CLM-->>MQ: ClaimSubmitted
    C->>DOC: upload bills (owner_type=CLAIM)
    DOC-->>MQ: DocumentUploaded → Claims links it
    O->>CLM: assign → UNDER_REVIEW
    O->>CLM: request-info
    CLM-->>MQ: ClaimInfoRequested
    C->>CLM: respond + more documents
    Note over CLM,DOC: AI assessment (ADR-019), background worker
    CLM->>DOC: GET documents + content (service token)
    CLM->>CLM: read / OCR, extract, checks, guarded proposal
    CLM-->>MQ: ClaimAssessmentCompleted (or ClaimInfoRequested if documents are missing)
    O->>CLM: GET /claims/C/assessment (advisory)
    O->>CLM: decision APPROVE amount X (≤ claimed, ≤ remaining); ai_outcome recorded
    CLM-->>MQ: ClaimApproved
    O->>CLM: settlement (reference, date)
    CLM-->>MQ: ClaimSettled
```

### 10.5 Renewal

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Policy scheduler (daily)
    participant POL as Policy
    participant MQ as RabbitMQ
    participant N as Notification
    actor C as Customer
    participant QUO as Quotation
    participant PAY as Payment

    SCH->>POL: find ACTIVE terms ending in 30/15/7 days
    POL-->>MQ: PolicyRenewalDue (once per milestone)
    MQ-->>N: send reminder
    C->>QUO: POST /quotes/renewal (policy P)
    QUO-->>C: renewal quote (current rule version, new ages)
    C->>POL: POST /policies/P/renew (quote)
    C->>PAY: POST /payments purpose=RENEWAL
    PAY-->>MQ: PaymentSucceeded
    MQ-->>POL: create term n+1 from old end date
    POL-->>MQ: PolicyRenewed
```

## 11. Security architecture

### 11.1 Trust boundaries

```mermaid
flowchart LR
    subgraph Public["Untrusted: internet / browser"]
        B["Browsers"]
        WH["Payment provider webhooks"]
    end
    subgraph Edge["Edge"]
        NG["Nginx: TLS, headers, size limits"]
        GW["Gateway: JWT, coarse RBAC, rate limit"]
    end
    subgraph Internal["Private network: never published"]
        S["Services: JWT re-verify, permissions, ownership"]
        DB[("PostgreSQL")]
        MQ[("RabbitMQ")]
    end
    B --> NG --> GW --> S
    WH --> NG
    S --> DB & MQ
```

### 11.2 Controls

| Area | Control |
|---|---|
| Passwords | Argon2id (argon2-cffi), per-user salt, lockout after repeated failures, breached-password-style length and complexity rules |
| Tokens | RS256 access JWT (15 min); key ID rotation via JWKS; refresh tokens opaque, hashed, rotated, family revocation on reuse |
| Staff | Created only by SUPER_ADMIN, TOTP MFA mandatory, separate login endpoint and portal |
| Service-to-service | Short-lived service JWTs (role `SERVICE`) from Auth client-credentials; `/internal/*` routes accept only these |
| Authorization | Gateway coarse rules, plus service-level permission checks **and** ownership filters in every repository query (customers query `WHERE customer_id = :sub`). Foreign records return 404, not 403, to avoid leaking existence |
| Input/output | Pydantic v2 strict models both ways; response models never include internal fields |
| SQL | SQLAlchemy parameterized queries only; no string-built SQL |
| Files | Allow-list (PDF, JPG, PNG), magic-byte check, 10 MB limit, random storage keys, stored outside web root, download via 5-minute signed link after ownership check |
| Payments | No card data stored; server-side verification; webhook signature check; idempotency keys |
| Transport | HTTPS only in prod, HSTS, strict CSP on portals, CORS allow-list per environment |
| Secrets | `.env` (git-ignored) locally; root-only env file or Key Vault on Azure; JWT keys outside repo; `gitleaks` in CI |
| Audit | Synchronous audit for sensitive admin actions (if the audit write fails, the action fails), and event-based audit for everything else; append-only role |
| Data | Health/KYC/financial data classified **Sensitive**: excluded from logs and events, masked in admin lists, access audited |
| Compliance | `docs/compliance-considerations.md` will list relevant Indian considerations (DPDP Act 2023, IRDAI guidelines, RBI payment rules, CERT-In logging). **InsureFlow makes no compliance claim without qualified review.** |

### 11.3 Role → permission matrix (summary)

| Permission | CUSTOMER | UNDERWRITER | CLAIMS_OFFICER | ADMIN | SUPER_ADMIN |
|---|:-:|:-:|:-:|:-:|:-:|
| Own profile, quotes, applications, policies, payments, claims | ✓ | | | | |
| View customers | | ✓ (applicants) | ✓ (claimants) | ✓ | ✓ |
| Verify KYC / documents | | ✓ | ✓ (claim docs) | ✓ | ✓ |
| Decide applications | | ✓ | | ✓ | ✓ |
| Decide claims (assigned) / settle | | | ✓ | ✓ (co-approve) | ✓ |
| Products, plans, rating tables | | | | ✓ | ✓ |
| Refunds, cancellations | | | | ✓ | ✓ |
| Audit logs, reports | | | | ✓ | ✓ |
| Staff users and roles | | | | | ✓ |

## 12. Cross-cutting concerns

| Concern | Standard |
|---|---|
| API style | REST, `/api/v1`, plural nouns, JSON camelCase on the wire (Pydantic alias generator), snake_case in Python |
| Errors | `{"error":{"code":"POLICY_NOT_ELIGIBLE","message":"…","details":[…],"correlationId":"…"}}` with stable codes listed in `specs/api-contracts.md` |
| Pagination | `?page=&pageSize=` (max 100) with `{items,total,page,pageSize}`; filters as query params; sort allow-list |
| Correlation | Gateway creates `X-Correlation-ID` if absent; propagated to HTTP calls, events and every log line |
| Logging | JSON logs (timestamp, level, service, correlationId, userId, route, latency); PII redaction filter; file + console locally |
| Health | `/health/live` (process) and `/health/ready` (DB + broker); gateway `/health/services` |
| Resilience | HTTPX timeouts 3 s/5 s, 2 retries on idempotent GETs with backoff, fail-fast circuit breaker; consumers retry 3× then DLQ |
| Time and money | UTC in storage, IST in UI; `Decimal` in Python, `NUMERIC(14,2)` in DB; rounding half-up at line level |
| Configuration | `pydantic-settings`; every variable documented in `.env.example`; app refuses to start in `prod` with default/missing secrets |
| Numbering | `APP-2026-000123`, `POL-HLT-2026-000045`, `CLM-2026-000010` from per-service DB sequences |
| Frontend | Feature folders, Axios instance with interceptors (token, refresh, correlation ID), React Query for server state, React Hook Form + Zod, shared UI components per portal |

## 13. Deployment views

### 13.1 Local Windows (no Docker): Phases 5–15

```mermaid
flowchart TB
    subgraph PC["Windows PC · VS Code"]
        BR["Browser"]
        subgraph N["Node 22"]
            V1["client-portal (Vite :5173)<br/>proxy /api to :8000"]
            V2["admin-portal (Vite :5174)<br/>proxy /api to :8000"]
        end
        subgraph PY[".venv · Python 3.12 · one uvicorn per service"]
            G["gateway :8000"]
            SS["auth … audit :8001–8010"]
        end
        PGS[("PostgreSQL service :5432<br/>*_db and *_db_test")]
        MQS[("RabbitMQ service :5672 · UI :15672<br/>vhosts insureflow, insureflow_test")]
        FS[("./var/storage")]
    end
    BR --> V1 & V2 --> G --> SS
    SS --> PGS & MQS & FS
```

Run, debug and test instructions are in `DEVELOPMENT_GUIDE.md`.

### 13.2 Docker Compose (optional): Phase 16

```mermaid
flowchart LR
    subgraph Compose["docker compose · network insureflow_net"]
        NGX["nginx :80 published"]
        GWc["gateway"]
        S1["10 service containers"]
        PGc[("postgres + volume pgdata<br/>init script: 10 DBs/roles")]
        MQc[("rabbitmq:management + volume")]
        VOL[("volume documents")]
        STA["static SPA builds<br/>client + admin"]
    end
    NGX -->|"/api"| GWc --> S1
    NGX -->|"/ and /admin"| STA
    S1 --> PGc & MQc & VOL
```

The images are the same code with a different `.env`. `depends_on` with `condition: service_healthy` handles readiness, and migrations run as a one-shot `migrate` container before services start.

### 13.3 Azure Ubuntu VM: Phase 17

```mermaid
flowchart TB
    INET(["Internet"]) --> DNS["DNS: app.domain, admin.domain"]
    DNS --> NSG["Azure NSG<br/>allow 80, 443 · 22 from admin IP only"]
    NSG --> VM
    subgraph VM["Ubuntu VM · Docker Engine + Compose"]
        NG2["Nginx · Let's Encrypt TLS · security headers<br/>serves SPA builds, proxies /api"]
        GW2["gateway"]
        SV2["services ×10 · restart unless-stopped"]
        PG2[("postgres volume")]
        MQ2[("rabbitmq volume")]
        NG2 --> GW2 --> SV2 --> PG2 & MQ2
    end
    SV2 -->|"Managed Identity"| BLOB[("Azure Blob<br/>private container")]
    PG2 -. "nightly pg_dump, 14-day retention" .-> BK[("Blob backups")]
    VM -. "logs, metrics" .-> MON["Azure Monitor agent<br/>or Loki/Grafana"]
```

- **Deploy:** GitHub Actions builds images tagged with the Git SHA and pushes them to a registry (GHCR or ACR). On the VM, `docker compose pull && docker compose up -d` runs as a protected, manually approved job.
- **Rollback:** set the previous SHA tag and run `up -d`. Migrations follow expand → contract, so the previous version still runs against the new schema.
- **Backups:** nightly `pg_dump` per database to Blob, and RabbitMQ definitions exported. A monthly restore test is documented in `DEPLOYMENT_GUIDE.md`.
- **Option:** move PostgreSQL to Azure Database for PostgreSQL Flexible Server later. Only `DATABASE_URL` changes.

## 14. Extensibility

### 14.1 New insurance lines (Life, Vehicle)

```mermaid
flowchart LR
    Q["Quotation service"] --> REG["Rating engine registry"]
    REG --> H["HealthRatingStrategy<br/>(age band × SI × members)"]
    REG -.-> L["LifeRatingStrategy<br/>(age, term, smoker) – later"]
    REG -.-> V["VehicleRatingStrategy<br/>(IDV, CC, zone, NCB) – later"]
    P["Product service"] --> CAT["category: HEALTH | LIFE | VEHICLE"]
    CAT --> SCH["category JSON schema<br/>for risk details & eligibility"]
```

- The **line of business** (`line: HEALTH`) is a field on product, quote, application, policy and claim.
- Line-specific data (insured members, vehicle details, life assured) lives in a validated `risk_details` JSONB column whose schema is selected by line. Common columns stay common.
- Pricing uses a strategy per line, and eligibility and claim rules use the same pattern. Adding Vehicle means a new strategy, a new JSON schema and new UI forms, with no new service and no change to payment, documents, notifications or audit.

### 14.2 AI-ready, not AI-dependent

A later, optional **AI Assist service** would only read through APIs and events and only *suggest*: plan recommendations, document classification/OCR, claim summaries. Every suggestion that touches underwriting or claims needs a human decision, recorded in Audit. Core flows never call it.

## 15. Non-functional targets (single VM, initial)

| Attribute | Target |
|---|---|
| Latency | p95 < 300 ms for reads, < 800 ms for writes through the gateway (excluding PDF generation) |
| Throughput | 50 concurrent users, 20 req/s sustained on a 4 vCPU / 16 GB VM |
| Availability | 99.5% monthly (single VM; automatic container restarts) |
| Recovery | RPO 24 h (nightly dumps), RTO 4 h, documented restore |
| Event delay | 95% of events consumed within 5 s |
| Security | 0 high/critical findings in Bandit / pip-audit / npm audit at release |
| Quality | ≥ 80% line coverage on `domain/` and `services/` layers; all acceptance scenarios automated |
| Accessibility | WCAG 2.1 AA for both portals (keyboard navigation, contrast, labels) |

## 16. Architecture decision records

Each decision gets its own file in `docs/adr/`.

| ADR | Decision | Main reason |
|---|---|---|
| 001 | Database per service, one Postgres server, role-isolated | Real ownership without 10 servers |
| 002 | RS256 JWT + JWKS; services re-verify | No shared secret; defense in depth |
| 003 | Topic exchange + per-service queues + TTL retry + DLQ | Simple, observable, standard RabbitMQ |
| 004 | Transactional outbox in every producer | No lost events after commit |
| 005 | Policy service orchestrates purchase (no separate saga service) | Fewer moving parts; Policy owns the lifecycle |
| 006 | Snapshots for quotes, policies and claims | Contracts don't change when products change |
| 007 | Shared `insureflow-common` for plumbing only | Consistency without coupling business models |
| 008 | Hyphenated service folders, run with `--app-dir` | Readable names; Python import works |
| 009 | One shared venv locally, per-service requirements | Practical on Windows; Docker/CI keep isolation |
| 010 | Gateway dashboard aggregation via `/internal/stats` | Avoids an extra reporting service for now |
| 011 | Line-of-business strategy + JSONB risk details | Life/Vehicle without new services |
| 012 | Storage/payment/notification adapters chosen by config | Same code local, Docker and Azure |
| 015-017 | Assistant service: help widget, Azure OpenAI/Blob, knowledge-base RAG with Azure AI Search | See the ADR files |
| 018 | Microsoft Foundry LLM layer (gpt-oss-20b, any endpoint shape) + shared Blob storage adapters | Model/provider is configuration; one private storage implementation |
| 019 | AI claim assessment inside claims-service: documents -> extraction -> deterministic checks -> guarded proposal; officer decides | Faster, consistent claim review without taking the decision away from a human |
| 020 | AI KYC validation inside customer-service: ID reading, rule checks, fraud flags, guarded recommendation, automatic re-upload request; underwriter decides | Instant feedback for customers, faster and safer KYC review |
| 021 | Multi-agent `agent-service` (port 8012): Customer Support, Document Verification and Claims Analysis agents coordinated by a LangGraph supervisor; read-only tools with the caller's JWT; never decides | AI help for customers and claims officers without duplicating services or moving decisions away from people |

## 17. Risks and open items

| Risk / item | Mitigation |
|---|---|
| 11 processes plus brokers on one Windows laptop are heavy | `start-all.ps1 -Only auth,customer,…` to run a subset; services start in about 1–2 s each |
| Eventual consistency confuses users (e.g. "paid but no policy yet") | UI shows "Processing payment…" and polls policy status; target < 5 s |
| Single VM is a single point of failure | Accepted for this phase; backups and documented restore; path to managed DB |
| Rating rules are synthetic | Clearly labelled "illustrative" in UI and docs (spec requirement) |
| Regulatory interpretation | Documented as considerations only; qualified review required before real use |
| Assumptions A1–A10 may differ from your intent | Confirm or change them before Phase 2 |

---

**Next (after approval): Phase 2.** Write the SDD specifications in `specs/`: requirements, business rules (from A1–A10), user stories with IDs, acceptance criteria, API contracts per endpoint, full database design, event schemas, security requirements, testing strategy and deployment requirements.


## 18. Implementation notes (as built)

| Topic | Phase 1 draft | As built | Why |
|---|---|---|---|
| Service layout | `api/`, `domain/`, `services/` packages | One module per layer (`routes.py`, `domain.py`, `service.py`, ...) | Simpler for services of this size; same separation |
| Sensitive admin audit | Synchronous call to Audit | Outbox event in the same transaction; audit table append-only via DB trigger | Atomic with the action, no lost audit if Audit is down (ADR-013) |
| Contact data on the bus | No contact details in events | Identity events carry name/email/phone; health/KYC never do | Notification needs a recipient directory without reading Auth's DB (ADR-014) |
| KYC check at activation | Policy calls Customer | Policy keeps a KYC projection from Kyc* events, falls back to an internal API call | Fewer synchronous dependencies in event handlers |
| Customer profile creation | From CustomerRegistered | From the event, or lazily on first `/customers/me` | Works even before the event is delivered |
| Run command | `uvicorn backend.auth_service.main:app` | `uvicorn auth_service.main:create_application --factory --app-dir backend/auth-service` | Hyphenated folders + injectable app factory (ADR-008) |
| Extra events | - | EmailVerificationRequested, PasswordChanged, UserLoggedIn/LoginFailed, UserRolesChanged, CustomerProfileUpdated, RatingTablePublished, ApplicationAssigned/InfoProvided/Withdrawn, PolicyCancellationRequested/Rejected, PolicyExpired, ClaimAssigned/InfoProvided/SettlementInitiated, DocumentRejected | Full audit trail and notifications |
| Settlement | Recorded | Two steps: initiate (SETTLEMENT_PENDING) then complete with reference; no money moves | Matches the spec's claim statuses |
| Renewal grace | - | Renewal allowed up to 30 days after expiry; new term starts today if renewed late | Practical continuity |
| AI and file storage (ADR-018) | - | `assistant_service/llm`: `ChatModel`/`Embedder` interfaces, Foundry adapters over httpx for every Foundry endpoint shape; `insureflow_common.storage` shared by document and assistant services; per-category private containers | Provider can change without touching retrieval; one storage implementation |
| Tests | - | Real PostgreSQL per service; in-memory broker implementing the same topic semantics; in-process E2E through the gateway | Fast, deterministic, no Docker needed |

Generated references (always current): API_DOCUMENTATION.md, specs/api-contracts.md, specs/database-design.md, specs/event-contracts.md.

### RAG with Microsoft Foundry and Azure Blob Storage (ADR-018)

```mermaid
flowchart LR
    CP[Client Portal<br/>AI Assistant] --> GW[API Gateway :8000]
    AP[Admin Portal<br/>AI Knowledge Assistant / Knowledge Base] --> GW
    GW --> AS[assistant-service :8011<br/>RAG service]
    GW --> DS[document-service :8008]
    AS -->|chunks, documents, conversations, work queue| ADB[(assistant_db)]
    AS -->|originals| RAG[(Blob: rag-knowledge-base)]
    AS -->|hybrid search| SRCH[(Azure AI Search)]
    AS -->|llm.Embedder| EMB[Foundry embedding deployment]
    AS -->|llm.ChatModel| LLM[Foundry gpt-oss-20b]
    DS --> DDB[(document_db)]
    DS --> CUST[(Blob: customer-documents)]
    DS --> CLM[(Blob: claim-documents)]
    DS --> POL[(Blob: generated-policy-documents)]
```

- Query: authenticate (token) -> audiences + staff roles -> embed question -> hybrid search -> re-check every hit in
  `assistant_db` (audience, live revision, allowed roles) -> gpt-oss-20b with fenced excerpts -> keep only valid `[S#]`
  citations (else quote the best excerpt) -> answer with document name, page and version.
- Ingestion: upload -> validate (PDF/DOCX by content, size, duplicate) -> private blob -> row + outbox event -> worker
  (database queue) -> extract (pypdf / DOCX / optional OCR) -> chunk per page -> embed -> index -> INDEXED.
- Customer KYC, medical and claim files stay in document-service; they are never embedded or indexed. assistant-service
  reads no other service's database.

