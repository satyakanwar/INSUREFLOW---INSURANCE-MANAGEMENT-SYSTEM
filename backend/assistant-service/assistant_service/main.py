"""Assistant Service: (1) help widget - RAG over help articles and the public plan catalogue (ADR-015/016), and
(2) knowledge-base assistant - RAG over staff-uploaded PDFs with citations and saved conversations (ADR-017). Run:
uvicorn assistant_service.main:create_application --factory --app-dir backend/assistant-service --port 8011
"""

import logging
from typing import Any, Literal

from fastapi import FastAPI

from insureflow_common.app_factory import create_service_app
from insureflow_common.bus import EventBus
from insureflow_common.db import Database
from insureflow_common.security import TokenVerifier

from . import models  # noqa: F401  (register tables)
from .account import AccountFetcher, http_account_fetcher
from .blobstore import BlobStore, build_blob_store
from .config import Settings
from .db import INFRA
from .generator import AnswerGenerator, AzureOpenAIGenerator, ChatModelGenerator, ClaudeGenerator, ExtractiveGenerator
from .kb_routes import router as kb_router
from .knowledge_docs import IngestionWorker
from .knowledge_source import ArticleLoader, build_loader
from .ocr import OcrProvider, build_ocr
from .rag import AzureOpenAICompleter, ClaudeCompleter, Completer, RagChat, UserRateLimiter
from .routes import router
from .search_index import SearchBackend, build_search_backend
from .service import Assistant, KnowledgeBase, PlanFetcher, http_plan_fetcher

log = logging.getLogger("assistant")


def _azure_openai_client(settings: Settings) -> Any:
    from openai import AzureOpenAI

    common: dict[str, Any] = {
        "azure_endpoint": settings.azure_openai_endpoint,
        "api_version": settings.azure_openai_api_version,
        "timeout": settings.assistant_timeout_seconds,
        "max_retries": settings.azure_max_retries,
    }
    if settings.azure_openai_api_key:
        return AzureOpenAI(api_key=settings.azure_openai_api_key, **common)
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider  # managed identity on Azure, `az login` locally

    token = get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
    return AzureOpenAI(azure_ad_token_provider=token, **common)


def _anthropic_client(settings: Settings) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=settings.assistant_timeout_seconds, max_retries=2)


def build_generator(settings: Settings) -> AnswerGenerator:
    provider = settings.resolve_provider()
    if provider != settings.assistant_provider and settings.assistant_provider != "auto":
        log.warning("ASSISTANT_PROVIDER=%s is missing its settings; using extractive answers", settings.assistant_provider)
    if provider == "microsoft_foundry":
        from .llm.factory import build_foundry_chat_model

        return ChatModelGenerator(build_foundry_chat_model(settings))
    if provider == "azure_openai":
        return AzureOpenAIGenerator(_azure_openai_client(settings), settings.azure_openai_deployment, settings.assistant_max_tokens)
    if provider == "anthropic":
        return ClaudeGenerator(
            _anthropic_client(settings), settings.assistant_model, settings.assistant_effort, settings.assistant_max_tokens
        )
    return ExtractiveGenerator()


def build_completer(settings: Settings) -> Completer | None:
    """LLM for knowledge-base chat, chosen like the help widget's. None = extractive (quote the best passage)."""
    provider = settings.resolve_provider()
    max_tokens = min(settings.assistant_max_tokens, 1024)
    if provider == "microsoft_foundry":
        from .llm.factory import build_foundry_chat_model

        return build_foundry_chat_model(settings)
    if provider == "azure_openai":
        return AzureOpenAICompleter(_azure_openai_client(settings), settings.azure_openai_deployment, max_tokens)
    if provider == "anthropic":
        return ClaudeCompleter(_anthropic_client(settings), settings.assistant_model, settings.assistant_effort, max_tokens)
    return None


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    bus: EventBus | None = None,
    generator: AnswerGenerator | None = None,
    fetch_plans: PlanFetcher | None = None,
    load_articles: ArticleLoader | None = None,
    verifier: TokenVerifier | None = None,
    account_fetcher: AccountFetcher | None = None,
    blob_store: BlobStore | None = None,
    search_backend: SearchBackend | None = None,
    completer: Literal["auto"] | Completer | None = "auto",
    ocr: OcrProvider | None = None,
) -> FastAPI:
    settings = settings or Settings()
    settings.assert_knowledge_config()
    settings.assert_llm_config()
    db = db or Database(settings.database_url)

    # Help widget (ADR-015/016)
    knowledge = KnowledgeBase(
        load_articles or build_loader(settings),
        fetch_plans if fetch_plans is not None else http_plan_fetcher(settings.product_url),
        settings.plan_refresh_seconds,
    )
    generator = generator or build_generator(settings)
    assistant = Assistant(
        knowledge,
        generator,
        settings.retrieval_top_k,
        account_fetcher or http_account_fetcher(settings.policy_url, settings.claims_url, settings.payment_url),
    )

    # Knowledge-base assistant (ADR-017)
    blobs = blob_store or build_blob_store(settings)
    search = search_backend or build_search_backend(settings, db.session)
    rag_chat = RagChat(
        search,
        build_completer(settings) if completer == "auto" else completer,
        UserRateLimiter(settings.chat_rate_limit_per_minute),
        settings.chat_top_k,
        settings.chat_history_messages,
    )
    if ocr is None:
        ocr = build_ocr(
            settings.ocr_provider,
            settings.azure_document_intelligence_endpoint,
            settings.azure_document_intelligence_key,
            settings.azure_timeout_seconds,
        )
    worker = IngestionWorker(db, blobs, search, settings, ocr)

    def start_worker(app: FastAPI) -> IngestionWorker | None:
        log.info(
            "assistant-service: %d help chunks, provider=%s, search=%s, storage=%s",
            len(knowledge.articles),
            generator.name,
            search.name,
            blobs.name,
        )
        return worker.start() if settings.ingestion_enabled else None

    return create_service_app(
        settings=settings,
        title="InsureFlow Assistant Service",
        description=(
            "Help widget (RAG over help articles and public plans; POST /ask is public) and the knowledge-base assistant "
            "(RAG over staff-uploaded PDFs with citations and saved conversations; signed-in users; documents need knowledge:manage)."
        ),
        routers=[router, kb_router],
        db=db,
        infra=INFRA,
        verifier=verifier,
        bus=bus,
        background=[start_worker],
        state={"assistant": assistant, "rag_chat": rag_chat, "blob_store": blobs, "search_backend": search, "ingestion_worker": worker},
    )
