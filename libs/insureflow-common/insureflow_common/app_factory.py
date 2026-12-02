"""Builds a FastAPI app with the standard middleware, error handling, health checks and event plumbing."""

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .bus import EventBus, InMemoryBroker, NullBus, OutboxRelay, RabbitMQBus, RabbitMQConsumer
from .db import Database
from .errors import DependencyUnavailableError, install_error_handlers
from .events import EventHandlers, process_event
from .logging_setup import configure_logging
from .security import TokenVerifier
from .settings import ServiceSettings

log = logging.getLogger("insureflow.app")


def build_verifier(settings: ServiceSettings) -> TokenVerifier:
    return TokenVerifier(
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        jwks_url=settings.auth_jwks_url,
        public_key_path=settings.jwt_public_key_path,
    )


def build_bus(settings: ServiceSettings, broker: InMemoryBroker | None = None) -> EventBus:
    if settings.event_bus == "rabbitmq":
        return RabbitMQBus(settings.rabbitmq_url)
    if settings.event_bus == "memory":
        return broker or InMemoryBroker()
    return NullBus()


def create_service_app(
    *,
    settings: ServiceSettings,
    title: str,
    description: str,
    routers: Sequence[APIRouter],
    db: Database,
    infra: tuple[Any, Any, Any] | None = None,
    handlers: EventHandlers | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    background: Sequence[Callable[[FastAPI], Any]] = (),
    state: dict[str, Any] | None = None,
) -> FastAPI:
    settings.assert_production_safe()
    outbox_model, processed_model, _ = infra if infra else (None, None, None)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.service_name, settings.log_level, settings.log_json)
        threads: list[Any] = []
        if settings.event_bus == "rabbitmq":
            if outbox_model is not None:
                relay = OutboxRelay(db, outbox_model, app.state.bus, settings.outbox_poll_seconds)
                relay.start()
                threads.append(relay)
            if handlers is not None and processed_model is not None:
                consumer = RabbitMQConsumer(
                    settings.rabbitmq_url,
                    f"{settings.service_name.replace('-service', '')}.events",
                    handlers.binding_keys(),
                    lambda msg: process_event(db, processed_model, handlers, msg),
                    max_retries=settings.consumer_max_retries,
                )
                consumer.start()
                threads.append(consumer)
        for starter in background:
            t = starter(app)
            if t is not None:
                threads.append(t)
        log.info("%s started (env=%s, bus=%s)", settings.service_name, settings.app_env, settings.event_bus)
        try:
            yield
        finally:
            for t in threads:
                t.stop()
            log.info("%s stopped", settings.service_name)

    app = FastAPI(
        title=title,
        description=description,
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "prod" else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.verifier = verifier or build_verifier(settings)
    app.state.bus = bus or build_bus(settings)
    app.state.infra = infra
    app.state.handlers = handlers
    for k, v in (state or {}).items():
        setattr(app.state, k, v)

    from .middleware import CorrelationIdMiddleware

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["authorization", "content-type", "idempotency-key", "x-correlation-id"],
        )
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok", "service": settings.service_name}

    @app.get("/health/ready", tags=["health"])
    def ready() -> dict[str, str]:
        try:
            db.ping()
        except Exception as exc:
            raise DependencyUnavailableError("Database not reachable") from exc
        return {"status": "ready", "service": settings.service_name}

    for router in routers:
        app.include_router(router)
    return app
