"""Claims Service. Run: uvicorn claims_service.main:create_application --factory --app-dir backend/claims-service --port 8007"""

import logging
from typing import Any

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.http import ServiceClient, ServiceTokenProvider
from insureflow_common.llm.base import ChatModel
from insureflow_common.security import TokenVerifier

from .assessment.reading import DocumentServiceSource, OcrProvider, build_ocr
from .assessment.worker import ClaimAssessor
from .config import Settings
from .db import INFRA
from .routes import internal, router

log = logging.getLogger("claims.main")


def build_chat_model(settings: Settings) -> ChatModel | None:
    """Foundry chat model for the assessment, or None (rules-only assessment) when FOUNDRY_* is not configured."""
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
    clients: dict[str, Any] | None = None,
    chat_model: ChatModel | str | None = "auto",
    ocr: OcrProvider | str | None = "auto",
) -> FastAPI:
    settings = settings or Settings()
    settings.assert_ai_config()
    if clients is None:
        tokens = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
        clients = {
            "policy": ServiceClient("policy-service", settings.policy_service_url, tokens),
            "document": ServiceClient("document-service", settings.document_service_url, tokens),
            "product": ServiceClient("product-service", settings.product_service_url, tokens),
        }
    db = db or Database(settings.database_url)

    # AI claim assessment (ADR-019): proposes, never decides.
    assessor = None
    if settings.claim_ai_enabled:
        model = build_chat_model(settings) if chat_model == "auto" else chat_model
        ocr_provider = build_ocr(settings) if ocr == "auto" else ocr
        doc_client = clients.get("document")
        assessor = ClaimAssessor(
            db,
            settings,
            DocumentServiceSource(doc_client) if doc_client is not None else None,
            clients.get("policy"),
            clients.get("product"),
            model if not isinstance(model, str) else None,
            ocr_provider if not isinstance(ocr_provider, str) else None,
        )

    def start_assessor(app: FastAPI) -> ClaimAssessor | None:
        if assessor is None:
            log.info("claims-service: AI claim assessment is off")
            return None
        log.info(
            "claims-service: AI claim assessment on (model=%s, ocr=%s, worker=%s)",
            assessor.model.name if assessor.model else "none - rules only",
            assessor.ocr.name if assessor.ocr else "none",
            settings.claim_ai_worker_enabled,
        )
        return assessor.start() if settings.claim_ai_worker_enabled else None

    return create_service_app(
        settings=settings,
        title="InsureFlow Claims Service",
        description="Claim submission, eligibility, assignment, review, decisions and settlement records.",
        routers=[router, internal],
        db=db,
        infra=INFRA,
        verifier=verifier,
        bus=bus,
        background=[start_assessor],
        state={"clients": clients, "assessor": assessor},
    )
