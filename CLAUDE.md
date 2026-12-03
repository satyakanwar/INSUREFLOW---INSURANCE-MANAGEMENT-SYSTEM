# CLAUDE.md - InsureFlow

Instructions for Claude (and humans) working in this repository. Keep this file short; details live in the linked docs.

@.claude/rules/non-negotiables.md
@.claude/rules/workflow.md

## Purpose
InsureFlow is a health-insurance management system: customers compare plans, get quotes, apply, pay, receive policies, renew and claim;
staff underwrite, verify KYC/documents, manage products, payments, claims, users and audit. Plans, rates and data are synthetic.

## Architecture (see ARCHITECTURE.md, docs/adr/)
Client Portal (:5173) and Admin Portal (:5174) -> API Gateway (:8000) -> 11 FastAPI services (:8001-8011), each with its own PostgreSQL
database (assistant: ADR-015/016/017/018, RAG_IMPLEMENTATION.md); RabbitMQ topic exchange `insureflow.events` with transactional outbox + idempotent consumers.

| Port | Service | Owns |
|---|---|---|
| 8001 | auth | users, credentials, roles, refresh tokens, MFA, service clients |
| 8002 | customer | profiles, addresses, nominees, family, KYC status, insurance history |
| 8003 | product | categories, plans, versioned rating tables, tax settings |
| 8004 | quotation | quotes and premium calculation |
| 8005 | policy | applications, underwriting, policies, terms, renewals, cancellations, KYC projection |
| 8006 | payment | payments, refunds, idempotency, mock gateway, webhooks |
| 8007 | claims | claims, info requests, decisions, settlement records |
| 8008 | document | uploads, verification, policy PDFs, signed downloads; storage local or private Azure Blob containers (`STORAGE_PROVIDER`, ADR-018) |
| 8009 | notification | in-app notifications, email/SMS delivery log, recipient directory |
| 8010 | audit | append-only audit records |
| 8011 | assistant | the RAG service: help widget (help articles + public plans, stores nothing); knowledge base (uploaded PDF/DOCX, chunks, search index) and owner-only chat; LLM via `assistant_service/llm` (Microsoft Foundry gpt-oss-20b, ADR-018) |

## Folder structure
`backend/<name>-service/<name>_service/` (config, db, models, schemas, domain, service, routes, handlers, main) · `backend/api-gateway/` ·
`libs/insureflow-common/` (shared plumbing only) · `frontend/{client,admin}-portal/` · `tests/e2e/` · `scripts/` · `specs/` · `context/` ·
`docs/adr/` · `infrastructure/` · `.claude/` (agents, rules, skills, hooks).

## Stack
Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, psycopg 3, PyJWT (RS256), argon2-cffi, pika, HTTPX, reportlab ·
React 19, TypeScript, Vite, Tailwind 4, React Router 7, TanStack Query, React Hook Form + Zod · PostgreSQL, RabbitMQ · pytest, Vitest, Ruff, Mypy, ESLint, Bandit, pip-audit.

## Conventions (details: context/*.md)
- API: `/api/v1/<plural>`, camelCase JSON, standard error envelope with stable `code`, `/internal/*` only for service tokens.
- Database: own Alembic history per service; money NUMERIC(14,2); timestamptz; CHECK constraints on statuses; no cross-DB foreign keys.
- Events: `record_event(...)` in the same transaction; add new types to `EVENT_CATALOG`; consumers via `EventHandlers`.
- Security: `require_permissions`, `CustomerPrincipal`, `ensure_owner_or_perm`; foreign records return 404.
- Business rules have IDs in specs/business-rules.md; cite them in tests.

## Commands (Windows PowerShell)
```powershell
.\scripts\setup.ps1                 # one-time setup (venv, npm, .env, keys, DBs, migrations, seed)
.\scripts\start-all.ps1 -Frontend   # run everything;  .\scripts\stop-all.ps1 to stop;  .\scripts\status.ps1
.\scripts\check-all.ps1             # all quality gates and tests (same as CI)
.\.venv\Scripts\python -m pytest    # all Python tests
.\.venv\Scripts\python scripts\smoke_test.py   # live end-to-end check through the gateway
.\.venv\Scripts\python scripts\gen_docs.py     # regenerate API/DB/event docs from code
```

## Rules Claude must follow
- Follow specs first; update specs, tests and docs in the same change.
- Run the relevant tests/linters and report the real output. Never claim success you did not observe.
- Explain any command that changes the user's machine; give exact PowerShell.
- Destructive operations (drop/reset DB, downgrade, delete volumes, production deploy) need explicit user approval - hooks block them.
- Use the agents in .claude/agents and skills in .claude/skills for specialised work.
- AI / storage (ADR-018): call models only through `assistant_service/llm` (`ChatModel`, `Embedder`); never use a Foundry,
  OpenAI or Azure key in frontend code, logs or Git. Store files only through `insureflow_common.storage`; containers stay
  private and files are served through authorised endpoints. Do not claim Azure works unless the live tests/probe ran.
