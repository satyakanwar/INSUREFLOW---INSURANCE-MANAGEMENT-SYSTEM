# Microservices guide
Service layout (every service): `config.py` Settings (own .env) · `db.py` Base + outbox/inbox/sequence tables · `models.py` · `schemas.py`
(ApiModel, camelCase) · `domain.py` pure rules (where useful) · `service.py` use cases + `record_event` · `routes.py` thin FastAPI routers ·
`handlers.py` EventHandlers · `main.py` `create_application(...)` factory with injectable db/verifier/bus/clients.
Ports: gateway 8000, auth 8001 ... audit 8010 (scripts/services.ps1). Add a service: .claude/skills/implement-microservice.
