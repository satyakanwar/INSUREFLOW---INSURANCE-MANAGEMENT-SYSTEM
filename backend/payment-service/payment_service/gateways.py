"""Payment provider integration boundary. Swap MockGateway for a real provider without touching business logic."""

import hashlib
import hmac
import secrets
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy.orm import Session

from insureflow_common.errors import AppError, NotFoundError

from .models import MockGatewayOrder


class PaymentGateway(Protocol):
    name: str

    def create_order(self, amount: Decimal, receipt: str) -> dict[str, Any]: ...

    def fetch_status(self, order_id: str) -> dict[str, Any]: ...

    def verify_signature(self, order_id: str, payment_id: str, signature: str) -> bool: ...

    def verify_webhook(self, body: bytes, signature: str) -> bool: ...

    def refund(self, payment_id: str, order_id: str, amount: Decimal) -> str: ...


def hmac_hex(secret: str, message: str | bytes) -> str:
    data = message.encode() if isinstance(message, str) else message
    return hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


class MockGateway:
    """Behaves like a hosted checkout (Razorpay-style signatures) but keeps its state in a local table."""

    name = "mock"

    def __init__(self, session: Session, secret: str) -> None:
        if not secret:
            raise AppError("MOCK_PAYMENT_SECRET is not configured", code="CONFIG", status_code=500)
        self.s, self.secret = session, secret

    def create_order(self, amount: Decimal, receipt: str) -> dict[str, Any]:
        order_id = f"order_mock_{secrets.token_hex(8)}"
        self.s.add(MockGatewayOrder(order_id=order_id, amount=amount))
        return {"orderId": order_id, "amount": str(amount), "currency": "INR", "provider": self.name}

    def _order(self, order_id: str) -> MockGatewayOrder:
        o = self.s.get(MockGatewayOrder, order_id)
        if o is None:
            raise NotFoundError("Order not found at provider")
        return o

    def complete(self, order_id: str, success: bool) -> dict[str, Any]:
        """What the customer does on the provider's page. Returns what the provider gives back to the browser."""
        o = self._order(order_id)
        if o.status != "created":
            raise AppError(f"Order already {o.status}", code="ORDER_CLOSED", status_code=409)
        if not success:
            o.status = "failed"
            return {"status": "failed", "orderId": order_id}
        o.status, o.payment_id = "paid", f"pay_mock_{secrets.token_hex(8)}"
        return {
            "status": "paid",
            "orderId": order_id,
            "providerPaymentId": o.payment_id,
            "signature": hmac_hex(self.secret, f"{order_id}|{o.payment_id}"),
        }

    def fetch_status(self, order_id: str) -> dict[str, Any]:
        o = self._order(order_id)
        return {"status": o.status, "paymentId": o.payment_id, "amount": Decimal(o.amount)}

    def verify_signature(self, order_id: str, payment_id: str, signature: str) -> bool:
        return hmac.compare_digest(hmac_hex(self.secret, f"{order_id}|{payment_id}"), signature or "")

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        return hmac.compare_digest(hmac_hex(self.secret, body), signature or "")

    def refund(self, payment_id: str, order_id: str, amount: Decimal) -> str:
        o = self._order(order_id)
        if o.status != "paid" or Decimal(o.refunded) + amount > Decimal(o.amount):
            raise AppError("Provider rejected the refund", code="PROVIDER_REFUND_REJECTED", status_code=422)
        o.refunded = Decimal(o.refunded) + amount
        return f"rfnd_mock_{secrets.token_hex(8)}"


class RazorpayGateway:  # pragma: no cover - integration point for a future phase
    """Placeholder: implement with the provider SDK. Keep the same interface; never store card data."""

    name = "razorpay"

    def __init__(self, *_: Any, **__: Any) -> None:
        raise AppError("Razorpay integration is not enabled in this build", code="PROVIDER_NOT_AVAILABLE", status_code=501)


def build_gateway(provider: str, session: Session, secret: str) -> PaymentGateway:
    if provider == "mock":
        return MockGateway(session, secret)
    if provider == "razorpay":
        return RazorpayGateway()  # type: ignore[return-value]
    raise AppError(f"Unknown payment provider {provider}", code="CONFIG", status_code=500)
