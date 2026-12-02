import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import ApiModel, Page
from insureflow_common.security import CurrentPrincipal, Principal, ServicePrincipal, require_permissions

from .models import DeliveryLog, Notification
from .service import NotificationService

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1", tags=["notifications"])
internal = APIRouter(prefix="/internal", tags=["internal"])


class NotificationOut(ApiModel):
    id: uuid.UUID
    category: str
    title: str
    body: str
    link: str | None
    is_read: bool
    created_at: datetime
    read_at: datetime | None


class DeliveryLogOut(ApiModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    channel: str
    destination: str
    subject: str
    status: str
    provider: str
    source_event_type: str
    error: str | None
    created_at: datetime


@router.get("/notifications/me", response_model=Page[NotificationOut])
def mine(
    p: CurrentPrincipal,
    db: DB,
    unread: bool = False,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[NotificationOut]:
    rows, total = NotificationService(db).list_for(p.user_id, unread, page, page_size)
    return Page[NotificationOut](items=[NotificationOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/notifications/me/unread-count")
def unread_count(p: CurrentPrincipal, db: DB) -> dict[str, int]:
    return {"count": NotificationService(db).unread_count(p.user_id)}


@router.post("/notifications/me/read-all")
def read_all(p: CurrentPrincipal, db: DB) -> dict[str, int]:
    n = NotificationService(db).mark_all_read(p.user_id)
    db.commit()
    return {"updated": n}


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def read_one(notification_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Any:
    n = NotificationService(db).mark_read(p.user_id, notification_id)
    db.commit()
    return n


@router.get("/delivery-logs", response_model=Page[DeliveryLogOut])
def delivery_logs(
    _: Annotated[Principal, Depends(require_permissions("notifications:read"))],
    db: DB,
    channel: str | None = None,
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[DeliveryLogOut]:
    rows, total = NotificationService(db).delivery_logs(channel, status, page, page_size)
    return Page[DeliveryLogOut](items=[DeliveryLogOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@internal.get("/stats")
def stats(_: ServicePrincipal, db: DB) -> dict[str, int]:
    return {
        "notifications": db.scalar(select(func.count()).select_from(Notification)) or 0,
        "deliveries": db.scalar(select(func.count()).select_from(DeliveryLog)) or 0,
    }
