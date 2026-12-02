import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Page
from insureflow_common.security import CurrentPrincipal, CustomerPrincipal, ServicePrincipal

from .models import Quote
from .schemas import Estimate, QuoteOut, QuoteRequest, RenewalQuoteRequest, UseQuote
from .service import QuotationService

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/quotes", tags=["quotes"])
internal = APIRouter(prefix="/internal", tags=["internal"])


def svc(request: Request, db: DB) -> QuotationService:
    c = request.app.state.clients
    return QuotationService(db, c["product"], c.get("policy"), request.app.state.settings.quote_validity_days)


Svc = Annotated[QuotationService, Depends(svc)]


def quote_out(q: Quote) -> QuoteOut:
    data: dict[str, Any] = {k: getattr(q, k) for k in QuoteOut.model_fields if hasattr(q, k) and k not in {"status", "breakdown"}}
    return QuoteOut.model_validate({**data, "status": q.effective_status, "breakdown": q.breakdown})


@router.post("/estimate", response_model=Estimate)
def estimate(body: QuoteRequest, service: Svc) -> Estimate:
    """Public premium calculator. Nothing is saved."""
    pricing, r = service.estimate(body.plan_id, body.sum_insured, body.members)
    return Estimate(
        plan_id=body.plan_id,
        plan_name=pricing["plan"]["name"],
        sum_insured=body.sum_insured,
        members=body.members,
        breakdown=r["lines"],
        **{
            k: r[k]
            for k in (
                "rating_version",
                "base_premium",
                "loading_amount",
                "discount_amount",
                "net_premium",
                "tax_code",
                "tax_rate",
                "tax_amount",
                "total_premium",
            )
        },
    )


@router.post("", response_model=QuoteOut, status_code=status.HTTP_201_CREATED)
def create(body: QuoteRequest, p: CustomerPrincipal, service: Svc, db: DB) -> QuoteOut:
    q = service.create(p, body.plan_id, body.sum_insured, body.members)
    db.commit()
    return quote_out(q)


@router.post("/renewal", response_model=QuoteOut, status_code=status.HTTP_201_CREATED)
def renewal(body: RenewalQuoteRequest, p: CustomerPrincipal, service: Svc, db: DB) -> QuoteOut:
    q = service.renewal(p, body.policy_id)
    db.commit()
    return quote_out(q)


@router.get("", response_model=Page[QuoteOut])
def list_quotes(
    p: CurrentPrincipal,
    service: Svc,
    customer_id: Annotated[uuid.UUID | None, Query(alias="customerId")] = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[QuoteOut]:
    if p.is_customer:
        customer_id = p.user_id
    elif not p.has("applications:read"):
        from insureflow_common.errors import ForbiddenError

        raise ForbiddenError("You do not have permission for this action")
    rows, total = service.search(customer_id, page, page_size)
    return Page[QuoteOut](items=[quote_out(q) for q in rows], total=total, page=page, page_size=page_size)


@router.get("/{quote_id}", response_model=QuoteOut)
def get_quote(quote_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> QuoteOut:
    return quote_out(service.get_for(p, quote_id))


@internal.get("/quotes/{quote_id}", response_model=QuoteOut)
def internal_quote(quote_id: uuid.UUID, _: ServicePrincipal, service: Svc) -> QuoteOut:
    return quote_out(service.get(quote_id))


@internal.post("/quotes/{quote_id}/use", response_model=QuoteOut)
def use_quote(quote_id: uuid.UUID, body: UseQuote, _: ServicePrincipal, service: Svc, db: DB) -> QuoteOut:
    q = service.use(quote_id, body.reference_id)
    db.commit()
    return quote_out(q)


@internal.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, int]:
    return service.stats()


_ = Decimal  # keep Decimal import for OpenAPI examples
