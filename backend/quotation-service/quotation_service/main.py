"""Quotation Service. Run: uvicorn quotation_service.main:create_application --factory --app-dir backend/quotation-service --port 8004"""

from typing import Any

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.http import ServiceClient, ServiceTokenProvider
from insureflow_common.security import TokenVerifier

from .config import Settings
from .db import INFRA
from .routes import internal, router


def default_clients(settings: Settings) -> dict[str, Any]:
    tokens = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
    return {
        "product": ServiceClient("product-service", settings.product_service_url, tokens),
        "policy": ServiceClient("policy-service", settings.policy_service_url, tokens),
    }


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    clients: dict[str, Any] | None = None,
) -> FastAPI:
    settings = settings or Settings()
    return create_service_app(
        settings=settings,
        title="InsureFlow Quotation Service",
        description="Premium calculation, eligibility checks and quotations (new business and renewals).",
        routers=[router, internal],
        db=db or Database(settings.database_url),
        infra=INFRA,
        verifier=verifier,
        bus=bus,
        state={"clients": clients or default_clients(settings)},
    )
