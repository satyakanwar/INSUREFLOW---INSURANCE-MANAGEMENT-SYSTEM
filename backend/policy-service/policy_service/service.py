import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import next_number, utcnow
from insureflow_common.errors import AppError, BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from insureflow_common.events import EventEnvelope, record_event
from insureflow_common.http import ServiceClient
from insureflow_common.security import ADMIN, SUPER_ADMIN, Principal, ensure_owner_or_perm

from .config import Settings
from .db import NumberSequence, OutboxEvent
from .domain import age_on, cancellation_refund, renewal_open, term_end
from .models import (
    Application,
    ApplicationEvent,
    CancellationRequest,
    InfoRequest,
    KycProjection,
    Policy,
    PolicyHistory,
    PolicyTerm,
    Renewal,
    RenewalReminder,
)
from .schemas import MemberDetail, NomineeIn

PRODUCER = "policy-service"
EDITABLE = {"DRAFT"}
WITHDRAWABLE = {"DRAFT", "SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED"}


def _aware(dt: Any) -> Any:
    return dt.replace(tzinfo=utcnow().tzinfo) if dt is not None and dt.tzinfo is None else dt


class PolicyService:
    def __init__(
        self, session: Session, settings: Settings, quotation: ServiceClient | None = None, customer: ServiceClient | None = None
    ) -> None:
        self.s, self.settings, self.quotation, self.customer = session, settings, quotation, customer

    # ------------------------------------------------------------------ helpers
    def _event(self, et: str, payload: dict[str, Any], actor: Principal | None = None, causation: EventEnvelope | None = None) -> None:
        record_event(self.s, OutboxEvent, producer=PRODUCER, event_type=et, payload=payload, actor=actor, causation=causation)

    def _app_log(self, app: Application, action: str, before: str | None, actor: Principal | None, note: str | None = None) -> None:
        app.timeline.append(
            ApplicationEvent(
                action=action,
                from_status=before,
                to_status=app.status,
                note=note,
                actor_id=str(actor.sub) if actor else "system",
                actor_role=actor.primary_role if actor else "SYSTEM",
            )
        )

    def _pol_log(self, pol: Policy, action: str, details: dict[str, Any], actor: Principal | None = None) -> None:
        pol.history.append(
            PolicyHistory(
                action=action,
                details=details,
                actor_id=str(actor.sub) if actor else "system",
                actor_role=actor.primary_role if actor else "SYSTEM",
            )
        )

    def get_application(self, app_id: uuid.UUID, lock: bool = False) -> Application:
        stmt = select(Application).where(Application.id == app_id)
        app = self.s.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
        if app is None:
            raise NotFoundError("Application not found", code="APPLICATION_NOT_FOUND")
        return app

    def application_for(self, p: Principal, app_id: uuid.UUID) -> Application:
        app = self.get_application(app_id)
        ensure_owner_or_perm(p, app.customer_id, "applications:read")
        return app

    def get_policy(self, policy_id: uuid.UUID, lock: bool = False) -> Policy:
        stmt = select(Policy).where(Policy.id == policy_id)
        pol = self.s.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
        if pol is None:
            raise NotFoundError("Policy not found", code="POLICY_NOT_FOUND")
        return pol

    def policy_for(self, p: Principal, policy_id: uuid.UUID) -> Policy:
        pol = self.get_policy(policy_id)
        ensure_owner_or_perm(p, pol.customer_id, "policies:read")
        return pol

    @staticmethod
    def _require_state(current: str, allowed: set[str], what: str) -> None:
        if current not in allowed:
            raise AppError(f"Cannot {what} while status is {current}", code="INVALID_STATE", status_code=409)

    # ------------------------------------------------------------------ applications
    def _validate_members(self, quote: dict[str, Any], members: list[MemberDetail]) -> None:
        quoted = quote["members"]
        if len(quoted) != len(members):
            raise BusinessRuleError(f"The quote covers {len(quoted)} member(s); {len(members)} provided", code="QUOTE_MEMBER_MISMATCH")
        quote_day = date.fromisoformat(str(quote["createdAt"])[:10])
        remaining = list(quoted)
        for m in members:
            age = age_on(m.date_of_birth, quote_day)
            match = next((q for q in remaining if q["relationship"] == m.relationship and q["age"] == age), None)
            if match is None:
                raise BusinessRuleError(
                    f"{m.full_name} ({m.relationship.title()}, age {age}) does not match the quote. Re-quote with correct details.",
                    code="QUOTE_MEMBER_MISMATCH",
                )
            if bool(match.get("smoker")) != m.smoker or bool(match.get("preExisting")) != m.pre_existing:
                raise BusinessRuleError(
                    f"Smoker/pre-existing declarations for {m.full_name} differ from the quote. Re-quote with correct details.",
                    code="QUOTE_DECLARATION_MISMATCH",
                )
            remaining.remove(match)

    @staticmethod
    def _members_json(members: list[MemberDetail]) -> list[dict[str, Any]]:
        return [{"memberId": str(uuid.uuid4()), **m.model_dump(mode="json", by_alias=True)} for m in members]

    def create_application(
        self, actor: Principal, quote_id: uuid.UUID, members: list[MemberDetail], nominee: NomineeIn | None, document_ids: list[uuid.UUID]
    ) -> Application:
        assert self.quotation is not None
        assert self.customer is not None
        if self.s.scalar(select(Application).where(Application.quote_id == quote_id)):
            raise ConflictError("An application already exists for this quote", code="QUOTE_ALREADY_USED")
        quote = self.quotation.get(f"/internal/quotes/{quote_id}")
        if uuid.UUID(quote["customerId"]) != actor.user_id:
            raise NotFoundError("Quote not found", code="QUOTE_NOT_FOUND")
        if quote["purpose"] != "NEW" or quote["status"] != "ACTIVE":
            raise BusinessRuleError(f"Quote is {quote['status']}; generate a new quote", code="QUOTE_NOT_USABLE")
        self._validate_members(quote, members)
        contact = self.customer.get(f"/internal/customers/{actor.user_id}")
        app = Application(
            application_no=next_number(self.s, NumberSequence, "APP"),
            customer_id=actor.user_id,
            quote_id=quote_id,
            plan_id=uuid.UUID(quote["planId"]),
            plan_code=quote["planCode"],
            plan_name=quote["planName"],
            plan_type=quote["planType"],
            line=quote["line"],
            sum_insured=int(quote["sumInsured"]),
            premium_total=Decimal(str(quote["totalPremium"])),
            quote_snapshot={
                k: quote[k]
                for k in (
                    "quoteNo",
                    "ratingVersion",
                    "breakdown",
                    "netPremium",
                    "taxCode",
                    "taxRate",
                    "taxAmount",
                    "totalPremium",
                    "validUntil",
                    "members",
                )
            },
            proposer={
                "fullName": contact["fullName"],
                "email": contact["email"],
                "phone": contact.get("phone"),
                "dateOfBirth": contact.get("dateOfBirth"),
            },
            members=self._members_json(members),
            nominee=nominee.model_dump(by_alias=True) if nominee else None,
            document_ids=[str(d) for d in document_ids],
            status="DRAFT",
        )
        self.s.add(app)
        self.s.flush()
        self._app_log(app, "CREATED", None, actor)
        return app

    def update_application(
        self, actor: Principal, app_id: uuid.UUID, members: list[MemberDetail], nominee: NomineeIn | None, document_ids: list[uuid.UUID]
    ) -> Application:
        assert self.quotation is not None
        app = self.application_for(actor, app_id)
        self._require_state(app.status, EDITABLE, "edit the application")
        quote = self.quotation.get(f"/internal/quotes/{app.quote_id}")
        self._validate_members(quote, members)
        app.members = self._members_json(members)
        app.nominee = nominee.model_dump(by_alias=True) if nominee else None
        app.document_ids = [str(d) for d in document_ids]
        return app

    def submit(self, actor: Principal, app_id: uuid.UUID, declarations_accepted: bool) -> Application:
        assert self.quotation is not None
        app = self.application_for(actor, app_id)
        self._require_state(app.status, {"DRAFT"}, "submit")
        if not declarations_accepted:
            raise BusinessRuleError("You must accept the declarations to submit", code="DECLARATIONS_REQUIRED")
        self.quotation.post(f"/internal/quotes/{app.quote_id}/use", json={"referenceId": str(app.id)})
        before = app.status
        app.status, app.declarations_accepted, app.submitted_at = "SUBMITTED", True, utcnow()
        self._app_log(app, "SUBMITTED", before, actor)
        self._event(
            "ApplicationSubmitted",
            {
                "application_id": app.id,
                "application_no": app.application_no,
                "customer_id": app.customer_id,
                "plan_name": app.plan_name,
                "premium_total": app.premium_total,
            },
            actor,
        )
        return app

    def withdraw(self, actor: Principal, app_id: uuid.UUID) -> Application:
        app = self.application_for(actor, app_id)
        self._require_state(app.status, WITHDRAWABLE, "withdraw")
        before, app.status = app.status, "WITHDRAWN"
        self._app_log(app, "WITHDRAWN", before, actor)
        self._event("ApplicationWithdrawn", {"application_id": app.id, "customer_id": app.customer_id}, actor)
        return app

    def assign(self, actor: Principal, app_id: uuid.UUID, underwriter_id: uuid.UUID | None) -> Application:
        app = self.get_application(app_id, lock=True)
        target = underwriter_id or actor.user_id
        if target != actor.user_id and not actor.has("applications:assign"):
            raise ForbiddenError("Only admins can assign applications to other underwriters")
        if not actor.has("applications:decide"):
            raise ForbiddenError("You do not have permission for this action")
        self._require_state(app.status, {"SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED"}, "assign")
        before = app.status
        app.assigned_underwriter_id = target
        if app.status == "SUBMITTED":
            app.status = "UNDER_REVIEW"
        self._app_log(app, "ASSIGNED", before, actor, f"Assigned to {target}")
        self._event("ApplicationAssigned", {"application_id": app.id, "customer_id": app.customer_id, "underwriter_id": target}, actor)
        return app

    def _ensure_decider(self, actor: Principal, app: Application) -> None:
        if not actor.has("applications:decide"):
            raise ForbiddenError("You do not have permission for this action")
        if app.assigned_underwriter_id != actor.user_id and not (actor.roles & {ADMIN, SUPER_ADMIN}):
            raise ForbiddenError("Only the assigned underwriter or an admin can act on this application", code="NOT_ASSIGNED")

    def request_info(self, actor: Principal, app_id: uuid.UUID, message: str) -> Application:
        app = self.get_application(app_id, lock=True)
        self._ensure_decider(actor, app)
        self._require_state(app.status, {"UNDER_REVIEW"}, "request information")
        before, app.status = app.status, "INFO_REQUESTED"
        app.info_requests.append(InfoRequest(message=message, requested_by=actor.user_id))
        self._app_log(app, "INFO_REQUESTED", before, actor, message)
        self._event(
            "AdditionalInformationRequested",
            {"application_id": app.id, "application_no": app.application_no, "customer_id": app.customer_id, "message": message},
            actor,
        )
        return app

    def respond(self, actor: Principal, app_id: uuid.UUID, response: str, document_ids: list[uuid.UUID]) -> Application:
        app = self.application_for(actor, app_id)
        if not actor.is_customer:
            raise ForbiddenError("Only the applicant can respond")
        self._require_state(app.status, {"INFO_REQUESTED"}, "respond")
        req = next((r for r in reversed(app.info_requests) if r.status == "OPEN"), None)
        if req is None:
            raise AppError("There is no open information request", code="NO_OPEN_REQUEST", status_code=409)
        req.response, req.status, req.answered_at = response, "ANSWERED", utcnow()
        req.document_ids = [str(d) for d in document_ids]
        app.document_ids = sorted(set(app.document_ids) | set(req.document_ids))
        before, app.status = app.status, "UNDER_REVIEW"
        self._app_log(app, "INFO_PROVIDED", before, actor)
        self._event(
            "ApplicationInfoProvided",
            {"application_id": app.id, "customer_id": app.customer_id, "underwriter_id": app.assigned_underwriter_id},
            actor,
        )
        return app

    def decide(self, actor: Principal, app_id: uuid.UUID, decision: str, reason: str | None) -> Application:
        app = self.get_application(app_id, lock=True)
        self._ensure_decider(actor, app)
        self._require_state(app.status, {"UNDER_REVIEW"}, "decide")
        if decision == "REJECT" and not (reason and len(reason.strip()) >= 5):
            raise BusinessRuleError("A reason (at least 5 characters) is required to reject", code="REASON_REQUIRED")
        before = app.status
        app.decided_by, app.decided_at, app.decision_reason = actor.user_id, utcnow(), reason
        if decision == "APPROVE":
            app.status = "APPROVED"
            app.approval_expires_at = utcnow() + timedelta(days=self.settings.approval_validity_days)
            self._event(
                "ApplicationApproved",
                {
                    "application_id": app.id,
                    "application_no": app.application_no,
                    "customer_id": app.customer_id,
                    "premium_total": app.premium_total,
                    "approval_expires_at": app.approval_expires_at,
                },
                actor,
            )
        else:
            app.status = "REJECTED"
            self._event(
                "ApplicationRejected",
                {"application_id": app.id, "application_no": app.application_no, "customer_id": app.customer_id, "reason": reason},
                actor,
            )
        self._app_log(app, decision + "D", before, actor, reason)
        return app

    def list_applications(
        self,
        p: Principal,
        status: str | None,
        assigned_to: uuid.UUID | None,
        customer_id: uuid.UUID | None,
        q: str | None,
        page: int,
        size: int,
    ) -> tuple[list[Application], int]:
        stmt = select(Application)
        if p.is_customer:
            stmt = stmt.where(Application.customer_id == p.user_id)
        else:
            if not p.has("applications:read"):
                raise ForbiddenError("You do not have permission for this action")
            stmt = stmt.where(Application.status != "DRAFT")
            if customer_id:
                stmt = stmt.where(Application.customer_id == customer_id)
            if assigned_to:
                stmt = stmt.where(Application.assigned_underwriter_id == assigned_to)
        if status:
            stmt = stmt.where(Application.status.in_(status.split(",")))
        if q:
            stmt = stmt.where(or_(Application.application_no.ilike(f"%{q}%"), Application.plan_name.ilike(f"%{q}%")))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(self.s.scalars(stmt.order_by(Application.created_at.desc()).offset((page - 1) * size).limit(size)))
        return rows, total

    # ------------------------------------------------------------------ payments → policies
    def payable(self, purpose: str, reference_id: uuid.UUID) -> dict[str, Any]:
        if purpose == "NEW_POLICY":
            app = self.get_application(reference_id)
            if app.status == "APPROVED" and _aware(app.approval_expires_at) < utcnow():
                app.status = "EXPIRED"
                self._app_log(app, "APPROVAL_EXPIRED", "APPROVED", None)
                self.s.commit()
            if app.status != "APPROVED":
                raise BusinessRuleError(f"Application is {app.status}; only approved applications can be paid", code="NOT_PAYABLE")
            return {
                "amount": app.premium_total,
                "customer_id": app.customer_id,
                "description": f"First premium for {app.plan_name} ({app.application_no})",
            }
        if purpose == "RENEWAL":
            ren = self.s.get(Renewal, reference_id)
            if ren is None:
                raise NotFoundError("Renewal not found")
            if ren.status != "AWAITING_PAYMENT" or _aware(ren.expires_at) < utcnow():
                raise BusinessRuleError("This renewal is no longer payable; start the renewal again", code="NOT_PAYABLE")
            pol = self.get_policy(ren.policy_id)
            return {"amount": ren.premium_total, "customer_id": ren.customer_id, "description": f"Renewal premium for {pol.policy_no}"}
        raise AppError("Unknown payment purpose", code="INVALID_PURPOSE", status_code=422)

    def _kyc_verified(self, customer_id: uuid.UUID) -> bool:
        proj = self.s.get(KycProjection, customer_id)
        if proj is not None:
            return proj.status == "VERIFIED"
        if self.customer is not None:
            try:
                return bool(self.customer.get(f"/internal/customers/{customer_id}")["kycStatus"] == "VERIFIED")
            except Exception:  # noqa: BLE001 - fall back to "not verified"; KycVerified event will activate later
                return False
        return False

    def _policy_payload(self, pol: Policy) -> dict[str, Any]:
        term = pol.current_term
        return {
            "policy_id": pol.id,
            "policy_no": pol.policy_no,
            "customer_id": pol.customer_id,
            "plan_name": pol.plan_name,
            "plan_type": pol.plan_type,
            "sum_insured": pol.sum_insured,
            "start_date": pol.start_date,
            "end_date": pol.end_date,
            "term_no": pol.current_term_no,
            "premium_total": term.premium_total,
            "payment_id": term.payment_id,
            "proposer_name": pol.proposer.get("fullName"),
            "members": [
                {"fullName": m["fullName"], "relationship": m["relationship"], "dateOfBirth": m["dateOfBirth"]} for m in pol.members
            ],
            "nominee_name": (pol.nominee or {}).get("fullName"),
        }

    def _activate(self, pol: Policy, causation: EventEnvelope | None) -> None:
        today = date.today()
        pol.status, pol.activated_at, pol.start_date, pol.end_date = "ACTIVE", utcnow(), today, term_end(today)
        term = pol.current_term
        term.start_date, term.end_date = pol.start_date, pol.end_date
        self._pol_log(pol, "ACTIVATED", {"startDate": str(pol.start_date), "endDate": str(pol.end_date)})
        self._event("PolicyActivated", self._policy_payload(pol), causation=causation)

    def on_payment_succeeded(self, env: EventEnvelope) -> None:
        p = env.payload
        payment_id, amount = uuid.UUID(p["payment_id"]), Decimal(str(p["amount"]))
        if p["purpose"] == "RENEWAL":
            self._complete_renewal(uuid.UUID(p["reference_id"]), payment_id, amount, env)
            return
        app = self.get_application(uuid.UUID(p["reference_id"]), lock=True)
        if app.status == "CONVERTED" and app.policy_id and self.s.scalar(select(PolicyTerm).where(PolicyTerm.payment_id == payment_id)):
            return  # already processed this payment
        problem = None
        if app.status not in {"APPROVED", "EXPIRED"} or app.decided_at is None:
            problem = f"application is {app.status}"
        elif amount != app.premium_total:
            problem = f"amount {amount} does not match premium {app.premium_total}"
        if problem:
            self._event(
                "PolicyCreationFailed",
                {"application_id": app.id, "customer_id": app.customer_id, "payment_id": payment_id, "amount": amount, "reason": problem},
                causation=env,
            )
            return
        before = app.status
        app.status = "PAID"
        self._app_log(app, "PAID", before, None, f"Payment {payment_id}")
        pol = Policy(
            policy_no=next_number(self.s, NumberSequence, f"POL-{app.line[:3]}"),
            application_id=app.id,
            customer_id=app.customer_id,
            plan_id=app.plan_id,
            plan_code=app.plan_code,
            plan_name=app.plan_name,
            plan_type=app.plan_type,
            line=app.line,
            sum_insured=app.sum_insured,
            proposer=app.proposer,
            members=[{k: v for k, v in m.items() if k not in {"medicalHistory", "heightCm", "weightKg"}} for m in app.members],
            nominee=app.nominee,
            status="PENDING_ACTIVATION",
            current_term_no=1,
        )
        pol.terms.append(PolicyTerm(term_no=1, premium_total=amount, payment_id=payment_id, quote_id=app.quote_id))
        self.s.add(pol)
        self.s.flush()
        app.status, app.policy_id = "CONVERTED", pol.id
        self._app_log(app, "CONVERTED", "PAID", None, pol.policy_no)
        self._pol_log(pol, "CREATED", {"paymentId": str(payment_id), "premium": str(amount)})
        self._event("PolicyCreated", {**self._policy_payload(pol), "application_id": app.id}, causation=env)
        if self._kyc_verified(pol.customer_id):
            self._activate(pol, env)
        else:
            self._pol_log(pol, "ACTIVATION_BLOCKED", {"reason": "KYC not verified"})
            self._event(
                "PolicyActivationBlocked",
                {"policy_id": pol.id, "policy_no": pol.policy_no, "customer_id": pol.customer_id, "reason": "KYC_NOT_VERIFIED"},
                causation=env,
            )

    def on_kyc_changed(self, env: EventEnvelope) -> None:
        cid = uuid.UUID(env.payload["customer_id"])
        status = {"KycVerified": "VERIFIED", "KycRejected": "REJECTED", "KycSubmitted": "PENDING"}[env.event_type]
        proj = self.s.get(KycProjection, cid)
        if proj is None:
            self.s.add(KycProjection(customer_id=cid, status=status))
        else:
            proj.status, proj.updated_at = status, utcnow()
        if status == "VERIFIED":
            for pol in self.s.scalars(select(Policy).where(Policy.customer_id == cid, Policy.status == "PENDING_ACTIVATION")):
                self._activate(pol, env)

    def on_claim_approved(self, env: EventEnvelope) -> None:
        pol = self.get_policy(uuid.UUID(env.payload["policy_id"]), lock=True)
        pol.claims_approved_total = Decimal(pol.claims_approved_total) + Decimal(str(env.payload["approved_amount"]))
        self._pol_log(pol, "CLAIM_APPROVED", {"claimId": env.payload["claim_id"], "amount": str(env.payload["approved_amount"])})

    # ------------------------------------------------------------------ renewal
    def start_renewal(self, actor: Principal, policy_id: uuid.UUID, quote_id: uuid.UUID) -> Renewal:
        assert self.quotation is not None
        pol = self.policy_for(actor, policy_id)
        if not renewal_open(pol.status, pol.end_date, date.today(), self.settings.renewal_window_days):
            raise BusinessRuleError(f"Renewal opens {self.settings.renewal_window_days} days before expiry", code="RENEWAL_NOT_OPEN")
        existing = self.s.scalar(select(Renewal).where(Renewal.policy_id == pol.id, Renewal.status == "AWAITING_PAYMENT"))
        if existing is not None:
            existing.status = "CANCELLED"
        quote = self.quotation.get(f"/internal/quotes/{quote_id}")
        if quote["purpose"] != "RENEWAL" or quote.get("policyId") != str(pol.id) or uuid.UUID(quote["customerId"]) != actor.user_id:
            raise BusinessRuleError("Use a renewal quote for this policy", code="QUOTE_NOT_USABLE")
        ren = Renewal(
            policy_id=pol.id,
            customer_id=pol.customer_id,
            quote_id=quote_id,
            premium_total=Decimal(str(quote["totalPremium"])),
            expires_at=utcnow() + timedelta(days=7),
        )
        self.s.add(ren)
        self.s.flush()
        self.quotation.post(f"/internal/quotes/{quote_id}/use", json={"referenceId": str(ren.id)})
        self._pol_log(pol, "RENEWAL_STARTED", {"renewalId": str(ren.id), "premium": str(ren.premium_total)}, actor)
        return ren

    def _complete_renewal(self, renewal_id: uuid.UUID, payment_id: uuid.UUID, amount: Decimal, env: EventEnvelope) -> None:
        ren = self.s.execute(select(Renewal).where(Renewal.id == renewal_id).with_for_update()).scalar_one()
        if ren.status == "COMPLETED":
            return
        pol = self.get_policy(ren.policy_id, lock=True)
        if amount != ren.premium_total or pol.status not in {"ACTIVE", "EXPIRED"}:
            self._event(
                "PolicyCreationFailed",
                {
                    "application_id": pol.application_id,
                    "customer_id": pol.customer_id,
                    "payment_id": payment_id,
                    "amount": amount,
                    "reason": "renewal could not be applied",
                },
                causation=env,
            )
            return
        assert pol.end_date is not None
        start = pol.end_date + timedelta(days=1)
        if start < date.today():  # renewed during grace after expiry: new term starts today
            start = date.today()
        pol.current_term_no += 1
        pol.terms.append(
            PolicyTerm(
                term_no=pol.current_term_no,
                start_date=start,
                end_date=term_end(start),
                premium_total=amount,
                payment_id=payment_id,
                quote_id=ren.quote_id,
            )
        )
        pol.end_date, pol.status, pol.claims_approved_total = term_end(start), "ACTIVE", Decimal(0)
        ren.status, ren.payment_id = "COMPLETED", payment_id
        self._pol_log(pol, "RENEWED", {"termNo": pol.current_term_no, "startDate": str(start), "endDate": str(pol.end_date)})
        self._event("PolicyRenewed", {**self._policy_payload(pol), "term_start": start}, causation=env)

    # ------------------------------------------------------------------ cancellation
    def request_cancellation(self, actor: Principal, policy_id: uuid.UUID, reason: str) -> Policy:
        pol = self.policy_for(actor, policy_id)
        if not actor.is_customer:
            raise ForbiddenError("Only the policyholder can request cancellation")
        self._require_state(pol.status, {"ACTIVE", "PENDING_ACTIVATION"}, "request cancellation")
        self.s.add(CancellationRequest(policy_id=pol.id, reason=reason))
        before = pol.status
        pol.status = "CANCELLATION_REQUESTED"
        self._pol_log(pol, "CANCELLATION_REQUESTED", {"reason": reason, "previousStatus": before}, actor)
        self._event("PolicyCancellationRequested", {"policy_id": pol.id, "policy_no": pol.policy_no, "customer_id": pol.customer_id}, actor)
        return pol

    def open_cancellation(self, policy_id: uuid.UUID) -> CancellationRequest | None:
        return self.s.scalar(
            select(CancellationRequest)
            .where(CancellationRequest.policy_id == policy_id)
            .order_by(CancellationRequest.requested_at.desc())
            .limit(1)
        )

    def decide_cancellation(self, actor: Principal, policy_id: uuid.UUID, approve: bool, note: str | None) -> Policy:
        pol = self.get_policy(policy_id, lock=True)
        self._require_state(pol.status, {"CANCELLATION_REQUESTED"}, "decide cancellation")
        req = self.open_cancellation(pol.id)
        assert req is not None
        req.decided_by, req.decided_at, req.decision_note = actor.user_id, utcnow(), note
        requested = (h.details.get("previousStatus") for h in reversed(pol.history) if h.action == "CANCELLATION_REQUESTED")
        prev = str(next(requested, None) or "ACTIVE")
        if not approve:
            req.status, pol.status = "REJECTED", prev
            self._pol_log(pol, "CANCELLATION_REJECTED", {"note": note}, actor)
            self._event(
                "PolicyCancellationRejected",
                {"policy_id": pol.id, "policy_no": pol.policy_no, "customer_id": pol.customer_id, "note": note},
                actor,
            )
            return pol
        term = pol.current_term
        refund, basis = cancellation_refund(
            Decimal(term.premium_total),
            pol.start_date,
            pol.end_date,
            date.today(),
            Decimal(pol.claims_approved_total),
            self.settings.free_look_days,
            Decimal(str(self.settings.cancellation_charge)),
        )
        req.status, req.refund_amount = "APPROVED", refund
        pol.status, pol.cancelled_at = "CANCELLED", utcnow()
        self._pol_log(pol, "CANCELLED", {"refund": str(refund), "basis": basis}, actor)
        self._event(
            "PolicyCancelled",
            {
                "policy_id": pol.id,
                "policy_no": pol.policy_no,
                "customer_id": pol.customer_id,
                "plan_name": pol.plan_name,
                "refund_amount": refund,
                "refund_basis": basis,
                "payment_id": term.payment_id,
                "reason": req.reason,
            },
            actor,
        )
        return pol

    # ------------------------------------------------------------------ queries for other services
    def eligibility(self, policy_id: uuid.UUID, member_id: str | None, incident: date | None) -> dict[str, Any]:
        pol = self.get_policy(policy_id)
        reasons = []
        if pol.status != "ACTIVE":
            reasons.append(f"Policy is {pol.status}")
        if incident is not None:
            if incident > date.today():
                reasons.append("Incident date cannot be in the future")
            if pol.start_date and pol.end_date and not pol.start_date <= incident <= pol.end_date:
                reasons.append("Incident date is outside the policy period")
        member = next((m for m in pol.members if m["memberId"] == member_id), None) if member_id else None
        if member_id and member is None:
            reasons.append("Member is not covered by this policy")
        remaining = Decimal(pol.sum_insured) - Decimal(pol.claims_approved_total)
        if remaining <= 0:
            reasons.append("Sum insured exhausted for this policy year")
        return {
            "eligible": not reasons,
            "reasons": reasons,
            "policyId": str(pol.id),
            "policyNo": pol.policy_no,
            "customerId": str(pol.customer_id),
            "planName": pol.plan_name,
            "planType": pol.plan_type,
            "status": pol.status,
            "sumInsured": pol.sum_insured,
            "remainingSumInsured": str(remaining),
            "startDate": str(pol.start_date) if pol.start_date else None,
            "endDate": str(pol.end_date) if pol.end_date else None,
            "member": member,
            # Used by the AI claim assessment (ADR-019) for plan terms and waiting periods; continuity runs from the first term.
            "planId": str(pol.plan_id),
            "planCode": pol.plan_code,
            "firstStartDate": str(pol.terms[0].start_date)
            if pol.terms and pol.terms[0].start_date
            else (str(pol.start_date) if pol.start_date else None),
        }

    def renewal_basis(self, policy_id: uuid.UUID) -> dict[str, Any]:
        pol = self.get_policy(policy_id)
        if pol.end_date is None:
            raise BusinessRuleError("Policy has not started", code="RENEWAL_NOT_OPEN")
        nxt = max(pol.end_date + timedelta(days=1), date.today())
        return {
            "customerId": str(pol.customer_id),
            "planId": str(pol.plan_id),
            "sumInsured": pol.sum_insured,
            "nextTermStart": str(nxt),
            "members": [
                {
                    "relationship": m["relationship"],
                    "dateOfBirth": m["dateOfBirth"],
                    "smoker": m.get("smoker", False),
                    "preExisting": m.get("preExisting", False),
                }
                for m in pol.members
            ],
        }

    def list_policies(
        self, p: Principal, status: str | None, customer_id: uuid.UUID | None, q: str | None, page: int, size: int
    ) -> tuple[list[Policy], int]:
        stmt = select(Policy)
        if p.is_customer:
            stmt = stmt.where(Policy.customer_id == p.user_id)
        elif not p.has("policies:read"):
            raise ForbiddenError("You do not have permission for this action")
        elif customer_id:
            stmt = stmt.where(Policy.customer_id == customer_id)
        if status:
            stmt = stmt.where(Policy.status.in_(status.split(",")))
        if q:
            stmt = stmt.where(or_(Policy.policy_no.ilike(f"%{q}%"), Policy.plan_name.ilike(f"%{q}%")))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Policy.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def pending_renewal(self, policy_id: uuid.UUID) -> Renewal | None:
        return self.s.scalar(select(Renewal).where(Renewal.policy_id == policy_id, Renewal.status == "AWAITING_PAYMENT"))

    def stats(self) -> dict[str, Any]:
        apps = dict(self.s.execute(select(Application.status, func.count()).group_by(Application.status)).all())  # type: ignore[arg-type]
        pols = dict(self.s.execute(select(Policy.status, func.count()).group_by(Policy.status)).all())  # type: ignore[arg-type]
        return {
            "applications": apps,
            "policies": pols,
            "totalPolicies": sum(pols.values()),
            "activePolicies": pols.get("ACTIVE", 0),
            "pendingApplications": sum(apps.get(s, 0) for s in ("SUBMITTED", "UNDER_REVIEW", "INFO_REQUESTED")),
            "approvedApplications": apps.get("APPROVED", 0) + apps.get("PAID", 0) + apps.get("CONVERTED", 0),
            "rejectedApplications": apps.get("REJECTED", 0),
        }

    # ------------------------------------------------------------------ daily job
    def run_daily(self, today: date | None = None) -> dict[str, int]:
        today = today or date.today()
        expired_apps = expired_pols = reminders = 0
        for app in self.s.scalars(select(Application).where(Application.status == "APPROVED", Application.approval_expires_at < utcnow())):
            app.status = "EXPIRED"
            self._app_log(app, "APPROVAL_EXPIRED", "APPROVED", None)
            expired_apps += 1
        for pol in self.s.scalars(select(Policy).where(Policy.status == "ACTIVE", Policy.end_date < today)):
            pol.status = "EXPIRED"
            self._pol_log(pol, "EXPIRED", {"endDate": str(pol.end_date)})
            self._event(
                "PolicyExpired",
                {"policy_id": pol.id, "policy_no": pol.policy_no, "customer_id": pol.customer_id, "plan_name": pol.plan_name},
            )
            expired_pols += 1
        horizon = today + timedelta(days=max(self.settings.reminder_milestones, default=30))
        for pol in self.s.scalars(select(Policy).where(Policy.status == "ACTIVE", Policy.end_date >= today, Policy.end_date <= horizon)):
            assert pol.end_date is not None
            days_left = (pol.end_date - today).days
            due = [m for m in self.settings.reminder_milestones if days_left <= m]
            if not due:
                continue
            milestone = min(due)
            exists = self.s.scalar(
                select(RenewalReminder).where(
                    RenewalReminder.policy_id == pol.id,
                    RenewalReminder.term_no == pol.current_term_no,
                    RenewalReminder.milestone_days == milestone,
                )
            )
            if exists:
                continue
            self.s.add(RenewalReminder(policy_id=pol.id, term_no=pol.current_term_no, milestone_days=milestone))
            self._event(
                "PolicyRenewalDue",
                {
                    "policy_id": pol.id,
                    "policy_no": pol.policy_no,
                    "customer_id": pol.customer_id,
                    "plan_name": pol.plan_name,
                    "end_date": pol.end_date,
                    "days_left": days_left,
                },
            )
            reminders += 1
        return {"expiredApprovals": expired_apps, "expiredPolicies": expired_pols, "renewalReminders": reminders}
