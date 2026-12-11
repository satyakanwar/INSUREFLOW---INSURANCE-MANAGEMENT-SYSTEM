"""AI Agent Service (ADR-021): the multi-agent layer on top of the existing services. Run:
uvicorn agent_service.main:create_application --factory --app-dir backend/agent-service --port 8012

Phase 2: Customer Support Agent (RAG through assistant-service + approved plan catalogue).
Phase 3: Document Verification Agent (on request, and automatically after uploads via the DocumentUploaded event).
Phase 4: Claims Analysis Agent (claims staff only; explains a claim and suggests the next step, never decides).
Phase 5: Supervisor Agent (LangGraph) - every chat message goes through it and it runs only the agents needed.
"""

import logging
import os
from collections.abc import Callable
from typing import Literal

import httpx
from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.docread import OcrProvider, build_ocr
from insureflow_common.events import EventHandlers
from insureflow_common.http import ServiceTokenProvider
from insureflow_common.llm.base import ChatModel
from insureflow_common.security import TokenVerifier

from . import models  # noqa: F401  (register tables)
from .agents.claims_analysis import ClaimsAnalysisAgent
from .agents.document_verification import DocumentVerificationAgent
from .agents.support import CustomerSupportAgent
from .claims.analysis import ClaimAnalyzer
from .config import Settings
from .db import INFRA
from .orchestrator.supervisor import SupervisorAgent
from .routes import router
from .tools.assistant import AssistantTool
from .tools.http import UserTokenCaller
from .tools.product import ProductTool
from .tools.records import RecordTools
from .verification.extract import LlmExtractor
from .verification.service import DocumentVerifier
from .verification.worker import VerificationWorker, register_handlers

log = logging.getLogger("agent")

# LangGraph ships with LangSmith tracing support; it is off unless explicitly enabled. Keep it off: agent state holds
# customer data, and nothing may be sent to a third-party tracing service.
os.environ.setdefault("LANGSMITH_TRACING", "false")


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    bus: EventBus | None = None,
    verifier: TokenVerifier | None = None,
    transport: httpx.BaseTransport | None = None,
    chat_model: Literal["auto"] | ChatModel | None = "auto",
    ocr: Literal["auto"] | OcrProvider | None = "auto",
    service_token: Callable[[], str] | None = None,
) -> FastAPI:
    """Test hooks: `transport` replaces the other services (httpx.MockTransport), `chat_model` / `ocr` replace Azure,
    `service_token` replaces the client-credentials token used by the automatic upload checks."""
    settings = settings or Settings()
    db = db or Database(settings.database_url)
    timeout = settings.tool_timeout_seconds

    def caller(name: str, url: str) -> UserTokenCaller:
        return UserTokenCaller(name, url, timeout, transport)

    # Agent 1: Customer Support
    assistant_caller = caller("assistant-service", settings.assistant_url)
    support = CustomerSupportAgent(
        AssistantTool(assistant_caller),
        ProductTool(caller("product-service", settings.product_url), settings.plan_cache_seconds),
    )

    # Agent 2: Document Verification
    records = RecordTools(
        caller("document-service", settings.document_url),
        caller("claims-service", settings.claims_url),
        caller("customer-service", settings.customer_url),
        max_bytes=settings.doc_max_mb * 1024 * 1024,
        policies=caller("policy-service", settings.policy_url),
        products=caller("product-service", settings.product_url),
    )
    if chat_model == "auto":
        chat_model = None
        if settings.llm_configured:
            from insureflow_common.llm.factory import build_foundry_chat_model

            try:
                chat_model = build_foundry_chat_model(settings)
            except ValueError as exc:  # a wrong FOUNDRY_* value must not take the agents down: run rules-only
                log.error("LLM disabled, agents run rules-only. Fix FOUNDRY_* in agent-service .env: %s", exc)
    doc_verifier = DocumentVerifier(
        records,
        build_ocr(settings) if ocr == "auto" else ocr,
        LlmExtractor(chat_model, settings.doc_llm_max_chars) if chat_model is not None and settings.doc_verify_use_llm else None,
        max_bytes=settings.doc_max_mb * 1024 * 1024,
        max_pages=settings.doc_max_pages,
        min_ocr_confidence=settings.doc_min_ocr_confidence,
        workflow_max_documents=settings.doc_workflow_max_documents,
    )
    documents = DocumentVerificationAgent(doc_verifier)

    # Agent 3: Claims Analysis (staff only; reads, never decides)
    claims = ClaimsAnalysisAgent(ClaimAnalyzer(records, doc_verifier, chat_model if settings.claim_summary_use_llm else None))

    # Supervisor (LangGraph): routes chat requests to the agents above and combines their answers
    supervisor = SupervisorAgent(
        support, documents, claims, records, llm=chat_model if settings.router_use_llm else None, retries=settings.agent_retries
    )

    # Automatic checks after uploads: DocumentUploaded -> job -> worker (with this service's own service token)
    handlers = EventHandlers()
    worker: VerificationWorker | None = None
    if settings.doc_verify_on_upload:
        register_handlers(handlers)
        if service_token is None and settings.service_client_id and settings.service_client_secret:
            service_token = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
        if service_token is not None:
            worker = VerificationWorker(
                db,
                doc_verifier,
                service_token,
                poll_seconds=settings.doc_worker_poll_seconds,
                max_attempts=settings.doc_worker_max_attempts,
            )
        else:
            log.warning("DOC_VERIFY_ON_UPLOAD is on but SERVICE_CLIENT_ID/SECRET are not set: automatic checks stay queued")

    def start_worker(app: FastAPI) -> VerificationWorker | None:
        log.info(
            "agent-service: support agent ready; document checks: ocr=%s, llm=%s, on-upload=%s",
            getattr(doc_verifier.ocr, "name", "none"),
            doc_verifier.llm is not None,
            worker is not None,
        )
        return worker.start() if worker is not None and settings.event_bus == "rabbitmq" else None

    return create_service_app(
        settings=settings,
        title="InsureFlow AI Agent Service",
        description=(
            "Multi-agent AI (ADR-021). Signed-in customers and staff. Agents call the other services' APIs with the "
            "caller's own token, never their databases, and never approve, reject or change anything."
        ),
        routers=[router],
        db=db,
        infra=INFRA,
        handlers=handlers if settings.doc_verify_on_upload else None,
        verifier=verifier,
        bus=bus,
        background=[start_worker],
        state={
            "support_agent": support,
            "assistant_caller": assistant_caller,
            "document_agent": documents,
            "claims_agent": claims,
            "supervisor": supervisor,
            "llm_ready": chat_model is not None,
            "document_verifier": doc_verifier,
            "records": records,
            "verification_worker": worker,
        },
    )
