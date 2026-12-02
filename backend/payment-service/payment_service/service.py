import hashlib
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import next_number, utcnow
from insureflow_common.errors import AppError, BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from insureflow_common.events import EventEnvelope, record_event
from insureflow_common.http import ServiceClient
from insureflow_common.security import Principal, ensure_owner_or_perm

from .db import NumberSequence, OutboxEvent
from .gateways import MockGateway, PaymentGateway
from .models import Payment, Refund, WebhookLog

PRODUCER = "payment-service"


class PaymentService:
    def __init__(self, session: Session, gateway: PaymentGateway, policy: ServiceClient | None = None) -> None:
        self.s, self.gw, self.policy = session, gateway, policy

    def _event(self, et: str, p: Payment, actor: Principal | None = None, causation: EventEnvelope | None = None, **extra: Any) -> None:
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type=et,
            actor=actor,
            causation=causation,
            payload={
                "payment_id": p.id,
                "payment_no": p.payment_no,
                "customer_id": p.customer_id,
                "purpose": p.purpose,
                "reference_id": p.reference_id,
                "amount": p.amount,
                **extra,
            },
        )

    def get(self, payment_id: uuid.UUID, lock: bool = False) -> Payment:
        stmt = select(Payment).where(Payment.id == payment_id)
        p = self.s.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
        if p is None:
            raise NotFoundError("Payment not found", code="PAYMENT_NOT_FOUND")
        return p

    def get_for(self, principal: Principal, payment_id: uuid.UUID) -> Payment:
        p = self.get(payment_id)
        ensure_owner_or_perm(principal, p.customer_id, "payments:read")
        return p

    def initiate(self, actor: Principal, idempotency_key: str, purpose: str, reference_id: uuid.UUID) -> tuple[Payment, bool]:
        """Returns (payment, created). Same key + same request returns the original payment; nothing is charged twice."""
        assert self.policy is not None
        req_hash = hashlib.sha256(f"{actor.user_id}|{purpose}|{reference_id}".encode()).hexdigest()
        existing = self.s.scalar(select(Payment).where(Payment.idempotency_key == idempotency_key))
        if existing is not None:
            if existing.request_hash != req_hash:
                raise ConflictError("This Idempotency-Key was already used for a different request", code="IDEMPOTENCY_KEY_REUSED")
            return existing, False
        active = self.s.scalars(
            select(Payment).where(
                Payment.reference_id == reference_id, Payment.purpose == purpose, Payment.status.in_(["PENDING", "SUCCEEDED"])
            )
        ).all()
        if any(p.status == "SUCCEEDED" for p in active):
            raise ConflictError("This has already been paid", code="ALREADY_PAID")
        pending = next((p for p in active if p.customer_id == actor.user_id), None)
        if pending is not None:
            return pending, False  # reuse the open checkout instead of creating a second charge
        payable = self.policy.get("/internal/payables", params={"purpose": purpose, "referenceId": str(reference_id)})
        if uuid.UUID(payable["customerId"]) != actor.user_id:
            raise NotFoundError("Nothing to pay for this reference", code="NOT_PAYABLE")
        amount = Decimal(str(payable["amount"]))
        payment_no = next_number(self.s, NumberSequence, "PAY")
        order = self.gw.create_order(amount, payment_no)
        p = Payment(
            payment_no=payment_no,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            customer_id=actor.user_id,
            purpose=purpose,
            reference_id=reference_id,
            description=payable["description"],
            amount=amount,
            provider=self.gw.name,
            provider_order_id=order["orderId"],
        )
        self.s.add(p)
        self.s.flush()
        self._event("PaymentInitiated", p, actor)
        return p, True

    def _finalise(self, p: Payment, actor: Principal | None) -> Payment:
        """Decide the outcome only from the provider's own status - never from what the browser claims."""
        if p.status != "PENDING":
            return p
        status = self.gw.fetch_status(p.provider_order_id)
        if status["status"] == "paid":
            if Decimal(status["amount"]) != Decimal(p.amount):
                p.status, p.failure_reason = "FAILED", "Amount mismatch reported by provider"
                self._event("PaymentFailed", p, actor, reason=p.failure_reason)
                return p
            p.status, p.provider_payment_id, p.verified_at = "SUCCEEDED", status["paymentId"], utcnow()
            self._event("PaymentSucceeded", p, actor, description=p.description)
        elif status["status"] == "failed":
            p.status, p.failure_reason = "FAILED", "Declined by payment provider"
            self._event("PaymentFailed", p, actor, reason=p.failure_reason)
        return p

    def verify(self, actor: Principal, payment_id: uuid.UUID, provider_payment_id: str, signature: str) -> Payment:
        p = self.get(payment_id, lock=True)
        ensure_owner_or_perm(actor, p.customer_id, "payments:read")
        if p.status == "PENDING" and not self.gw.verify_signature(p.provider_order_id, provider_payment_id, signature):
            raise AppError("Payment signature could not be verified", code="INVALID_SIGNATURE", status_code=400)
        return self._finalise(p, actor)

    def refresh(self, actor: Principal, payment_id: uuid.UUID) -> Payment:
        """Re-check a pending payment with the provider (e.g. after a failed checkout)."""
        p = self.get(payment_id, lock=True)
        ensure_owner_or_perm(actor, p.customer_id, "payments:read")
        return self._finalise(p, actor)

    def webhook(self, body: bytes, signature: str, data: dict[str, Any]) -> str:
        valid = self.gw.verify_webhook(body, signature)
        event_id = str(data.get("eventId") or "")
        if not event_id:
            raise AppError("Missing eventId", code="INVALID_WEBHOOK", status_code=400)
        if self.s.scalar(select(WebhookLog).where(WebhookLog.provider_event_id == event_id)):
            return "duplicate"
        self.s.add(
            WebhookLog(
                provider=self.gw.name,
                provider_event_id=event_id,
                signature_valid=valid,
                payload={k: v for k, v in data.items() if k in {"eventId", "orderId", "status"}},
            )
        )
        if not valid:
            self.s.commit()
            raise AppError("Invalid webhook signature", code="INVALID_SIGNATURE", status_code=401)
        p = self.s.scalar(select(Payment).where(Payment.provider_order_id == data.get("orderId")).with_for_update())
        if p is None:
            return "unknown-order"
        self._finalise(p, None)
        return p.status

    def mock_complete(self, actor: Principal, order_id: str, success: bool) -> dict[str, Any]:
        if not isinstance(self.gw, MockGateway):
            raise ForbiddenError("Mock checkout is only available with the mock provider")
        p = self.s.scalar(select(Payment).where(Payment.provider_order_id == order_id))
        if p is None or p.customer_id != actor.user_id:
            raise NotFoundError("Order not found")
        return self.gw.complete(order_id, success)

    def refund(
        self, p: Payment, amount: Decimal, reason: str, source: str, actor: Principal | None, causation: EventEnvelope | None = None
    ) -> Refund:
        if p.status not in {"SUCCEEDED", "PARTIALLY_REFUNDED"}:
            raise BusinessRuleError(f"Cannot refund a payment that is {p.status}", code="NOT_REFUNDABLE")
        remaining = Decimal(p.amount) - Decimal(p.refunded_amount)
        if amount > remaining:
            raise BusinessRuleError(f"Refund exceeds refundable amount ({remaining})", code="REFUND_TOO_LARGE")
        provider_ref = self.gw.refund(p.provider_payment_id or "", p.provider_order_id, amount)
        r = Refund(
            refund_no=next_number(self.s, NumberSequence, "RFD"),
            payment_id=p.id,
            amount=amount,
            reason=reason,
            source=source,
            provider_refund_id=provider_ref,
            created_by=actor.user_id if actor and not actor.is_service else None,
        )
        p.refunds.append(r)
        p.refunded_amount = Decimal(p.refunded_amount) + amount
        p.status = "REFUNDED" if p.refunded_amount >= Decimal(p.amount) else "PARTIALLY_REFUNDED"
        self.s.flush()
        self._event("RefundProcessed", p, actor, causation, refund_id=r.id, refund_no=r.refund_no, refund_amount=amount, source=source)
        return r

    def search(
        self,
        principal: Principal,
        status: str | None,
        purpose: str | None,
        customer_id: uuid.UUID | None,
        q: str | None,
        page: int,
        size: int,
    ) -> tuple[list[Payment], int]:
        stmt = select(Payment)
        if principal.is_customer:
            stmt = stmt.where(Payment.customer_id == principal.user_id)
        elif not principal.has("payments:read"):
            raise ForbiddenError("You do not have permission for this action")
        elif customer_id:
            stmt = stmt.where(Payment.customer_id == customer_id)
        if status:
            stmt = stmt.where(Payment.status.in_(status.split(",")))
        if purpose:
            stmt = stmt.where(Payment.purpose == purpose)
        if q:
            stmt = stmt.where(
                or_(Payment.payment_no.ilike(f"%{q}%"), Payment.provider_order_id.ilike(f"%{q}%"), Payment.description.ilike(f"%{q}%"))
            )
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Payment.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def list_refunds(self, page: int, size: int) -> tuple[list[Refund], int]:
        total = self.s.scalar(select(func.count()).select_from(Refund)) or 0
        return list(self.s.scalars(select(Refund).order_by(Refund.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def stats(self) -> dict[str, Any]:
        collected = (
            self.s.scalar(
                select(func.coalesce(func.sum(Payment.amount - Payment.refunded_amount), 0)).where(
                    Payment.status.in_(["SUCCEEDED", "PARTIALLY_REFUNDED", "REFUNDED"])
                )
            )
            or 0
        )
        by_status = dict(self.s.execute(select(Payment.status, func.count()).group_by(Payment.status)).all())  # type: ignore[arg-type]
        today = date.today()
        months = []
        for i in range(5, -1, -1):
            y, m = (today.year, today.month - i) if today.month - i > 0 else (today.year - 1, today.month - i + 12)
            amt = (
                self.s.scalar(
                    select(func.coalesce(func.sum(Payment.amount), 0)).where(
                        Payment.status.in_(["SUCCEEDED", "PARTIALLY_REFUNDED", "REFUNDED"]),
                        extract("year", Payment.verified_at) == y,
                        extract("month", Payment.verified_at) == m,
                    )
                )
                or 0
            )
            months.append({"month": f"{y}-{m:02d}", "amount": str(Decimal(amt).quantize(Decimal("0.01")))})
        return {
            "totalCollected": str(Decimal(collected).quantize(Decimal("0.01"))),
            "byStatus": by_status,
            "failedPayments": by_status.get("FAILED", 0),
            "monthlyRevenue": months,
        }
