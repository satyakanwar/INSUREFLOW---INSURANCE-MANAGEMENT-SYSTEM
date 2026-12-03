import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import next_number, utcnow
from insureflow_common.errors import AppError, BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from insureflow_common.events import record_event
from insureflow_common.http import ServiceClient
from insureflow_common.security import ADMIN, SUPER_ADMIN, Principal, ensure_owner_or_perm

from .assessment.worker import enqueue, latest
from .db import NumberSequence, OutboxEvent
from .models import Claim, ClaimAssessment, ClaimInfoRequest, ClaimStatusHistory
from .schemas import ClaimCreate

PRODUCER = "claims-service"
OPEN_STATES = ("SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED", "APPROVED", "SETTLEMENT_PENDING")
REVIEW_STATES = {"SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"}


class ClaimsService:
    def __init__(self, session: Session, policy: ServiceClient | None, high_value_limit: int, ai_enabled: bool = False) -> None:
        self.s, self.policy, self.limit, self.ai_enabled = session, policy, Decimal(high_value_limit), ai_enabled

    def _event(self, et: str, c: Claim, actor: Principal | None, **extra: Any) -> None:
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type=et,
            actor=actor,
            payload={
                "claim_id": c.id,
                "claim_no": c.claim_no,
                "policy_id": c.policy_id,
                "policy_no": c.policy_no,
                "customer_id": c.customer_id,
                "status": c.status,
                **extra,
            },
        )

    def _move(self, c: Claim, to: str, actor: Principal | None, note: str | None = None) -> None:
        c.history.append(
            ClaimStatusHistory(
                from_status=c.status,
                to_status=to,
                note=note,
                actor_id=str(actor.sub) if actor else "system",
                actor_role=actor.primary_role if actor else "SYSTEM",
            )
        )
        c.status = to

    @staticmethod
    def _require(c: Claim, allowed: set[str], what: str) -> None:
        if c.status not in allowed:
            raise AppError(f"Cannot {what} while claim is {c.status}", code="INVALID_STATE", status_code=409)

    def get(self, claim_id: uuid.UUID, lock: bool = False) -> Claim:
        stmt = select(Claim).where(Claim.id == claim_id)
        c = self.s.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
        if c is None:
            raise NotFoundError("Claim not found", code="CLAIM_NOT_FOUND")
        return c

    def get_for(self, p: Principal, claim_id: uuid.UUID) -> Claim:
        c = self.get(claim_id)
        ensure_owner_or_perm(p, c.customer_id, "claims:read")
        return c

    def _eligibility(self, policy_id: uuid.UUID, member_id: str | None = None, incident: date | None = None) -> dict[str, Any]:
        assert self.policy is not None
        params = {k: v for k, v in {"memberId": member_id, "incidentDate": str(incident) if incident else None}.items() if v}
        return self.policy.get(f"/internal/policies/{policy_id}/eligibility", params=params)  # type: ignore[no-any-return]

    def submit(self, actor: Principal, body: ClaimCreate) -> Claim:
        elig = self._eligibility(body.policy_id, body.member_id, body.incident_date)
        if uuid.UUID(elig["customerId"]) != actor.user_id:
            raise NotFoundError("Policy not found", code="POLICY_NOT_FOUND")
        if not elig["eligible"]:
            raise BusinessRuleError("This claim is not eligible", code="CLAIM_NOT_ELIGIBLE", details=elig["reasons"])
        remaining = Decimal(elig["remainingSumInsured"])
        if body.claimed_amount > remaining:
            raise BusinessRuleError(f"Claimed amount exceeds the remaining sum insured ({remaining})", code="EXCEEDS_SUM_INSURED")
        if elig["planType"] == "CRITICAL_ILLNESS" and body.claim_type != "CRITICAL_ILLNESS":
            raise BusinessRuleError("Critical illness plans only accept CRITICAL_ILLNESS claims", code="INVALID_CLAIM_TYPE")
        dup = self.s.scalar(
            select(Claim).where(
                Claim.policy_id == body.policy_id,
                Claim.member_id == body.member_id,
                Claim.incident_date == body.incident_date,
                Claim.status.in_(OPEN_STATES),
            )
        )
        if dup is not None:
            raise ConflictError(f"An open claim ({dup.claim_no}) already exists for this member and date", code="DUPLICATE_CLAIM")
        member = elig["member"]
        c = Claim(
            claim_no=next_number(self.s, NumberSequence, "CLM"),
            policy_id=body.policy_id,
            policy_no=elig["policyNo"],
            customer_id=actor.user_id,
            member_id=body.member_id,
            member_name=member["fullName"],
            member_relationship=member["relationship"],
            claim_type=body.claim_type,
            incident_date=body.incident_date,
            admission_date=body.admission_date,
            discharge_date=body.discharge_date,
            hospital_name=body.hospital_name,
            diagnosis_summary=body.diagnosis_summary,
            claimed_amount=body.claimed_amount,
            document_ids=[str(d) for d in body.document_ids],
            status="SUBMITTED",
            policy_snapshot={k: elig[k] for k in ("planName", "planType", "sumInsured", "remainingSumInsured", "startDate", "endDate")},
        )
        c.history.append(
            ClaimStatusHistory(from_status=None, to_status="SUBMITTED", actor_id=str(actor.sub), actor_role=actor.primary_role)
        )
        self.s.add(c)
        self.s.flush()
        self._event("ClaimSubmitted", c, actor, claimed_amount=c.claimed_amount, member_name=c.member_name)
        if self.ai_enabled:
            enqueue(self.s, c, "SUBMITTED")
        return c

    def assign(self, actor: Principal, claim_id: uuid.UUID, officer_id: uuid.UUID | None) -> Claim:
        c = self.get(claim_id, lock=True)
        target = officer_id or actor.user_id
        if target != actor.user_id and not actor.has("claims:assign"):
            raise ForbiddenError("Only admins can assign claims to other officers")
        if not actor.has("claims:decide"):
            raise ForbiddenError("You do not have permission for this action")
        if target == actor.user_id and c.assigned_officer_id not in (None, actor.user_id) and not actor.has("claims:assign"):
            raise ConflictError("Claim is already assigned to another officer", code="ALREADY_ASSIGNED")
        self._require(c, {"SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"}, "assign")
        c.assigned_officer_id = target
        if c.status == "SUBMITTED":
            self._move(c, "UNDER_REVIEW", actor, f"Assigned to {target}")
        self._event("ClaimAssigned", c, actor, officer_id=target)
        return c

    def _ensure_officer(self, actor: Principal, c: Claim) -> None:
        if not actor.has("claims:decide"):
            raise ForbiddenError("You do not have permission for this action")
        if c.assigned_officer_id != actor.user_id and not (actor.roles & {ADMIN, SUPER_ADMIN}):
            raise ForbiddenError("Only the assigned claims officer or an admin can act on this claim", code="NOT_ASSIGNED")

    def request_info(self, actor: Principal, claim_id: uuid.UUID, message: str) -> Claim:
        c = self.get(claim_id, lock=True)
        self._ensure_officer(actor, c)
        self._require(c, {"UNDER_REVIEW"}, "request information")
        c.info_requests.append(ClaimInfoRequest(message=message))
        self._move(c, "ADDITIONAL_INFO_REQUIRED", actor, message)
        self._event("ClaimInfoRequested", c, actor, message=message)
        return c

    def respond(self, actor: Principal, claim_id: uuid.UUID, response: str, document_ids: list[uuid.UUID]) -> Claim:
        c = self.get_for(actor, claim_id)
        if not actor.is_customer:
            raise ForbiddenError("Only the claimant can respond")
        self._require(c, {"ADDITIONAL_INFO_REQUIRED"}, "respond")
        req = next((r for r in reversed(c.info_requests) if r.status == "OPEN"), None)
        if req is None:
            raise AppError("No open information request", code="NO_OPEN_REQUEST", status_code=409)
        req.response, req.status, req.answered_at, req.document_ids = response, "ANSWERED", utcnow(), [str(d) for d in document_ids]
        c.document_ids = sorted(set(c.document_ids) | set(req.document_ids))
        # Back to the officer if one is assigned; otherwise to the queue (the request came from the automatic check).
        self._move(c, "UNDER_REVIEW" if c.assigned_officer_id else "SUBMITTED", actor)
        self._event("ClaimInfoProvided", c, actor, officer_id=c.assigned_officer_id)
        if self.ai_enabled:
            enqueue(self.s, c, "NEW_DOCUMENTS")
        return c

    # ------------------------------------------------------------------ AI assessment (ADR-019)
    def assessment(self, actor: Principal, claim_id: uuid.UUID) -> tuple[Claim, ClaimAssessment | None, ClaimAssessment | None]:
        """(claim, latest run of any status, latest completed run). Staff only: customers never see AI internals."""
        if not actor.has("claims:read") or actor.is_customer:
            raise ForbiddenError("You do not have permission for this action")
        c = self.get(claim_id)
        return c, latest(self.s, c.id), latest(self.s, c.id, completed_only=True)

    def rerun_assessment(self, actor: Principal, claim_id: uuid.UUID) -> ClaimAssessment:
        if not self.ai_enabled:
            raise AppError("AI claim assessment is turned off (CLAIM_AI_ENABLED=false)", code="AI_DISABLED", status_code=409)
        c = self.get(claim_id, lock=True)
        self._require(c, REVIEW_STATES, "re-run the assessment")
        running = self.s.scalar(
            select(ClaimAssessment).where(ClaimAssessment.claim_id == c.id, ClaimAssessment.status == "RUNNING").limit(1)
        )
        if running is not None:
            raise ConflictError("An assessment is already running for this claim", code="ASSESSMENT_RUNNING")
        return enqueue(self.s, c, "RERUN")

    def _ai_outcome(self, c: Claim, decision: str, amount: Decimal | None, reason: str | None) -> None:
        a = latest(self.s, c.id, completed_only=True)
        if a is None or a.recommendation is None:
            c.ai_recommendation, c.ai_recommended_amount, c.ai_outcome = None, None, "NO_AI"
            return
        c.ai_recommendation, c.ai_recommended_amount = a.recommendation, a.recommended_amount
        if decision == "REJECT":
            outcome = "AGREED" if a.recommendation == "REJECT" else "OVERRIDDEN"
        elif a.recommendation in ("APPROVE", "PARTIAL"):
            outcome = "AGREED" if a.recommended_amount is not None and amount == Decimal(a.recommended_amount) else "CHANGED"
        else:
            outcome = "OVERRIDDEN"
        if outcome != "AGREED" and (not reason or len(reason.strip()) < 5):
            raise BusinessRuleError(
                f"Your decision differs from the AI recommendation ({a.recommendation}"
                + (f" {a.recommended_amount}" if a.recommended_amount is not None else "")
                + "); give a reason (at least 5 characters)",
                code="REASON_REQUIRED",
            )
        c.ai_outcome = outcome

    def decide(self, actor: Principal, claim_id: uuid.UUID, decision: str, amount: Decimal | None, reason: str | None) -> Claim:
        c = self.get(claim_id, lock=True)
        self._ensure_officer(actor, c)
        self._require(c, {"UNDER_REVIEW"}, "decide")
        if decision == "REJECT":
            if not reason or len(reason.strip()) < 5:
                raise BusinessRuleError("A reason (at least 5 characters) is required to reject", code="REASON_REQUIRED")
            self._ai_outcome(c, decision, None, reason)
            c.decision_reason, c.decided_by, c.decided_at = reason, actor.user_id, utcnow()
            self._move(c, "REJECTED", actor, reason)
            self._event("ClaimRejected", c, actor, reason=reason, ai_outcome=c.ai_outcome)
            return c
        if amount is None or amount <= 0:
            raise BusinessRuleError("approvedAmount is required to approve", code="AMOUNT_REQUIRED")
        if amount > Decimal(c.claimed_amount):
            raise BusinessRuleError("Approved amount cannot exceed the claimed amount", code="AMOUNT_EXCEEDS_CLAIM")
        elig = self._eligibility(c.policy_id)
        remaining = Decimal(elig["remainingSumInsured"])
        if amount > remaining:
            raise BusinessRuleError(f"Approved amount exceeds the remaining sum insured ({remaining})", code="EXCEEDS_SUM_INSURED")
        if amount > self.limit and not actor.has("claims:approve_high"):
            raise ForbiddenError(f"Claims above {self.limit:,.0f} need admin approval", code="REQUIRES_ADMIN_APPROVAL")
        self._ai_outcome(c, decision, amount, reason)
        c.approved_amount, c.decision_reason, c.decided_by, c.decided_at = amount, reason, actor.user_id, utcnow()
        self._move(c, "APPROVED", actor, reason)
        self._event("ClaimApproved", c, actor, approved_amount=amount, ai_outcome=c.ai_outcome)
        return c

    def initiate_settlement(self, actor: Principal, claim_id: uuid.UUID) -> Claim:
        c = self.get(claim_id, lock=True)
        self._require(c, {"APPROVED"}, "initiate settlement")
        self._move(c, "SETTLEMENT_PENDING", actor)
        self._event("ClaimSettlementInitiated", c, actor, approved_amount=c.approved_amount)
        return c

    def complete_settlement(self, actor: Principal, claim_id: uuid.UUID, reference: str, settled_on: date, amount: Decimal) -> Claim:
        c = self.get(claim_id, lock=True)
        self._require(c, {"SETTLEMENT_PENDING"}, "record settlement")
        if amount != Decimal(c.approved_amount or 0):
            raise BusinessRuleError("Settled amount must equal the approved amount", code="SETTLEMENT_AMOUNT_MISMATCH")
        if settled_on > date.today():
            raise BusinessRuleError("Settlement date cannot be in the future", code="INVALID_DATE")
        c.settlement_reference, c.settled_on, c.settled_amount = reference, settled_on, amount
        self._move(c, "SETTLED", actor, reference)
        self._event("ClaimSettled", c, actor, settled_amount=amount, reference_no=reference)
        return c

    def search(
        self,
        p: Principal,
        status: str | None,
        assigned_to: uuid.UUID | None,
        policy_id: uuid.UUID | None,
        q: str | None,
        page: int,
        size: int,
    ) -> tuple[list[Claim], int]:
        stmt = select(Claim)
        if p.is_customer:
            stmt = stmt.where(Claim.customer_id == p.user_id)
        elif not p.has("claims:read"):
            raise ForbiddenError("You do not have permission for this action")
        elif assigned_to:
            stmt = stmt.where(Claim.assigned_officer_id == assigned_to)
        if policy_id:
            stmt = stmt.where(Claim.policy_id == policy_id)
        if status:
            stmt = stmt.where(Claim.status.in_(status.split(",")))
        if q:
            stmt = stmt.where(or_(Claim.claim_no.ilike(f"%{q}%"), Claim.policy_no.ilike(f"%{q}%"), Claim.member_name.ilike(f"%{q}%")))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Claim.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def stats(self) -> dict[str, Any]:
        by = dict(self.s.execute(select(Claim.status, func.count()).group_by(Claim.status)).all())  # type: ignore[arg-type]
        settled = self.s.scalar(select(func.coalesce(func.sum(Claim.settled_amount), 0))) or 0
        return {
            "byStatus": by,
            "pendingClaims": sum(by.get(s, 0) for s in ("SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED")),
            "approvedClaims": sum(by.get(s, 0) for s in ("APPROVED", "SETTLEMENT_PENDING", "SETTLED")),
            "rejectedClaims": by.get("REJECTED", 0),
            "totalSettled": str(Decimal(settled).quantize(Decimal("0.01"))),
        }
