"""Event consumers for Policy Service."""

from typing import Any

from sqlalchemy.orm import Session

from insureflow_common.events import EventEnvelope, EventHandlers

from .config import Settings
from .service import PolicyService


def build_handlers(settings: Settings, clients: dict[str, Any]) -> EventHandlers:
    handlers = EventHandlers()

    def svc(session: Session) -> PolicyService:
        return PolicyService(session, settings, clients.get("quotation"), clients.get("customer"))

    @handlers.on("PaymentSucceeded")
    def payment_succeeded(session: Session, env: EventEnvelope) -> None:
        svc(session).on_payment_succeeded(env)

    @handlers.on("KycVerified", "KycRejected", "KycSubmitted")
    def kyc(session: Session, env: EventEnvelope) -> None:
        svc(session).on_kyc_changed(env)

    @handlers.on("ClaimApproved")
    def claim_approved(session: Session, env: EventEnvelope) -> None:
        svc(session).on_claim_approved(env)

    return handlers
