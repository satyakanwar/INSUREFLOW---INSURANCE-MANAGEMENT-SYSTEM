# InsureFlow - Insurance Management System

A full-stack, microservices-based health insurance platform: **Client Portal** for customers, **Admin Portal** for staff, an **API Gateway**
and **10 FastAPI microservices** with their own PostgreSQL databases, connected by **RabbitMQ** events.

> Development system with synthetic data. Plans and premiums are illustrative and not insurer-approved. No regulatory compliance is claimed.

## What it does
- Customers: register, compare plans, calculate premiums, save quotes, complete profile and KYC, apply (family members, health declarations,
  nominee, documents), answer underwriter questions, pay (mock gateway, verified server-side), download policy PDFs and receipts, renew, request
  cancellation, submit and track claims, receive notifications.
- Staff: underwriting queue, KYC/document verification, product and rating-table management with versions and dated tax, policy and
  cancellation management, payments and refunds, claims assessment and settlement records, user and role management, audit log search/export, dashboard and reports.
- AI assistant: admins upload insurance PDFs to a knowledge base (Admin Portal > AI Knowledge Base); customers ask questions on the
  *Document Q&A* page and get answers grounded in those documents with page citations, or a clear "not found" (RAG with Azure OpenAI +
  Azure AI Search, or fully local fallbacks). See [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md).
- Multi-agent AI (ADR-021, `backend/agent-service`): a LangGraph supervisor routes each request to a Customer Support Agent, a
  Document Verification Agent and (claims staff only) a Claims Analysis Agent. Client Portal *AI Assistant*; Admin Portal
  *AI Claims Assistant*. The agents read through the existing APIs with the user's own token and never approve or reject anything.
  See [backend/agent-service/README.md](backend/agent-service/README.md).

## Quick start (Windows, no Docker)
```powershell
.\scripts\check-env.ps1          # verify Python 3.12, Node 22, PostgreSQL, RabbitMQ
.\scripts\setup.ps1              # venv, npm, .env files, JWT keys, databases, migrations, seed data
# create the RabbitMQ user printed by setup (DEVELOPMENT_GUIDE.md step 4)
.\scripts\start-all.ps1 -Frontend
```
Client Portal http://localhost:5173 · Admin Portal http://localhost:5174 (demo staff logins in `var\demo-credentials.txt`).

## Documentation
| Doc | Contents |
|---|---|
| [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md) | Install, set up, run, debug, test on Windows + VS Code |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Architecture, diagrams, flows, decisions |
| [TESTING_GUIDE.md](TESTING_GUIDE.md) · [TEST_REPORT.md](TEST_REPORT.md) | How to test · latest results |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | Every endpoint and its access level (generated) |
| [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) | Docker Compose and Azure Ubuntu VM |
| [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md) | Knowledge-base AI assistant: flow, Azure resources, configuration, API, limits |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Common problems |
| [specs/](specs/) | Requirements, business rules, acceptance criteria, contracts |
| [CLAUDE.md](CLAUDE.md), [context/](context/), [.claude/](.claude/) | AI-assistant context and harness |

## Repository layout
```
backend/            api-gateway + 10 services (each: code, migrations, tests, requirements, .env.example)
libs/               insureflow-common (shared plumbing: security, events/outbox, bus, logging, errors)
frontend/           client-portal, admin-portal (React + TypeScript + Vite + Tailwind)
tests/              e2e (all services in-process through the gateway), http (REST Client walkthrough)
scripts/            PowerShell setup/start/stop/check, devtool.py, smoke_test.py, gen_docs.py
specs/ context/ docs/  specifications, AI context, ADRs, compliance considerations
infrastructure/     Dockerfiles, Nginx, backup script, monitoring notes
.github/workflows/  CI
```
.\scripts\start-all.ps1 -Frontend     # start
.\scripts\status.ps1                   # check
# ... work, test in the browser ...
.\scripts\check-all.ps1                # before committing
.\scripts\stop-all.ps1                 # finish


rabbitmqctl add_vhost insureflow
rabbitmqctl add_user insureflow_app <password>
rabbitmqctl change_password insureflow_app <password>
rabbitmqctl set_permissions -p insureflow insureflow_app ".*" ".*" ".*"
rabbitmqctl set_user_tags insureflow_app management