import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Page
from insureflow_common.security import CurrentPrincipal, CustomerPrincipal, Principal, ServicePrincipal, require_permissions

from .schemas import AssignIn, ClaimCreate, ClaimOut, ClaimSummary, DecisionIn, InfoRequestIn, RespondIn, SettlementIn
from .service import ClaimsService

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/claims", tags=["claims"])
internal = APIRouter(prefix="/internal", tags=["internal"])
Officer = Annotated[Principal, Depends(require_permissions("claims:decide"))]
Settler = Annotated[Principal, Depends(require_permissions("claims:settle"))]


def svc(request: Request, db: DB) -> ClaimsService:
    return ClaimsService(db, request.app.state.clients.get("policy"), request.app.state.settings.high_value_claim_limit)


Svc = Annotated[ClaimsService, Depends(svc)]


@router.post("", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
def submit(body: ClaimCreate, p: CustomerPrincipal, service: Svc, db: DB) -> Any:
    c = service.submit(p, body)
    db.commit()
    return c


@router.get("", response_model=Page[ClaimSummary])
def list_claims(
    p: CurrentPrincipal,
    service: Svc,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    assigned_to: Annotated[uuid.UUID | None, Query(alias="assignedTo")] = None,
    policy_id: Annotated[uuid.UUID | None, Query(alias="policyId")] = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[ClaimSummary]:
    rows, total = service.search(p, status_filter, assigned_to, policy_id, q, page, page_size)
    return Page[ClaimSummary](items=[ClaimSummary.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/{claim_id}", response_model=ClaimOut)
def get_claim(claim_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> Any:
    return service.get_for(p, claim_id)


@router.post("/{claim_id}/assign", response_model=ClaimOut)
def assign(claim_id: uuid.UUID, body: AssignIn, p: Officer, service: Svc, db: DB) -> Any:
    c = service.assign(p, claim_id, body.officer_id)
    db.commit()
    return c


@router.post("/{claim_id}/request-info", response_model=ClaimOut)
def request_info(claim_id: uuid.UUID, body: InfoRequestIn, p: Officer, service: Svc, db: DB) -> Any:
    c = service.request_info(p, claim_id, body.message)
    db.commit()
    return c


@router.post("/{claim_id}/respond", response_model=ClaimOut)
def respond(claim_id: uuid.UUID, body: RespondIn, p: CustomerPrincipal, service: Svc, db: DB) -> Any:
    c = service.respond(p, claim_id, body.response, body.document_ids)
    db.commit()
    return c


@router.post("/{claim_id}/decision", response_model=ClaimOut)
def decide(claim_id: uuid.UUID, body: DecisionIn, p: Officer, service: Svc, db: DB) -> Any:
    c = service.decide(p, claim_id, body.decision, body.approved_amount, body.reason)
    db.commit()
    return c


@router.post("/{claim_id}/settlement/initiate", response_model=ClaimOut)
def initiate(claim_id: uuid.UUID, p: Settler, service: Svc, db: DB) -> Any:
    c = service.initiate_settlement(p, claim_id)
    db.commit()
    return c


@router.post("/{claim_id}/settlement/complete", response_model=ClaimOut)
def complete(claim_id: uuid.UUID, body: SettlementIn, p: Settler, service: Svc, db: DB) -> Any:
    c = service.complete_settlement(p, claim_id, body.reference_no, body.settled_on, body.amount)
    db.commit()
    return c


@internal.get("/claims/{claim_id}/owner")
def owner(claim_id: uuid.UUID, _: ServicePrincipal, service: Svc) -> dict[str, str]:
    c = service.get(claim_id)
    return {"customerId": str(c.customer_id), "claimNo": c.claim_no}


@internal.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, Any]:
    return service.stats()
