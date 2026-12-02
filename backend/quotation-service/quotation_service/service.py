import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from insureflow_common.db import next_number, utcnow
from insureflow_common.errors import AppError, ConflictError, NotFoundError
from insureflow_common.events import record_event
from insureflow_common.http import ServiceClient
from insureflow_common.security import Principal, ensure_owner_or_perm

from .db import NumberSequence, OutboxEvent
from .domain import Member, age_on, calculate
from .models import Quote
from .schemas import MemberIn

PRODUCER = "quotation-service"


class QuotationService:
    def __init__(self, session: Session, product: ServiceClient, policy: ServiceClient | None = None, validity_days: int = 30) -> None:
        self.s, self.product, self.policy, self.validity_days = session, product, policy, validity_days

    def _pricing(self, plan_id: uuid.UUID) -> dict[str, Any]:
        return self.product.get(f"/internal/plans/{plan_id}/pricing")  # type: ignore[no-any-return]

    def estimate(self, plan_id: uuid.UUID, sum_insured: int, members: list[MemberIn]) -> tuple[dict[str, Any], dict[str, Any]]:
        pricing = self._pricing(plan_id)
        if not pricing["plan"]["isActive"]:
            raise AppError("This plan is not currently available", code="PLAN_INACTIVE", status_code=422)
        result = calculate(pricing, sum_insured, [Member(m.relationship, m.age, m.smoker, m.pre_existing) for m in members])
        return pricing, result

    def _store(
        self,
        actor_customer: uuid.UUID,
        pricing: dict[str, Any],
        result: dict[str, Any],
        sum_insured: int,
        members: list[dict[str, Any]],
        purpose: str,
        policy_id: uuid.UUID | None,
        actor: Principal | None,
    ) -> Quote:
        plan = pricing["plan"]
        q = Quote(
            quote_no=next_number(self.s, NumberSequence, "QTE"),
            customer_id=actor_customer,
            plan_id=uuid.UUID(plan["id"]),
            plan_code=plan["code"],
            plan_name=plan["name"],
            plan_type=plan["planType"],
            line=plan["line"],
            purpose=purpose,
            policy_id=policy_id,
            sum_insured=sum_insured,
            members=members,
            rating_version=result["rating_version"],
            breakdown=result["lines"],
            base_premium=result["base_premium"],
            loading_amount=result["loading_amount"],
            discount_amount=result["discount_amount"],
            net_premium=result["net_premium"],
            tax_code=result["tax_code"],
            tax_rate=result["tax_rate"],
            tax_amount=result["tax_amount"],
            total_premium=result["total_premium"],
            valid_until=utcnow() + timedelta(days=self.validity_days),
        )
        self.s.add(q)
        self.s.flush()
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type="QuoteGenerated",
            actor=actor,
            payload={
                "quote_id": q.id,
                "customer_id": q.customer_id,
                "plan_id": q.plan_id,
                "purpose": purpose,
                "total_premium": q.total_premium,
            },
        )
        return q

    def create(self, actor: Principal, plan_id: uuid.UUID, sum_insured: int, members: list[MemberIn]) -> Quote:
        pricing, result = self.estimate(plan_id, sum_insured, members)
        return self._store(actor.user_id, pricing, result, sum_insured, [m.model_dump(by_alias=True) for m in members], "NEW", None, actor)

    def renewal(self, actor: Principal, policy_id: uuid.UUID) -> Quote:
        if self.policy is None:
            raise AppError("Policy service not configured", code="CONFIG", status_code=500)
        basis = self.policy.get(f"/internal/policies/{policy_id}/renewal-basis")
        if uuid.UUID(basis["customerId"]) != actor.user_id:
            raise NotFoundError("Policy not found")
        start = date.fromisoformat(basis["nextTermStart"])
        members = [
            MemberIn(
                relationship=m["relationship"],
                age=age_on(date.fromisoformat(m["dateOfBirth"]), start),
                smoker=m.get("smoker", False),
                pre_existing=m.get("preExisting", False),
            )
            for m in basis["members"]
        ]
        pricing = self._pricing(uuid.UUID(basis["planId"]))
        result = calculate(pricing, int(basis["sumInsured"]), [Member(m.relationship, m.age, m.smoker, m.pre_existing) for m in members])
        return self._store(
            actor.user_id,
            pricing,
            result,
            int(basis["sumInsured"]),
            [m.model_dump(by_alias=True) for m in members],
            "RENEWAL",
            policy_id,
            actor,
        )

    def get(self, quote_id: uuid.UUID) -> Quote:
        q = self.s.get(Quote, quote_id)
        if q is None:
            raise NotFoundError("Quote not found", code="QUOTE_NOT_FOUND")
        return q

    def get_for(self, principal: Principal, quote_id: uuid.UUID) -> Quote:
        q = self.get(quote_id)
        ensure_owner_or_perm(principal, q.customer_id, "applications:read")
        return q

    def search(self, customer_id: uuid.UUID | None, page: int, size: int) -> tuple[list[Quote], int]:
        stmt = select(Quote)
        if customer_id:
            stmt = stmt.where(Quote.customer_id == customer_id)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Quote.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def use(self, quote_id: uuid.UUID, reference_id: uuid.UUID) -> Quote:
        q = self.s.execute(select(Quote).where(Quote.id == quote_id).with_for_update()).scalar_one_or_none()
        if q is None:
            raise NotFoundError("Quote not found", code="QUOTE_NOT_FOUND")
        if q.status == "USED":
            if q.used_by_reference == reference_id:
                return q
            raise ConflictError("Quote already used", code="QUOTE_ALREADY_USED")
        if q.effective_status == "EXPIRED":
            raise AppError("Quote has expired. Please generate a new quote.", code="QUOTE_EXPIRED", status_code=422)
        q.status = "USED"
        q.used_by_reference = reference_id
        return q

    def stats(self) -> dict[str, int]:
        return {"quotes": self.s.scalar(select(func.count()).select_from(Quote)) or 0}
