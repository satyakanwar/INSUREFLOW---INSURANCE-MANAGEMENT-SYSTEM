"""Customer Service. Run: uvicorn customer_service.main:create_application --factory --app-dir backend/customer-service --port 8002"""

import logging
from typing import Any

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.docread import DocumentServiceSource, OcrProvider, build_ocr
from insureflow_common.http import ServiceClient, ServiceTokenProvider
from insureflow_common.llm.base import ChatModel
from insureflow_common.security import TokenVerifier

from .config import Settings
from .db import INFRA
from .kyc_ai.worker import KycChecker
from .routes import internal, router
from .service import handlers

log = logging.getLogger("customer.main")


def build_chat_model(settings: Settings) -> ChatModel | None:
    """Foundry chat model for the KYC check, or None (rules-only check) when FOUNDRY_* is not configured."""
    if not settings.foundry_configured:
        return None
    from insureflow_common.llm.factory import build_foundry_chat_model

    return build_foundry_chat_model(settings)


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    document_client: Any = "auto",
    chat_model: ChatModel | str | None = "auto",
    ocr: OcrProvider | str | None = "auto",
) -> FastAPI:
    settings = settings or Settings()
    settings.assert_ai_config()
    db = db or Database(settings.database_url)

    # AI KYC validation (ADR-020): checks and recommends, never verifies.
    checker = None
    if settings.kyc_ai_enabled:
        if document_client == "auto":
            tokens = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
            document_client = ServiceClient("document-service", settings.document_service_url, tokens)
        model = build_chat_model(settings) if chat_model == "auto" else chat_model
        ocr_provider = build_ocr(settings) if ocr == "auto" else ocr
        checker = KycChecker(
            db,
            settings,
            DocumentServiceSource(document_client) if document_client is not None else None,
            model if not isinstance(model, str) else None,
            ocr_provider if not isinstance(ocr_provider, str) else None,
        )

    def start_checker(app: FastAPI) -> KycChecker | None:
        if checker is None:
            log.info("customer-service: AI KYC check is off")
            return None
        log.info(
            "customer-service: AI KYC check on (model=%s, ocr=%s, worker=%s)",
            checker.model.name if checker.model else "none - rules only",
            checker.ocr.name if checker.ocr else "none",
            settings.kyc_ai_worker_enabled,
        )
        return checker.start() if settings.kyc_ai_worker_enabled else None

    return create_service_app(
        settings=settings,
        title="InsureFlow Customer Service",
        description="Customer profiles, addresses, nominees, family members, KYC status and insurance history.",
        routers=[router, internal],
        db=db,
        infra=INFRA,
        handlers=handlers,
        verifier=verifier,
        bus=bus,
        background=[start_checker],
        state={"kyc_checker": checker},
    )
