---
name: implement-microservice
description: Steps and file template for adding a new InsureFlow microservice (or a new line-of-business capability inside one) that follows the project's conventions.
---
# Implement a microservice

1. **Spec first.** Add the service's responsibilities, data it owns, API and events to specs/ (functional requirements, api-contracts, event-contracts, database-design). Get approval.
2. **Scaffold** `backend/<name>-service/` by copying the structure of an existing service (customer-service is the smallest):
   `<pkg>/config.py` (Settings with its own `.env`), `db.py` (own `Base` + `make_infra_tables`), `models.py`, `schemas.py` (`ApiModel`),
   `service.py` (rules + `record_event`), `routes.py` (thin), `handlers.py` (optional `EventHandlers`), `main.py` (`create_application` factory),
   `migrations/` + `alembic.ini`, `tests/conftest.py`, `requirements.txt`, `.env.example`, `pyproject.toml` (pytest).
3. **Register it everywhere:** port in scripts/devtool.py `SERVICES`, scripts/services.ps1, scripts/start-all.sh, the gateway `ROUTES` table and
   `Settings.upstreams()`, docker-compose.yml, .vscode/launch.json, root pyproject `pythonpath`, CI picks it up automatically.
4. **Events:** add new event types to `insureflow_common.events.EVENT_CATALOG` (routing key + audited entity).
5. **Database:** `python scripts/devtool.py init-env && python scripts/devtool.py setup-db`, then `alembic revision --autogenerate -m "initial schema"`, review, `alembic upgrade head`.
6. **Tests:** unit tests for rules, API tests with `TokenFactory`, event tests with `process_event`; extend tests/e2e if a workflow changes.
7. **Checks:** run the run-tests skill. Update ARCHITECTURE.md service catalogue and API_DOCUMENTATION (python scripts/gen_docs.py).
