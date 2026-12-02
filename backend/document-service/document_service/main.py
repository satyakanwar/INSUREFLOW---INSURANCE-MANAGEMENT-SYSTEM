"""Document Service. Run: uvicorn document_service.main:create_application --factory --app-dir backend/document-service --port 8008"""

from typing import Any

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.http import ServiceClient, ServiceTokenProvider
from insureflow_common.security import TokenVerifier

from .config import Settings
from .db import INFRA
from .handlers import build_handlers
from .routes import internal, router
from .storage import Storage, build_storage


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    clients: dict[str, Any] | None = None,
    storage: Storage | None = None,
) -> FastAPI:
    settings = settings or Settings()
    storage = storage or build_storage(
        settings.storage_backend, settings.local_storage_dir, settings.azure_storage_account_url, settings.azure_storage_container
    )
    if clients is None:
        tokens = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
        clients = {
            "policy": ServiceClient("policy-service", settings.policy_service_url, tokens),
            "claims": ServiceClient("claims-service", settings.claims_service_url, tokens),
        }
    return create_service_app(
        settings=settings,
        title="InsureFlow Document Service",
        description="Secure uploads (type/size checked), verification, policy PDFs and short-lived download links.",
        routers=[router, internal],
        db=db or Database(settings.database_url),
        infra=INFRA,
        handlers=build_handlers(settings, storage, clients),
        verifier=verifier,
        bus=bus,
        state={"clients": clients, "storage": storage},
    )
