import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Page
from insureflow_common.security import CustomerPrincipal, Principal, ServicePrincipal, require_permissions

from .models import Address, Customer, FamilyMember, Nominee
from .schemas import (
    AddressIn,
    AddressOut,
    ContactOut,
    CustomerOut,
    CustomerSummary,
    FamilyMemberIn,
    FamilyMemberOut,
    HistoryOut,
    KycCheckOut,
    KycCheckView,
    KycReject,
    KycSubmit,
    KycVerify,
    NomineeIn,
    NomineeOut,
    ProfileUpdate,
)
from .service import CustomerService, is_profile_complete

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
internal = APIRouter(prefix="/internal", tags=["internal"])
StaffRead = Annotated[Principal, Depends(require_permissions("customers:read"))]
KycReviewer = Annotated[Principal, Depends(require_permissions("kyc:verify"))]


def ai(request: Request) -> bool:
    return bool(request.app.state.settings.kyc_ai_enabled)


def out(c: Customer) -> CustomerOut:
    return CustomerOut.model_validate(
        {**{k: getattr(c, k) for k in CustomerOut.model_fields if hasattr(c, k)}, "profile_complete": is_profile_complete(c)}
    )


@router.get("/me", response_model=CustomerOut)
def me(p: CustomerPrincipal, db: DB) -> CustomerOut:
    c = CustomerService(db).get_or_create_for(p)
    db.commit()
    return out(c)


@router.put("/me", response_model=CustomerOut)
def update_me(body: ProfileUpdate, p: CustomerPrincipal, db: DB) -> CustomerOut:
    c = CustomerService(db).update_profile(p, body.model_dump())
    db.commit()
    return out(c)


@router.post("/me/addresses", response_model=AddressOut, status_code=status.HTTP_201_CREATED)
def add_address(body: AddressIn, p: CustomerPrincipal, db: DB) -> Address:
    a = CustomerService(db).add_address(p, body.model_dump())
    db.commit()
    return a


@router.put("/me/addresses/{address_id}", response_model=AddressOut)
def update_address(address_id: uuid.UUID, body: AddressIn, p: CustomerPrincipal, db: DB) -> Address:
    a = CustomerService(db).update_address(p, address_id, body.model_dump())
    db.commit()
    return a


@router.delete("/me/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_address(address_id: uuid.UUID, p: CustomerPrincipal, db: DB) -> None:
    CustomerService(db).delete_item(p, Address, address_id)
    db.commit()


@router.post("/me/nominees", response_model=NomineeOut, status_code=status.HTTP_201_CREATED)
def add_nominee(body: NomineeIn, p: CustomerPrincipal, db: DB) -> Nominee:
    n = CustomerService(db).add_nominee(p, body.model_dump())
    db.commit()
    return n


@router.put("/me/nominees/{nominee_id}", response_model=NomineeOut)
def update_nominee(nominee_id: uuid.UUID, body: NomineeIn, p: CustomerPrincipal, db: DB) -> Nominee:
    n = CustomerService(db).update_nominee(p, nominee_id, body.model_dump())
    db.commit()
    return n


@router.delete("/me/nominees/{nominee_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_nominee(nominee_id: uuid.UUID, p: CustomerPrincipal, db: DB) -> None:
    CustomerService(db).delete_item(p, Nominee, nominee_id)
    db.commit()


@router.post("/me/family-members", response_model=FamilyMemberOut, status_code=status.HTTP_201_CREATED)
def add_family(body: FamilyMemberIn, p: CustomerPrincipal, db: DB) -> FamilyMember:
    m = CustomerService(db).add_family_member(p, body.model_dump())
    db.commit()
    return m


@router.put("/me/family-members/{member_id}", response_model=FamilyMemberOut)
def update_family(member_id: uuid.UUID, body: FamilyMemberIn, p: CustomerPrincipal, db: DB) -> FamilyMember:
    m = CustomerService(db).update_family_member(p, member_id, body.model_dump())
    db.commit()
    return m


@router.delete("/me/family-members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_family(member_id: uuid.UUID, p: CustomerPrincipal, db: DB) -> None:
    CustomerService(db).delete_item(p, FamilyMember, member_id)
    db.commit()


@router.post("/me/kyc", response_model=CustomerOut)
def submit_kyc(body: KycSubmit, p: CustomerPrincipal, db: DB, request: Request) -> CustomerOut:
    c = CustomerService(db, ai(request)).submit_kyc(p, body.id_type, body.id_number_last4, body.document_ids)
    db.commit()
    return out(c)


@router.get("/me/history", response_model=list[HistoryOut])
def my_history(p: CustomerPrincipal, db: DB) -> list[HistoryOut]:
    return [HistoryOut.model_validate(h) for h in CustomerService(db).history(p.user_id)]


@router.get("", response_model=Page[CustomerSummary])
def search(
    _: StaffRead,
    db: DB,
    q: str | None = None,
    kyc_status: Annotated[
        str | None, Query(alias="kycStatus", pattern="^(NOT_SUBMITTED|PENDING|VERIFIED|REJECTED|RESUBMISSION_REQUIRED)$")
    ] = None,
    active: bool | None = None,
    fast_track: Annotated[bool | None, Query(alias="fastTrack")] = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[CustomerSummary]:
    rows, total = CustomerService(db).search(q, kyc_status, active, page, page_size, fast_track)
    return Page[CustomerSummary](items=[CustomerSummary.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/{customer_id}", response_model=CustomerOut)
def get_customer(customer_id: uuid.UUID, _: StaffRead, db: DB) -> CustomerOut:
    return out(CustomerService(db).get(customer_id))


@router.get("/{customer_id}/history", response_model=list[HistoryOut])
def customer_history(customer_id: uuid.UUID, _: StaffRead, db: DB) -> list[HistoryOut]:
    return [HistoryOut.model_validate(h) for h in CustomerService(db).history(customer_id)]


@router.get("/{customer_id}/kyc/check", response_model=KycCheckView)
def kyc_check(customer_id: uuid.UUID, _: KycReviewer, db: DB, request: Request) -> KycCheckView:
    """The automatic KYC check for the underwriter (ADR-020). Advisory only: the underwriter decides."""
    c, last, done = CustomerService(db).kyc_check(customer_id)
    checker = request.app.state.kyc_checker
    return KycCheckView(
        customer_id=c.id,
        kyc_status=c.kyc_status,
        ai_enabled=ai(request),
        model_configured=checker is not None and checker.model is not None,
        ocr_enabled=checker is not None and checker.ocr is not None,
        latest=KycCheckOut.model_validate(last) if last else None,
        latest_completed=KycCheckOut.model_validate(done) if done else None,
        ai_outcome=c.kyc_ai_outcome,
    )


@router.post("/{customer_id}/kyc/check/rerun", response_model=KycCheckOut, status_code=status.HTTP_202_ACCEPTED)
def rerun_kyc_check(customer_id: uuid.UUID, _: KycReviewer, db: DB, request: Request) -> Any:
    k = CustomerService(db, ai(request)).rerun_kyc_check(customer_id)
    db.commit()
    db.refresh(k)
    return k


@router.post("/{customer_id}/kyc/verify", response_model=CustomerOut)
def verify_kyc(customer_id: uuid.UUID, actor: KycReviewer, db: DB, body: KycVerify | None = None) -> CustomerOut:
    c = CustomerService(db).review_kyc(actor, customer_id, True, body.reason if body else None)
    db.commit()
    return out(c)


@router.post("/{customer_id}/kyc/reject", response_model=CustomerOut)
def reject_kyc(customer_id: uuid.UUID, body: KycReject, actor: KycReviewer, db: DB) -> CustomerOut:
    c = CustomerService(db).review_kyc(actor, customer_id, False, body.reason)
    db.commit()
    return out(c)


@internal.get("/customers/{customer_id}", response_model=ContactOut)
def internal_customer(customer_id: uuid.UUID, _: ServicePrincipal, db: DB) -> Customer:
    return CustomerService(db).get(customer_id)


@internal.get("/stats")
def stats(_: ServicePrincipal, db: DB) -> dict[str, int]:
    return CustomerService(db).stats()
