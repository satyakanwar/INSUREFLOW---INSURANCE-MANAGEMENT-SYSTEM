import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.errors import AppError
from insureflow_common.schemas import Page
from insureflow_common.security import OptionalPrincipal, Principal, ServicePrincipal, StaffPrincipal, require_permissions

from .models import Category, RatingTable, TaxSetting
from .schemas import CategoryIn, CategoryOut, PlanIn, PlanOut, PricingOut, RatingTableIn, RatingTableOut, TaxSettingIn, TaxSettingOut
from .service import ProductService, plan_out

DB = Annotated[Session, Depends(get_session)]
Writer = Annotated[Principal, Depends(require_permissions("products:write"))]
router = APIRouter(prefix="/api/v1", tags=["products"])
internal = APIRouter(prefix="/internal", tags=["internal"])


def rating_out(r: RatingTable) -> RatingTableOut:
    return RatingTableOut.model_validate(r)


@router.get("/categories", response_model=list[CategoryOut])
def categories(db: DB) -> list[Category]:
    return ProductService(db).categories()


@router.post("/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
def create_category(body: CategoryIn, _: Writer, db: DB) -> Category:
    c = ProductService(db).create_category(body.model_dump())
    db.commit()
    return c


@router.get("/plans", response_model=Page[PlanOut])
def list_plans(
    db: DB,
    principal: OptionalPrincipal,
    q: str | None = None,
    category: str | None = None,
    plan_type: Annotated[str | None, Query(alias="planType")] = None,
    line: str | None = None,
    include_inactive: Annotated[bool, Query(alias="includeInactive")] = False,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[PlanOut]:
    show_inactive = include_inactive and principal is not None and principal.is_staff
    rows, total = ProductService(db).search(q, category, plan_type, line, show_inactive, page, page_size)
    return Page[PlanOut](items=[plan_out(p) for p in rows], total=total, page=page, page_size=page_size)


@router.get("/plans/compare", response_model=list[PlanOut])
def compare(db: DB, ids: str = Query(..., description="Comma-separated plan ids (2-4)")) -> list[PlanOut]:
    try:
        plan_ids = [uuid.UUID(x) for x in ids.split(",") if x.strip()]
    except ValueError as exc:
        raise AppError("ids must be UUIDs", code="INVALID_IDS", status_code=422) from exc
    if not 2 <= len(plan_ids) <= 4:
        raise AppError("Compare between 2 and 4 plans", code="INVALID_COMPARE_COUNT", status_code=422)
    svc = ProductService(db)
    return [plan_out(svc.get_plan(i)) for i in plan_ids]


@router.get("/plans/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: uuid.UUID, db: DB, principal: OptionalPrincipal) -> PlanOut:
    return plan_out(ProductService(db).get_plan(plan_id, include_inactive=bool(principal and principal.is_staff)))


@router.post("/plans", response_model=PlanOut, status_code=status.HTTP_201_CREATED)
def create_plan(body: PlanIn, actor: Writer, db: DB) -> PlanOut:
    p = ProductService(db).create_plan(actor, body.model_dump(mode="json"))
    db.commit()
    return plan_out(p)


@router.put("/plans/{plan_id}", response_model=PlanOut)
def update_plan(plan_id: uuid.UUID, body: PlanIn, actor: Writer, db: DB) -> PlanOut:
    data = body.model_dump(mode="json")
    data["category_id"] = body.category_id
    p = ProductService(db).update_plan(actor, plan_id, data)
    db.commit()
    return plan_out(p)


@router.post("/plans/{plan_id}/activate", response_model=PlanOut)
def activate(plan_id: uuid.UUID, actor: Writer, db: DB) -> PlanOut:
    p = ProductService(db).set_active(actor, plan_id, True)
    db.commit()
    return plan_out(p)


@router.post("/plans/{plan_id}/deactivate", response_model=PlanOut)
def deactivate(plan_id: uuid.UUID, actor: Writer, db: DB) -> PlanOut:
    p = ProductService(db).set_active(actor, plan_id, False)
    db.commit()
    return plan_out(p)


@router.get("/plans/{plan_id}/rating-tables", response_model=list[RatingTableOut])
def rating_tables(plan_id: uuid.UUID, _: StaffPrincipal, db: DB) -> list[RatingTableOut]:
    p = ProductService(db).get_plan(plan_id, include_inactive=True)
    return [rating_out(r) for r in reversed(p.rating_tables)]


@router.post("/plans/{plan_id}/rating-tables", response_model=RatingTableOut, status_code=status.HTTP_201_CREATED)
def add_rating_table(plan_id: uuid.UUID, body: RatingTableIn, actor: Writer, db: DB) -> RatingTableOut:
    r = ProductService(db).add_rating_table(actor, plan_id, body)
    db.commit()
    return rating_out(r)


@router.get("/tax-settings", response_model=list[TaxSettingOut])
def tax_settings(_: StaffPrincipal, db: DB) -> list[TaxSetting]:
    return ProductService(db).tax_settings()


@router.post("/tax-settings", response_model=TaxSettingOut, status_code=status.HTTP_201_CREATED)
def add_tax(body: TaxSettingIn, actor: Writer, db: DB) -> TaxSetting:
    t = ProductService(db).add_tax(actor, body.model_dump())
    db.commit()
    return t


@internal.get("/plans/{plan_id}/pricing", response_model=PricingOut)
def pricing(plan_id: uuid.UUID, _: ServicePrincipal, db: DB) -> PricingOut:
    svc = ProductService(db)
    p = svc.get_plan(plan_id, include_inactive=True)
    r = p.active_rating
    if r is None:
        raise AppError("Plan has no active rating table", code="NO_RATING_TABLE", status_code=422)
    tax = svc.tax_rate(p.line)
    return PricingOut(
        plan=plan_out(p), rating=rating_out(r), tax_rate_percent=tax.rate_percent if tax else 0, tax_code=tax.code if tax else "NONE"
    )


@internal.get("/stats")
def stats(_: ServicePrincipal, db: DB) -> dict[str, int]:
    return ProductService(db).stats()
