import json
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.errors import AppError, BusinessRuleError
from insureflow_common.schemas import Page
from insureflow_common.security import CurrentPrincipal, CustomerPrincipal, Principal, ServicePrincipal, require_permissions

from .gateways import build_gateway
from .models import Payment
from .receipts import receipt_pdf
from .schemas import MockCompleteRequest, PaymentCreate, PaymentOut, RefundIn, RefundOut, VerifyRequest
from .service import PaymentService

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1", tags=["payments"])
internal = APIRouter(prefix="/internal", tags=["internal"])
Refunder = Annotated[Principal, Depends(require_permissions("payments:refund"))]


def svc(request: Request, db: DB) -> PaymentService:
    s = request.app.state.settings
    return PaymentService(db, build_gateway(s.payment_provider, db, s.mock_payment_secret), request.app.state.clients.get("policy"))


Svc = Annotated[PaymentService, Depends(svc)]


def out(p: Payment, checkout: bool = False) -> PaymentOut:
    o = PaymentOut.model_validate(p)
    if checkout and p.status == "PENDING":
        o.checkout = {
            "provider": p.provider,
            "orderId": p.provider_order_id,
            "amount": str(p.amount),
            "currency": p.currency,
            "description": p.description,
        }
    return o


@router.post("/payments", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def initiate(
    body: PaymentCreate,
    p: CustomerPrincipal,
    service: Svc,
    db: DB,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
) -> PaymentOut:
    payment, created = service.initiate(p, idempotency_key, body.purpose, body.reference_id)
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return out(payment, checkout=True)


@router.get("/payments", response_model=Page[PaymentOut])
def list_payments(
    p: CurrentPrincipal,
    service: Svc,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    purpose: str | None = None,
    customer_id: Annotated[uuid.UUID | None, Query(alias="customerId")] = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[PaymentOut]:
    rows, total = service.search(p, status_filter, purpose, customer_id, q, page, page_size)
    return Page[PaymentOut](items=[out(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/payments/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> PaymentOut:
    return out(service.get_for(p, payment_id), checkout=p.is_customer)


@router.post("/payments/{payment_id}/verify", response_model=PaymentOut)
def verify(payment_id: uuid.UUID, body: VerifyRequest, p: CurrentPrincipal, service: Svc, db: DB) -> PaymentOut:
    payment = service.verify(p, payment_id, body.provider_payment_id, body.signature)
    db.commit()
    return out(payment)


@router.post("/payments/{payment_id}/refresh", response_model=PaymentOut)
def refresh(payment_id: uuid.UUID, p: CurrentPrincipal, service: Svc, db: DB) -> PaymentOut:
    payment = service.refresh(p, payment_id)
    db.commit()
    return out(payment, checkout=p.is_customer)


@router.get("/payments/{payment_id}/receipt")
def receipt(payment_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> Response:
    payment = service.get_for(p, payment_id)
    if payment.status not in {"SUCCEEDED", "PARTIALLY_REFUNDED", "REFUNDED"}:
        raise BusinessRuleError("A receipt is only available for successful payments", code="NO_RECEIPT")
    return Response(
        receipt_pdf(payment),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="receipt-{payment.payment_no}.pdf"'},
    )


@router.post("/payments/mock-gateway/{order_id}/complete")
def mock_complete(order_id: str, body: MockCompleteRequest, p: CustomerPrincipal, service: Svc, db: DB) -> dict[str, Any]:
    """Simulates the customer finishing checkout on the provider's page (mock provider only)."""
    result = service.mock_complete(p, order_id, body.outcome == "SUCCESS")
    db.commit()
    return result


@router.post("/payments/webhooks/{provider}")
async def webhook(provider: str, request: Request, db: DB) -> dict[str, str]:
    s = request.app.state.settings
    if provider != s.payment_provider:
        raise AppError("Unknown provider", code="NOT_FOUND", status_code=404)
    body = await request.body()
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AppError("Invalid JSON", code="INVALID_WEBHOOK", status_code=400) from exc
    service = PaymentService(db, build_gateway(s.payment_provider, db, s.mock_payment_secret))
    result = service.webhook(body, request.headers.get("x-webhook-signature", ""), data)
    db.commit()
    return {"result": result}


@router.post("/refunds", response_model=RefundOut, status_code=status.HTTP_201_CREATED)
def create_refund(body: RefundIn, actor: Refunder, service: Svc, db: DB) -> Any:
    payment = service.get(body.payment_id, lock=True)
    r = service.refund(payment, Decimal(body.amount), body.reason, "MANUAL", actor)
    db.commit()
    return r


@router.get("/refunds", response_model=Page[RefundOut])
def list_refunds(
    _: Annotated[Principal, Depends(require_permissions("payments:read"))],
    service: Svc,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[RefundOut]:
    rows, total = service.list_refunds(page, page_size)
    return Page[RefundOut](items=[RefundOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@internal.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, Any]:
    return service.stats()
