"""Customer Service. Run: uvicorn customer_service.main:create_application --factory --app-dir backend/customer-service --port 8002"""

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.security import TokenVerifier

from .config import Settings
from .db import INFRA
from .routes import internal, router
from .service import handlers


def create_application(
    settings: Settings | None = None, *, db: Database | None = None, verifier: TokenVerifier | None = None, bus: EventBus | None = None
) -> FastAPI:
    settings = settings or Settings()
    return create_service_app(
        settings=settings,
        title="InsureFlow Customer Service",
        description="Customer profiles, addresses, nominees, family members, KYC status and insurance history.",
        routers=[router, internal],
        db=db or Database(settings.database_url),
        infra=INFRA,
        handlers=handlers,
        verifier=verifier,
        bus=bus,
    )
