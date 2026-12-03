from typing import Any

from sqlalchemy.orm import Session

from insureflow_common.events import EventEnvelope, EventHandlers

from .config import Settings
from .service import DocumentService
from .storage import Storage


def build_handlers(settings: Settings, storage: Storage, clients: dict[str, Any]) -> EventHandlers:
    handlers = EventHandlers()

    @handlers.on("PolicyActivated", "PolicyRenewed")
    def generate(session: Session, env: EventEnvelope) -> None:
        DocumentService(
            session,
            storage,
            clients,
            settings.download_signing_key,
            settings.max_upload_mb,
            container_for=settings.container_for,
            legacy_container=settings.azure_storage_container,
        ).generate_policy_pdf(env)

    return handlers
