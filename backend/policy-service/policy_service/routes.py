import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Page
from insureflow_common.security import CurrentPrincipal, CustomerPrincipal, Principal, ServicePrincipal, require_permissions

from .domain import renewal_open
from .models import Application, Policy
from .schemas import (
    ApplicationCreate,
    ApplicationOut,
    ApplicationSummary,
    ApplicationUpdate,
    AssignRequest,
    CancellationDecisionIn,
    CancellationIn,
    DecisionIn,
    HistoryOut,
    InfoRequestIn,
    InfoResponseIn,
    PayableOut,
    PolicyOut,
    RenewalOut,
    RenewRequest,
    SubmitRequest,
)
from .service import PolicyService

DB = Annotated[Session, Depends(get_session)]
apps = APIRouter(prefix="/api/v1/applications", tags=["applications"])
pols = APIRouter(prefix="/api/v1/policies", tags=["policies"])
internal = APIRouter(prefix="/internal", tags=["internal"])
Decider = Annotated[Principal, Depends(require_permissions("applications:decide"))]
Manager = Annotated[Principal, Depends(require_permissions("policies:manage"))]


def svc(request: Request, db: DB) -> PolicyService:
    c = request.app.state.clients
    return PolicyService(db, request.app.state.settings, c.get("quotation"), c.get("customer"))


Svc = Annotated[PolicyService, Depends(svc)]


def app_out(a: Application, viewer: Principal) -> ApplicationOut:
    out = ApplicationOut.model_validate(a)
    if viewer.is_staff and not viewer.has("applications:read"):
        out.members = [{k: v for k, v in m.items() if k != "medicalHistory"} for m in out.members]
    return out


def policy_out(p: Policy, service: PolicyService) -> PolicyOut:
    canc = service.open_cancellation(p.id)
    ren = service.pending_renewal(p.id)
    data: dict[str, Any] = {k: getattr(p, k) for k in PolicyOut.model_fields if hasattr(p, k)}
    data.update(
        remaining_sum_insured=Decimal(p.sum_insured) - Decimal(p.claims_approved_total),
        renewal_open=renewal_open(p.status, p.end_date, date.today(), service.settings.renewal_window_days),
        pending_renewal_id=ren.id if ren else None,
        terms=p.terms,
        cancellation={
            "status": canc.status,
            "reason": canc.reason,
            "refundAmount": str(canc.refund_amount) if canc.refund_amount is not None else None,
            "decisionNote": canc.decision_note,
            "requestedAt": canc.requested_at.isoformat(),
        }
        if canc
        else None,
    )
    return PolicyOut.model_validate(data)


# ---------------- applications
@apps.post("", response_model=ApplicationOut, status_code=status.HTTP_201_CREATED)
def create_application(body: ApplicationCreate, p: CustomerPrincipal, service: Svc, db: DB) -> ApplicationOut:
    a = service.create_application(p, body.quote_id, body.members, body.nominee, body.document_ids)
    db.commit()
    return app_out(a, p)


@apps.get("", response_model=Page[ApplicationSummary])
def list_applications(
    p: CurrentPrincipal,
    service: Svc,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    assigned_to: Annotated[uuid.UUID | None, Query(alias="assignedTo")] = None,
    customer_id: Annotated[uuid.UUID | None, Query(alias="customerId")] = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[ApplicationSummary]:
    rows, total = service.list_applications(p, status_filter, assigned_to, customer_id, q, page, page_size)
    return Page[ApplicationSummary](items=[ApplicationSummary.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@apps.get("/{app_id}", response_model=ApplicationOut)
def get_application(app_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> ApplicationOut:
    return app_out(service.application_for(p, app_id), p)


@apps.put("/{app_id}", response_model=ApplicationOut)
def update_application(app_id: uuid.UUID, body: ApplicationUpdate, p: CustomerPrincipal, service: Svc, db: DB) -> ApplicationOut:
    a = service.update_application(p, app_id, body.members, body.nominee, body.document_ids)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/submit", response_model=ApplicationOut)
def submit(app_id: uuid.UUID, body: SubmitRequest, p: CustomerPrincipal, service: Svc, db: DB) -> ApplicationOut:
    a = service.submit(p, app_id, body.declarations_accepted)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/withdraw", response_model=ApplicationOut)
def withdraw(app_id: uuid.UUID, p: CustomerPrincipal, service: Svc, db: DB) -> ApplicationOut:
    a = service.withdraw(p, app_id)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/respond", response_model=ApplicationOut)
def respond(app_id: uuid.UUID, body: InfoResponseIn, p: CustomerPrincipal, service: Svc, db: DB) -> ApplicationOut:
    a = service.respond(p, app_id, body.response, body.document_ids)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/assign", response_model=ApplicationOut)
def assign(app_id: uuid.UUID, body: AssignRequest, p: Decider, service: Svc, db: DB) -> ApplicationOut:
    a = service.assign(p, app_id, body.underwriter_id)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/request-info", response_model=ApplicationOut)
def request_info(app_id: uuid.UUID, body: InfoRequestIn, p: Decider, service: Svc, db: DB) -> ApplicationOut:
    a = service.request_info(p, app_id, body.message)
    db.commit()
    return app_out(a, p)


@apps.post("/{app_id}/decision", response_model=ApplicationOut)
def decide(app_id: uuid.UUID, body: DecisionIn, p: Decider, service: Svc, db: DB) -> ApplicationOut:
    a = service.decide(p, app_id, body.decision, body.reason)
    db.commit()
    return app_out(a, p)


# ---------------- policies
@pols.get("", response_model=Page[PolicyOut])
def list_policies(
    p: CurrentPrincipal,
    service: Svc,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    customer_id: Annotated[uuid.UUID | None, Query(alias="customerId")] = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[PolicyOut]:
    rows, total = service.list_policies(p, status_filter, customer_id, q, page, page_size)
    return Page[PolicyOut](items=[policy_out(r, service) for r in rows], total=total, page=page, page_size=page_size)


@pols.post("/jobs/run-daily")
def run_daily(_: Manager, service: Svc, db: DB) -> dict[str, int]:
    """Runs the daily job now (expiries + renewal reminders). Also runs automatically on a schedule."""
    result = service.run_daily()
    db.commit()
    return result


@pols.get("/{policy_id}", response_model=PolicyOut)
def get_policy(policy_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> PolicyOut:
    return policy_out(service.policy_for(p, policy_id), service)


@pols.get("/{policy_id}/history", response_model=list[HistoryOut])
def history(policy_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> list[HistoryOut]:
    return [HistoryOut.model_validate(h) for h in reversed(service.policy_for(p, policy_id).history)]


@pols.post("/{policy_id}/renew", response_model=RenewalOut, status_code=status.HTTP_201_CREATED)
def renew(policy_id: uuid.UUID, body: RenewRequest, p: CustomerPrincipal, service: Svc, db: DB) -> RenewalOut:
    r = service.start_renewal(p, policy_id, body.quote_id)
    db.commit()
    return RenewalOut.model_validate(r)


@pols.post("/{policy_id}/cancellation", response_model=PolicyOut)
def request_cancellation(policy_id: uuid.UUID, body: CancellationIn, p: CustomerPrincipal, service: Svc, db: DB) -> PolicyOut:
    pol = service.request_cancellation(p, policy_id, body.reason)
    db.commit()
    return policy_out(pol, service)


@pols.post("/{policy_id}/cancellation/decision", response_model=PolicyOut)
def decide_cancellation(policy_id: uuid.UUID, body: CancellationDecisionIn, p: Manager, service: Svc, db: DB) -> PolicyOut:
    pol = service.decide_cancellation(p, policy_id, body.approve, body.note)
    db.commit()
    return policy_out(pol, service)


# ---------------- internal
@internal.get("/payables", response_model=PayableOut)
def payable(_: ServicePrincipal, service: Svc, purpose: str, reference_id: Annotated[uuid.UUID, Query(alias="referenceId")]) -> PayableOut:
    return PayableOut.model_validate(service.payable(purpose, reference_id))


@internal.get("/policies/{policy_id}/eligibility")
def eligibility(
    policy_id: uuid.UUID,
    _: ServicePrincipal,
    service: Svc,
    member_id: Annotated[str | None, Query(alias="memberId")] = None,
    incident_date: Annotated[date | None, Query(alias="incidentDate")] = None,
) -> dict[str, Any]:
    return service.eligibility(policy_id, member_id, incident_date)


@internal.get("/policies/{policy_id}/renewal-basis")
def renewal_basis(policy_id: uuid.UUID, _: ServicePrincipal, service: Svc) -> dict[str, Any]:
    return service.renewal_basis(policy_id)


@internal.get("/policies/{policy_id}/owner")
def owner(policy_id: uuid.UUID, _: ServicePrincipal, service: Svc) -> dict[str, str]:
    pol = service.get_policy(policy_id)
    return {"customerId": str(pol.customer_id), "policyNo": pol.policy_no}


@internal.get("/applications/{app_id}/owner")
def app_owner(app_id: uuid.UUID, _: ServicePrincipal, service: Svc) -> dict[str, str]:
    a = service.get_application(app_id)
    return {"customerId": str(a.customer_id), "applicationNo": a.application_no}


@internal.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, Any]:
    return service.stats()
