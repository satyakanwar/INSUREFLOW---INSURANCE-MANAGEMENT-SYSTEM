# InsureFlow – Architecture Overview (Phase 0 draft, for review)

> Status: **DRAFT – awaiting your answers to the clarification questions.**
> After approval this becomes `ARCHITECTURE.md` + `context/architecture-context.md` (Phase 1).
> Nothing here has been implemented yet.

---

## 1. System at a glance

- **2 frontends**: Client Portal (`:5173`) and Admin Portal (`:5174`). Both are React + TS + Vite and talk **only** to the API Gateway.
- **1 API Gateway** (`:8000`). It routes requests, verifies JWTs, applies coarse role checks, rate limiting and correlation IDs. It contains **no business logic**.
- **10 business microservices** (`:8001–8010`). Each one owns its own PostgreSQL database.
- **RabbitMQ** carries asynchronous business events. Each producer uses a transactional outbox, and every consumer is idempotent.
- **Document storage** goes through a `StorageBackend` interface. It uses `LocalFileStorage` in development and `AzureBlobStorage` in production.
- **Pluggable providers**: `PaymentGateway` (Mock to Razorpay), `EmailProvider` / `SmsProvider` (Mock to real).

## 2. Architecture diagram

```mermaid
flowchart LR
    subgraph Clients
        CP[Client Portal<br/>React :5173]
        AP[Admin Portal<br/>React :5174]
    end

    CP -->|HTTPS /api| GW
    AP -->|HTTPS /api| GW

    GW[API Gateway :8000<br/>JWT verify · RBAC coarse · rate limit · correlation ID]

    GW --> AUTH[Auth :8001]
    GW --> CUS[Customer :8002]
    GW --> PRD[Product :8003]
    GW --> QUO[Quotation :8004]
    GW --> POL[Policy :8005]
    GW --> PAY[Payment :8006]
    GW --> CLM[Claims :8007]
    GW --> DOC[Document :8008]
    GW --> NOT[Notification :8009]
    GW --> AUD[Audit :8010]

    QUO -- REST: plan & rating rules --> PRD
    POL -- REST: quote snapshot --> QUO
    POL -- REST: payment verify --> PAY
    CLM -- REST: policy eligibility --> POL
    PAY -- REST: payable amount --> POL

    subgraph DB[PostgreSQL :5432 – one database per service]
        d1[(auth_db)] 
        d2[(customer_db)]
        d3[(product_db)]
        d4[(quotation_db)]
        d5[(policy_db)]
        d6[(payment_db)]
        d7[(claims_db)]
        d8[(document_db)]
        d9[(notification_db)]
        d10[(audit_db)]
    end

    AUTH --- d1
    CUS --- d2
    PRD --- d3
    QUO --- d4
    POL --- d5
    PAY --- d6
    CLM --- d7
    DOC --- d8
    NOT --- d9
    AUD --- d10

    MQ{{RabbitMQ<br/>exchange: insureflow.events}}
    AUTH & CUS & POL & PAY & CLM & DOC -- publish via outbox --> MQ
    MQ -- consume --> NOT & AUD & POL & DOC & CUS

    DOC --- FS[(Local FS / Azure Blob)]
    PAY --- PG[Mock Gateway → Razorpay later]
    NOT --- PROV[Mock Email/SMS → real later]
```

## 3. Microservices and responsibilities

| # | Service | Port | Owns (data) | Key responsibilities | Publishes | Consumes |
|---|---|---|---|---|---|---|
| 0 | API Gateway | 8000 | none (stateless) | Routing, JWT verification via JWKS, route→role policy, rate limiting, correlation ID, error envelope, aggregated OpenAPI, health | – | – |
| 1 | Auth | 8001 | users, credentials (Argon2id), roles, permissions, refresh-token families, reset tokens | Register customer, login (customer/staff separate endpoints), refresh rotation with reuse detection, password reset, activate/deactivate, staff creation (SUPER_ADMIN only), JWKS endpoint | CustomerRegistered, UserDeactivated*, PasswordResetRequested* | – |
| 2 | Customer | 8002 | profiles, addresses, nominees, family members, KYC status | Profile CRUD, KYC state machine, insurance-history view (built from events) | KycSubmitted, KycVerified* | CustomerRegistered, DocumentVerified, PolicyActivated (history) |
| 3 | Product | 8003 | categories, products, plans, coverage items, eligibility rules, **versioned** rating tables | Catalogue, search/compare, admin configuration. Rating rules are versioned so old quotes stay reproducible | ProductPublished* | – |
| 4 | Quotation | 8004 | quotes, quote line items, rule version used | Eligibility check, premium = base × factors + loadings − discounts + taxes. Quote ID, expiry, history | QuoteGenerated* | – |
| 5 | Policy | 8005 | applications, underwriting decisions, policies, policy versions/renewals, cancellations | Application lifecycle, underwriting, **purchase orchestration**, policy number generation, activation, renewal, cancellation | ApplicationSubmitted/Approved/Rejected, AdditionalInformationRequested, PolicyCreated/Activated/Renewed/Cancelled | PaymentSucceeded, PaymentFailed, DocumentUploaded |
| 6 | Payment | 8006 | payment intents, transactions, refunds, idempotency keys, gateway webhooks log | Initiate, verify server-side, refunds, idempotency. **No card data ever stored** | PaymentInitiated/Succeeded/Failed, RefundProcessed* | PolicyCancelled (refund eligibility) |
| 7 | Claims | 8007 | claims, claim items, assignments, decisions, settlements | Submit (eligibility via Policy API), assign officer, request info, approve/reject, record settlement | ClaimSubmitted/Approved/Rejected/Settled, ClaimInfoRequested* | DocumentUploaded |
| 8 | Document | 8008 | document metadata, verification status, storage keys, access grants | Upload (type/size/magic-byte check), verification, policy PDF generation, short-lived signed downloads | DocumentUploaded, DocumentVerified, PolicyDocumentGenerated* | PolicyActivated, PolicyRenewed |
| 9 | Notification | 8009 | in-app notifications, delivery log, templates, preferences | Email/SMS/in-app via mock providers, renewal reminder scheduler | – | almost all events |
| 10 | Audit | 8010 | append-only audit records | Records every event and sensitive admin action. Search/filter. No UPDATE/DELETE grants for the app user | – | all events + direct `POST /audit` for synchronous admin actions |

`*` = event I propose adding to the spec's list (see §11).

**Admin dashboard / reports.** The spec does not say which service owns cross-service statistics. Proposal: each service exposes `GET /internal/stats` (counts and sums only, no PII). The gateway provides a single **read-only aggregation route** `/api/admin/dashboard` that fans out in parallel. This is composition, not business logic. The alternative is a separate reporting service fed by events (more work, but better for historical charts).

## 4. Database ownership and relationships

- **One PostgreSQL server locally, ten databases, ten DB roles.** Each role has `CONNECT` on **its own database only** (`REVOKE CONNECT ... FROM PUBLIC`). A service therefore *cannot* query another service's data, even by accident.
- **No cross-database foreign keys.** Cross-service references are stored as opaque UUIDs:
  - `user_id` (Auth) = `customer_id` (Customer). There is one identity, created by Auth and mirrored into Customer by the `CustomerRegistered` event.
  - `quote_id`, `application_id`, `policy_id`, `payment_id`, `claim_id`, `document_id` are referenced across services as UUIDs only.
- **Snapshots, not live joins.** Policy stores a copy of the quote (premium, breakdown, rule version) at application time. Claims stores the policy's sum insured and validity at claim time. Later product edits therefore cannot change issued contracts.
- **Every service DB has two shared tables:**
  - `outbox_events` stores the events to be published, written in the same transaction as the business change.
  - `processed_events` (keyed by `event_id`) gives idempotent consumers.
- **Conventions.** UUID v4 primary keys. `created_at`/`updated_at` stored as `timestamptz` (UTC). Money is stored as `NUMERIC(14,2)` in INR, never float. Soft-delete or deactivation instead of hard delete for business records. There is one Alembic history per service.

## 5. Communication

### 5.1 REST (synchronous)
- Frontend → Gateway → Service. The gateway forwards `Authorization`, `X-Correlation-ID` and `X-Request-ID`.
- Service → service calls use HTTPX with a 3 s connect / 5 s read timeout and 2 retries with backoff, **only for idempotent GETs**. There is a circuit-breaker-style fail-fast. Calls carry a **service token** (client-credentials JWT issued by Auth, role `SERVICE`) rather than the user's token.
- Base URLs come from the environment, e.g. `PRODUCT_SERVICE_URL=http://localhost:8003` locally and `http://product-service:8003` in Docker. No hostnames are in code.
- All APIs are versioned under `/api/v1/...` and use a standard error envelope `{error: {code, message, details, correlation_id}}`.

### 5.2 RabbitMQ (asynchronous)
- One **topic exchange** `insureflow.events` (durable). Routing key = `<domain>.<entity>.<event>.v<version>`, e.g. `policy.application.submitted.v1`.
- One durable queue per consumer service, e.g. `notification.events` and `audit.events`, bound to the keys it needs.
- **Retry:** on failure, the message is republished to `<queue>.retry` (a TTL queue, 10 s → 60 s → 5 min via `x-retry-count`). After the maximum retries it goes to `<queue>.dlq` through the dead-letter exchange `insureflow.dlx`.
- **Envelope (v1):**
  ```json
  {"event_id":"uuid","event_type":"ApplicationSubmitted","event_version":1,
   "occurred_at":"2026-12-01T09:00:00Z","producer":"policy-service",
   "correlation_id":"uuid","causation_id":"uuid|null",
   "actor":{"user_id":"uuid","role":"CUSTOMER"},
   "payload":{...}}
  ```
- **Outbox relay:** a background task in each producer polls `outbox_events` (`FOR UPDATE SKIP LOCKED`), publishes with persistent delivery and publisher confirms, then marks the row as sent. This gives at-least-once delivery, and consumers dedupe on `event_id`.
- Payloads carry **IDs and minimal non-sensitive fields only**. Health or KYC details never go on the bus.

## 6. Authentication and authorization

- **Tokens:** access JWT signed **RS256** (15 min), containing `sub`, `roles`, `perms`, `typ` (customer/staff) and `jti`. Auth publishes its public key at `/.well-known/jwks.json`. The gateway **and** each service verify tokens (defense in depth), and no shared secret is copied around.
- **Refresh tokens:** opaque, 7 days, stored hashed, rotated on every use. Reusing a token revokes the whole family. They are delivered as an `HttpOnly; Secure; SameSite=Strict` cookie, with **different cookie names per portal**. Locally both portals are on `localhost`, and browser cookies are *not* port-isolated, so they would otherwise overwrite each other.
- **Two login endpoints:** `/auth/customer/login` and `/auth/staff/login`. Customer registration always creates the CUSTOMER role. Staff accounts are created only by SUPER_ADMIN. The first SUPER_ADMIN comes from a one-time CLI seed command, not an API.
- **RBAC with permissions.** Roles map to permissions such as `claims:decide`, `applications:underwrite`, `products:write`, `payments:refund` and `users:manage`.
  - The gateway enforces **coarse** rules (e.g. `/api/v1/admin/**` requires a staff token).
  - Services enforce **fine-grained** rules: ownership (a customer only sees their own records) and assignment (e.g. a claims officer decides only claims assigned to them, if you want that, see Q-list).
- **Role → main permissions (proposal):**
  - CUSTOMER: own profile, quotes, applications, policies, payments, claims, documents.
  - UNDERWRITER: view/decide applications, view related documents.
  - CLAIMS_OFFICER: view/decide claims, request info, record settlement.
  - ADMIN: products, customers, policies, payments (refund), documents, reports (no user/role management).
  - SUPER_ADMIN: everything plus staff/role management.
- Every sensitive admin action is written to Audit **synchronously** (if the audit write fails, the action fails) and also via events.

## 7. Insurance purchase workflow

Application states: `DRAFT → SUBMITTED → UNDER_REVIEW ⇄ INFO_REQUESTED → APPROVED | REJECTED → PAID → CONVERTED` (also `EXPIRED` and `WITHDRAWN`).

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant GW as Gateway
    participant CUS as Customer Svc
    participant DOC as Document Svc
    participant PRD as Product Svc
    participant QUO as Quotation Svc
    participant POL as Policy Svc
    participant PAY as Payment Svc
    participant MQ as RabbitMQ
    participant N as Notification
    participant A as Audit

    C->>GW: complete profile, upload KYC
    GW->>CUS: PUT /profile
    GW->>DOC: POST /documents (KYC)
    DOC-->>MQ: DocumentUploaded
    C->>GW: browse plans
    GW->>PRD: GET /plans
    C->>GW: request quote
    GW->>QUO: POST /quotes
    QUO->>PRD: GET plan + rating rules (version N)
    QUO-->>C: quote (id, breakdown, expiry)
    C->>GW: submit application (quote_id, members, declarations)
    GW->>POL: POST /applications
    POL->>QUO: GET quote snapshot (must be valid, owned by caller)
    POL-->>MQ: ApplicationSubmitted
    Note over POL: Underwriter reviews in Admin Portal
    POL-->>MQ: ApplicationApproved (or Rejected / InfoRequested)
    C->>GW: pay
    GW->>PAY: POST /payments (application_id, Idempotency-Key)
    PAY->>POL: GET payable amount (server decides, never the client)
    PAY-->>C: gateway order / mock checkout
    C->>PAY: mock gateway callback
    PAY->>PAY: verify server-side (signature + status query)
    PAY-->>MQ: PaymentSucceeded
    MQ-->>POL: PaymentSucceeded
    POL->>POL: check APPROVED + amount matches + not expired → create policy
    POL-->>MQ: PolicyCreated, PolicyActivated
    MQ-->>DOC: PolicyActivated → generate PDF
    MQ-->>N: notify customer
    MQ-->>A: record everything
```

Guard rules:
- A policy is activated only if **application = APPROVED**, **payment verified**, **paid amount = snapshot premium** and **KYC = VERIFIED** (if you require KYC, see questions).
- If the quote or approval expires before payment, the customer must re-quote.
- A duplicate `PaymentSucceeded` (redelivery) is a no-op because of `processed_events`, plus a unique constraint on `policies.application_id`.
- Payment succeeded but the policy could not be created (e.g. approval revoked): Policy publishes `PolicyCreationFailed` and Payment triggers an automatic refund (a compensating action).

## 8. Claims and renewal workflows

**Claims:** `SUBMITTED → UNDER_REVIEW ⇄ ADDITIONAL_INFO_REQUIRED → APPROVED | REJECTED; APPROVED → SETTLEMENT_PENDING → SETTLED`
1. The customer picks a policy. Claims calls `GET /policies/{id}/eligibility?date=` on Policy. The policy must be ACTIVE on the incident date, owned by the caller, the member must be covered, and the claimed amount must be ≤ remaining sum insured.
2. The claim is saved with a policy snapshot and documents are uploaded (`DocumentUploaded` links them). `ClaimSubmitted` is published.
3. An admin assigns an officer. The officer reviews documents and requests info or decides. The approved amount must be ≤ claimed amount and ≤ remaining sum insured.
4. Settlement is **recorded** (UTR/reference, amount, date). No real money moves in this system unless you want payouts through Payment Service.
5. Each transition publishes an event, which triggers a notification and an audit record.

**Renewal:**
1. A daily scheduler in Policy finds ACTIVE policies expiring within 30/15/7 days and publishes `PolicyRenewalDue` (proposed new event). Notification sends reminders.
2. The customer opens the policy and Quotation calculates the renewal premium with the **current** rule version and the new age.
3. The customer confirms and pays (same verified payment flow as purchase, with `purpose=RENEWAL`).
4. Policy creates the next **policy term** (same policy number, new term record, continuity preserved) and publishes `PolicyRenewed`.
5. Document generates the renewed schedule PDF. Notification and Audit react as usual.

## 9. Local Windows architecture (no Docker)

```mermaid
flowchart TB
    subgraph Windows[Your Windows PC]
        B[Browser]
        subgraph Node[Node 22]
            V1[Vite client-portal :5173<br/>proxy /api → :8000]
            V2[Vite admin-portal :5174<br/>proxy /api → :8000]
        end
        subgraph Py[Python 3.12 venv – one uvicorn process per service]
            G[gateway :8000]
            S[auth..audit :8001-8010]
        end
        PGW[(PostgreSQL service :5432<br/>10 DBs + 10 roles<br/>+ *_test DBs)]
        RMQ[(RabbitMQ service :5672<br/>vhost insureflow + insureflow_test<br/>UI :15672)]
        FS[(.\var\storage – documents)]
    end
    B --> V1 & V2 --> G --> S
    S --> PGW & RMQ
    S --> FS
```

- Vite's dev proxy forwards `/api` to the gateway, so the browser sees a single origin. This avoids CORS issues during development, though CORS is still configured for real deployments.
- PostgreSQL and RabbitMQ run as normal Windows services.
- Each Python service runs in its own terminal. `start-all.ps1` opens them, and `stop-all.ps1` stops only the PIDs it started.
- Tests use separate `*_test` databases and a separate RabbitMQ vhost, so they never touch your dev data.

## 10. Future Docker and Azure architecture

```mermaid
flowchart LR
    U[Internet] -->|443 only| NSG[Azure NSG<br/>80/443 public, 22 from your IP only]
    NSG --> NG[Nginx on VM<br/>TLS Let's Encrypt · security headers · static SPA builds]
    subgraph VM[Azure Ubuntu VM – Docker Compose, private network]
        NG -->|/api| GW[gateway]
        GW --> SVC[10 service containers<br/>restart: unless-stopped, healthchecks]
        SVC --> PG[(postgres container + volume<br/>or Azure DB for PostgreSQL)]
        SVC --> MQ[(rabbitmq container + volume)]
    end
    SVC -->|Managed Identity| BLOB[(Azure Blob Storage<br/>private container, SAS for downloads)]
    PG -.nightly pg_dump.-> BK[(Blob backup container)]
```

- Only Nginx is published. Service ports and the RabbitMQ UI are reachable only on the Docker network or through an SSH tunnel.
- Frontends are served as static builds: client at `https://<domain>/`, admin at `https://admin.<domain>/`. A separate subdomain is recommended so you can IP-restrict the admin later.
- Secrets live in a root-only `.env` file on the VM (Azure Key Vault is optional), never in Git.
- Deployments use image tags per Git SHA. Rollback means redeploying the previous tag. Migrations must be backward-compatible (expand → contract).

## 11. Missing or ambiguous business requirements I found

**Product and pricing**
1. Rating factors are not defined: age bands, sum-insured slabs, number of members, city tier, pre-existing-disease loading, co-pay, deductibles.
2. Policy term (1 year only?) and payment frequency (annual only, or monthly/quarterly?).
3. Taxes: GST treatment of health insurance in India has changed recently. The tax rate must be a configurable, dated setting, not code.
4. Waiting periods (initial 30 days, pre-existing diseases, specific illnesses), free-look period, grace period for renewal, no-claim bonus.

**Underwriting and KYC**
5. Is KYC verification mandatory before application, before payment, or before activation?
6. Is underwriting always manual, or can low-risk applications be auto-approved by rules?
7. How long does an approval stay valid before payment?

**Claims**
8. Reimbursement only, or cashless with a hospital network too? Cashless needs hospital and TPA entities.
9. Is settlement only *recorded*, or should Payment Service perform payouts?
10. Does any officer decide any claim, or only claims assigned to them? Is there an approval limit (e.g. above ₹X needs ADMIN)?

**Policy lifecycle**
11. Cancellation refund rules (free-look full refund, pro-rata or short-period scale after).
12. Can a claim be filed on a policy with a pending cancellation?

**Platform**
13. Email verification at registration? OTP for mobile? MFA for staff (strongly recommended)?
14. Who owns dashboard and report aggregation (see §3)?
15. Data retention periods for KYC, medical and audit data.

**Spec inconsistencies to fix**
- `ClaimsSubmitted` (workflow 3) vs `ClaimSubmitted` (event list). I'll use `ClaimSubmitted`.
- The example `uvicorn backend.auth_service.main:app` conflicts with folder names like `auth-service`, because Python can't import hyphenated folders. Proposal: keep hyphenated folders and run `uvicorn app.main:app --app-dir backend/auth-service --port 8001`.
- Events needed by the workflows but missing from the list: `PolicyRenewalDue`, `PolicyDocumentGenerated`, `KycVerified`, `RefundProcessed`, `PasswordResetRequested`, `ClaimInfoRequested`, `PolicyCreationFailed`.
