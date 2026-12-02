"""Policy Service. Run: uvicorn policy_service.main:create_application --factory --app-dir backend/policy-service --port 8005"""

import logging
import threading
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
from .routes import apps, internal, pols
from .service import PolicyService

log = logging.getLogger("policy.scheduler")


class DailyJob(threading.Thread):
    """Expiries and renewal reminders. Safe to run on several instances (row locks + unique reminder rows)."""

    def __init__(self, db: Database, settings: Settings, clients: dict[str, Any]) -> None:
        super().__init__(daemon=True, name="policy-daily-job")
        self.db, self.settings, self.clients = db, settings, clients
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(5 if not hasattr(self, "_ran") else self.settings.renewal_scan_interval_seconds):
            self._ran = True
            try:
                with self.db.session() as s:
                    result = PolicyService(s, self.settings).run_daily()
                    s.commit()
                if any(result.values()):
                    log.info("Daily job: %s", result)
            except Exception as exc:  # noqa: BLE001
                log.warning("Daily job failed: %s", exc)

    def stop(self) -> None:
        self._stop_event.set()


def default_clients(settings: Settings) -> dict[str, Any]:
    tokens = ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
    return {
        "quotation": ServiceClient("quotation-service", settings.quotation_service_url, tokens),
        "customer": ServiceClient("customer-service", settings.customer_service_url, tokens),
    }


def create_application(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    verifier: TokenVerifier | None = None,
    bus: EventBus | None = None,
    clients: dict[str, Any] | None = None,
    run_scheduler: bool = True,
) -> FastAPI:
    settings = settings or Settings()
    db = db or Database(settings.database_url)
    clients = clients or default_clients(settings)

    def start_job(app: FastAPI) -> DailyJob | None:
        if not run_scheduler or settings.event_bus == "memory":
            return None
        job = DailyJob(db, settings, clients)  # type: ignore[arg-type]
        job.start()
        return job

    return create_service_app(
        settings=settings,
        title="InsureFlow Policy Service",
        description="Applications, underwriting, policy issuance, activation, renewal, cancellation and policy history.",
        routers=[apps, pols, internal],
        db=db,
        infra=INFRA,
        handlers=build_handlers(settings, clients),
        verifier=verifier,
        bus=bus,
        background=[start_job],
        state={"clients": clients},
    )
