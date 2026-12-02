import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.errors import AppError, ConflictError, NotFoundError
from insureflow_common.events import record_event
from insureflow_common.security import Principal

from .db import OutboxEvent
from .models import Category, Plan, RatingTable, TaxSetting
from .schemas import PlanOut, RatingTableIn

PRODUCER = "product-service"


def plan_out(p: Plan) -> PlanOut:
    hint = None
    r = p.active_rating
    if r and r.age_bands and p.sum_insured_options:
        lowest = min(Decimal(str(b["ratePerLakh"])) for b in r.age_bands)
        hint = max(Decimal(r.min_premium), (lowest * Decimal(min(p.sum_insured_options)) / Decimal(100_000)).quantize(Decimal("1")))
    data = {c: getattr(p, c) for c in PlanOut.model_fields if hasattr(p, c)}
    return PlanOut.model_validate({**data, "category_name": p.category.name, "starting_premium_hint": hint})


class ProductService:
    def __init__(self, session: Session) -> None:
        self.s = session

    def _event(self, et: str, payload: dict[str, Any], actor: Principal | None) -> None:
        record_event(self.s, OutboxEvent, producer=PRODUCER, event_type=et, payload=payload, actor=actor)

    def categories(self) -> list[Category]:
        return list(self.s.scalars(select(Category).order_by(Category.name)))

    def create_category(self, data: dict[str, Any]) -> Category:
        if self.s.scalar(select(Category).where(Category.code == data["code"])):
            raise ConflictError("Category code already exists", code="DUPLICATE_CODE")
        c = Category(**data)
        self.s.add(c)
        self.s.flush()
        return c

    def get_plan(self, plan_id: uuid.UUID, include_inactive: bool = False) -> Plan:
        p = self.s.get(Plan, plan_id)
        if p is None or (not p.is_active and not include_inactive):
            raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")
        return p

    def search(
        self, q: str | None, category: str | None, plan_type: str | None, line: str | None, include_inactive: bool, page: int, size: int
    ) -> tuple[list[Plan], int]:
        stmt = select(Plan).join(Category)
        if not include_inactive:
            stmt = stmt.where(Plan.is_active.is_(True))
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(func.lower(Plan.name).like(like), func.lower(Plan.description).like(like), func.lower(Plan.code).like(like))
            )
        if category:
            stmt = stmt.where(Category.code == category)
        if plan_type:
            stmt = stmt.where(Plan.plan_type == plan_type)
        if line:
            stmt = stmt.where(Plan.line == line)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(self.s.scalars(stmt.order_by(Plan.name).offset((page - 1) * size).limit(size)).unique())
        return rows, total

    def create_plan(self, actor: Principal, data: dict[str, Any]) -> Plan:
        if self.s.scalar(select(Plan).where(Plan.code == data["code"])):
            raise ConflictError("Plan code already exists", code="DUPLICATE_CODE")
        cat = self.s.get(Category, data["category_id"])
        if cat is None:
            raise NotFoundError("Category not found")
        p = Plan(**data, line=cat.line, is_active=False)  # new plans start inactive until a rating table exists
        self.s.add(p)
        self.s.flush()
        self._event("ProductPublished", {"plan_id": p.id, "code": p.code, "name": p.name, "action": "created"}, actor)
        return p

    def update_plan(self, actor: Principal, plan_id: uuid.UUID, data: dict[str, Any]) -> Plan:
        p = self.get_plan(plan_id, include_inactive=True)
        if data["code"] != p.code and self.s.scalar(select(Plan).where(Plan.code == data["code"])):
            raise ConflictError("Plan code already exists", code="DUPLICATE_CODE")
        for k, v in data.items():
            setattr(p, k, v)
        self._event("ProductPublished", {"plan_id": p.id, "code": p.code, "name": p.name, "action": "updated"}, actor)
        return p

    def set_active(self, actor: Principal, plan_id: uuid.UUID, active: bool) -> Plan:
        p = self.get_plan(plan_id, include_inactive=True)
        if active and p.active_rating is None:
            raise AppError("Add a rating table before activating this plan", code="NO_RATING_TABLE", status_code=422)
        p.is_active = active
        self._event(
            "ProductPublished" if active else "ProductDeactivated",
            {"plan_id": p.id, "code": p.code, "name": p.name, "action": "activated" if active else "deactivated"},
            actor,
        )
        return p

    def add_rating_table(self, actor: Principal | None, plan_id: uuid.UUID, body: RatingTableIn) -> RatingTable:
        p = self.get_plan(plan_id, include_inactive=True)
        bands = body.age_bands
        if bands[0].min_age > p.min_member_age or bands[-1].max_age < p.max_entry_age:
            raise AppError(f"Age bands must cover ages {p.min_member_age}-{p.max_entry_age}", code="AGE_BANDS_INCOMPLETE", status_code=422)
        if str(p.max_members) not in body.member_factors and p.plan_type == "FAMILY_FLOATER":
            raise AppError(
                "memberFactors must cover every member count up to maxMembers", code="MEMBER_FACTORS_INCOMPLETE", status_code=422
            )
        version = (max((r.version for r in p.rating_tables), default=0)) + 1
        for r in p.rating_tables:
            r.is_active = False
        rt = RatingTable(
            plan_id=p.id,
            version=version,
            effective_from=body.effective_from,
            is_active=True,
            age_bands=[b.model_dump(mode="json", by_alias=True) for b in bands],
            member_factors=body.member_factors,
            loadings=body.loadings,
            discounts=body.discounts,
            min_premium=body.min_premium,
            notes=body.notes,
            created_by=actor.user_id if actor and not actor.is_service else None,
        )
        p.rating_tables.append(rt)
        self.s.flush()
        self._event("RatingTablePublished", {"plan_id": p.id, "version": version}, actor)
        return rt

    def tax_rate(self, line: str, on: date | None = None) -> TaxSetting | None:
        on = on or date.today()
        return self.s.scalar(
            select(TaxSetting)
            .where(TaxSetting.line == line, TaxSetting.effective_from <= on)
            .order_by(TaxSetting.effective_from.desc())
            .limit(1)
        )

    def tax_settings(self) -> list[TaxSetting]:
        return list(self.s.scalars(select(TaxSetting).order_by(TaxSetting.line, TaxSetting.effective_from.desc())))

    def add_tax(self, actor: Principal, data: dict[str, Any]) -> TaxSetting:
        t = TaxSetting(**data, created_by=actor.user_id)
        self.s.add(t)
        self.s.flush()
        return t

    def stats(self) -> dict[str, int]:
        total = self.s.scalar(select(func.count()).select_from(Plan)) or 0
        active = self.s.scalar(select(func.count()).select_from(Plan).where(Plan.is_active.is_(True))) or 0
        return {"plans": total, "activePlans": active}
