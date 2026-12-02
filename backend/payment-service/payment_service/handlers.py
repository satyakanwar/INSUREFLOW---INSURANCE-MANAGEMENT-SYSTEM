import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from insureflow_common.events import EventEnvelope, EventHandlers

from .config import Settings
from .gateways import build_gateway
from .service import PaymentService


def build_handlers(settings: Settings) -> EventHandlers:
    handlers = EventHandlers()

    def svc(session: Session) -> PaymentService:
        return PaymentService(session, build_gateway(settings.payment_provider, session, settings.mock_payment_secret))

    @handlers.on("PolicyCancelled")
    def on_cancelled(session: Session, env: EventEnvelope) -> None:
        amount = Decimal(str(env.payload.get("refund_amount") or 0))
        if amount <= 0:
            return
        service = svc(session)
        payment = service.get(uuid.UUID(env.payload["payment_id"]), lock=True)
        service.refund(
            payment,
            amount,
            f"Policy {env.payload.get('policy_no')} cancelled: {env.payload.get('refund_basis')}",
            "CANCELLATION",
            None,
            env,
        )

    @handlers.on("PolicyCreationFailed")
    def on_creation_failed(session: Session, env: EventEnvelope) -> None:
        service = svc(session)
        payment = service.get(uuid.UUID(env.payload["payment_id"]), lock=True)
        remaining = Decimal(payment.amount) - Decimal(payment.refunded_amount)
        if remaining > 0 and payment.status in {"SUCCEEDED", "PARTIALLY_REFUNDED"}:
            service.refund(payment, remaining, f"Automatic refund: {env.payload.get('reason')}", "AUTO_COMPENSATION", None, env)

    return handlers
