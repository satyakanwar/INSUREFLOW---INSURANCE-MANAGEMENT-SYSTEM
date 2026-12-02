import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import AppError, BusinessRuleError, NotFoundError
from insureflow_common.events import EventEnvelope, EventHandlers, record_event
from insureflow_common.security import Principal

from .db import OutboxEvent
from .models import Address, Customer, FamilyMember, InsuranceHistory, Nominee

PRODUCER = "customer-service"


def is_profile_complete(c: Customer) -> bool:
    return bool(c.full_name and c.phone and c.date_of_birth and c.gender and c.addresses)


class CustomerService:
    def __init__(self, session: Session) -> None:
        self.s = session

    def _event(self, event_type: str, payload: dict[str, Any], actor: Principal | None) -> None:
        record_event(self.s, OutboxEvent, producer=PRODUCER, event_type=event_type, payload=payload, actor=actor)

    def get(self, customer_id: uuid.UUID) -> Customer:
        c = self.s.get(Customer, customer_id)
        if c is None:
            raise NotFoundError("Customer profile not found", code="CUSTOMER_NOT_FOUND")
        return c

    def get_or_create_for(self, principal: Principal) -> Customer:
        """Profiles are created from CustomerRegistered; create lazily if the event has not arrived yet."""
        c = self.s.get(Customer, principal.user_id)
        if c is None:
            c = Customer(id=principal.user_id, email=principal.email or "", full_name=principal.name or "Customer")
            self.s.add(c)
            self.s.flush()
        return c

    def update_profile(self, actor: Principal, data: dict[str, Any]) -> Customer:
        c = self.get_or_create_for(actor)
        for k, v in data.items():
            setattr(c, k, v)
        self._event("CustomerProfileUpdated", {"customer_id": c.id, "full_name": c.full_name, "phone": c.phone, "email": c.email}, actor)
        return c

    # -- addresses
    def add_address(self, actor: Principal, data: dict[str, Any]) -> Address:
        c = self.get_or_create_for(actor)
        if len(c.addresses) >= 5:
            raise BusinessRuleError("A maximum of 5 addresses is allowed", code="TOO_MANY_ADDRESSES")
        a = Address(customer_id=c.id, **data)
        if data.get("is_primary") or not c.addresses:
            for other in c.addresses:
                other.is_primary = False
            a.is_primary = True
        c.addresses.append(a)
        self.s.flush()
        return a

    def _owned(self, model: Any, customer_id: uuid.UUID, item_id: uuid.UUID) -> Any:
        item = self.s.get(model, item_id)
        if item is None or item.customer_id != customer_id:
            raise NotFoundError("Item not found")
        return item

    def update_address(self, actor: Principal, address_id: uuid.UUID, data: dict[str, Any]) -> Address:
        a: Address = self._owned(Address, actor.user_id, address_id)
        for k, v in data.items():
            setattr(a, k, v)
        if data.get("is_primary"):
            for other in self.get(actor.user_id).addresses:
                if other.id != a.id:
                    other.is_primary = False
        return a

    def delete_item(self, actor: Principal, model: Any, item_id: uuid.UUID) -> None:
        self.s.delete(self._owned(model, actor.user_id, item_id))

    # -- nominees
    def _check_shares(self, c: Customer, new_share: int, exclude: uuid.UUID | None = None) -> None:
        total = sum(n.share_percent for n in c.nominees if n.id != exclude) + new_share
        if total > 100:
            raise BusinessRuleError(f"Nominee shares would total {total}%; the maximum is 100%", code="NOMINEE_SHARE_EXCEEDED")

    def add_nominee(self, actor: Principal, data: dict[str, Any]) -> Nominee:
        c = self.get_or_create_for(actor)
        self._check_shares(c, data["share_percent"])
        n = Nominee(customer_id=c.id, **data)
        c.nominees.append(n)
        self.s.flush()
        return n

    def update_nominee(self, actor: Principal, nominee_id: uuid.UUID, data: dict[str, Any]) -> Nominee:
        n: Nominee = self._owned(Nominee, actor.user_id, nominee_id)
        self._check_shares(self.get(actor.user_id), data["share_percent"], exclude=n.id)
        for k, v in data.items():
            setattr(n, k, v)
        return n

    # -- family
    def add_family_member(self, actor: Principal, data: dict[str, Any]) -> FamilyMember:
        c = self.get_or_create_for(actor)
        if len(c.family_members) >= 8:
            raise BusinessRuleError("A maximum of 8 family members is allowed", code="TOO_MANY_FAMILY_MEMBERS")
        if data["relationship"] == "SPOUSE" and any(m.relationship == "SPOUSE" for m in c.family_members):
            raise BusinessRuleError("Only one spouse can be added", code="DUPLICATE_SPOUSE")
        m = FamilyMember(customer_id=c.id, **data)
        c.family_members.append(m)
        self.s.flush()
        return m

    def update_family_member(self, actor: Principal, member_id: uuid.UUID, data: dict[str, Any]) -> FamilyMember:
        m: FamilyMember = self._owned(FamilyMember, actor.user_id, member_id)
        for k, v in data.items():
            setattr(m, k, v)
        return m

    # -- KYC
    def submit_kyc(self, actor: Principal, id_type: str, last4: str, document_ids: list[uuid.UUID]) -> Customer:
        c = self.get_or_create_for(actor)
        if c.kyc_status == "VERIFIED":
            raise BusinessRuleError("KYC is already verified", code="KYC_ALREADY_VERIFIED")
        if not is_profile_complete(c):
            raise BusinessRuleError(
                "Complete your profile (phone, date of birth, gender, address) before submitting KYC", code="PROFILE_INCOMPLETE"
            )
        c.kyc_status = "PENDING"
        c.kyc_id_type = id_type
        c.kyc_id_last4 = last4.upper()
        c.kyc_document_ids = [str(d) for d in document_ids]
        c.kyc_submitted_at = utcnow()
        c.kyc_rejection_reason = None
        self._event("KycSubmitted", {"customer_id": c.id, "document_ids": c.kyc_document_ids, "id_type": id_type}, actor)
        return c

    def review_kyc(self, actor: Principal, customer_id: uuid.UUID, approve: bool, reason: str | None = None) -> Customer:
        c = self.get(customer_id)
        if c.kyc_status != "PENDING":
            raise AppError(f"KYC is {c.kyc_status}; only PENDING submissions can be reviewed", code="KYC_NOT_PENDING", status_code=409)
        c.kyc_status = "VERIFIED" if approve else "REJECTED"
        c.kyc_reviewed_at = utcnow()
        c.kyc_reviewed_by = actor.user_id
        c.kyc_rejection_reason = None if approve else reason
        self._event("KycVerified" if approve else "KycRejected", {"customer_id": c.id, "reason": reason}, actor)
        return c

    # -- staff queries
    def search(self, q: str | None, kyc_status: str | None, active: bool | None, page: int, size: int) -> tuple[list[Customer], int]:
        stmt = select(Customer)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(func.lower(Customer.full_name).like(like), func.lower(Customer.email).like(like), Customer.phone.like(f"%{q}%"))
            )
        if kyc_status:
            stmt = stmt.where(Customer.kyc_status == kyc_status)
        if active is not None:
            stmt = stmt.where(Customer.is_active == active)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(self.s.scalars(stmt.order_by(Customer.created_at.desc()).offset((page - 1) * size).limit(size)))
        return rows, total

    def history(self, customer_id: uuid.UUID) -> list[InsuranceHistory]:
        return list(
            self.s.scalars(
                select(InsuranceHistory).where(InsuranceHistory.customer_id == customer_id).order_by(InsuranceHistory.occurred_at.desc())
            )
        )

    def stats(self) -> dict[str, int]:
        rows = self.s.execute(select(Customer.kyc_status, func.count()).group_by(Customer.kyc_status)).all()
        by = dict(rows)  # type: ignore[arg-type]
        return {"customers": sum(by.values()), "kycPending": by.get("PENDING", 0), "kycVerified": by.get("VERIFIED", 0)}


handlers = EventHandlers()


@handlers.on("CustomerRegistered")
def on_registered(session: Session, env: EventEnvelope) -> None:
    p = env.payload
    cid = uuid.UUID(p["user_id"])
    c = session.get(Customer, cid)
    if c is None:
        session.add(Customer(id=cid, email=p["email"], full_name=p["full_name"], phone=p.get("phone")))
    else:
        c.email = p["email"]


@handlers.on("UserActivated", "UserDeactivated")
def on_status(session: Session, env: EventEnvelope) -> None:
    if env.payload.get("user_type") != "customer":
        return
    c = session.get(Customer, uuid.UUID(env.payload["user_id"]))
    if c is not None:
        c.is_active = env.event_type == "UserActivated"


@handlers.on("PolicyActivated", "PolicyRenewed", "PolicyCancelled", "PolicyExpired")
def on_policy(session: Session, env: EventEnvelope) -> None:
    p = env.payload
    session.add(
        InsuranceHistory(
            customer_id=uuid.UUID(p["customer_id"]),
            policy_id=uuid.UUID(p["policy_id"]),
            policy_no=p.get("policy_no"),
            plan_name=p.get("plan_name"),
            event=env.event_type.replace("Policy", "").upper(),
            occurred_at=env.occurred_at,
        )
    )
