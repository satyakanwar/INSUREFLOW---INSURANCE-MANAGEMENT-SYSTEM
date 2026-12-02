"""Notification Service.

Run: uvicorn notification_service.main:create_application --factory --app-dir backend/notification-service --port 8009
"""

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.security import TokenVerifier

from .config import Settings
from .db import INFRA
from .providers import EmailProvider, MockEmailProvider, MockSmsProvider, SmsProvider
from .routes import internal, router
from .service import build_handlers


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    email: EmailProvider | None = None,
    sms: SmsProvider | None = None,
) -> FastAPI:
    settings = settings or Settings()
    email = email or MockEmailProvider(settings.mail_dir)
    sms = sms or MockSmsProvider(settings.mail_dir)
    return create_service_app(
        settings=settings,
        title="InsureFlow Notification Service",
        description="In-app notifications plus email/SMS delivery (mock providers) driven by business events.",
        routers=[router, internal],
        db=db or Database(settings.database_url),
        infra=INFRA,
        handlers=build_handlers(email, sms),
        verifier=verifier,
        bus=bus,
    )
