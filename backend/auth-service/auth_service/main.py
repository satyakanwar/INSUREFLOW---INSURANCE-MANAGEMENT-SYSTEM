"""Auth Service. Run: uvicorn auth_service.main:create_application --factory --app-dir backend/auth-service --port 8001"""

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.security import TokenVerifier

from .config import Settings
from .crypto import KeyManager
from .db import INFRA
from .routes import auth_router, internal_router, jwks_router, users_router


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    keys: KeyManager | None = None,
    bus: EventBus | None = None,
) -> FastAPI:
    settings = settings or Settings()
    keys = keys or KeyManager.from_path(settings.jwt_private_key_path, settings.jwt_issuer, settings.jwt_audience)
    from cryptography.hazmat.primitives import serialization

    verifier = TokenVerifier(
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        public_key_pem=keys.public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo),
    )
    return create_service_app(
        settings=settings,
        title="InsureFlow Auth Service",
        description="Registration, login, tokens, password reset, MFA, staff users and roles.",
        routers=[auth_router, users_router, jwks_router, internal_router],
        db=db or Database(settings.database_url),
        infra=INFRA,
        verifier=verifier,
        bus=bus,
        state={"keys": keys},
    )
