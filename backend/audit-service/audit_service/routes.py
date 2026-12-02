import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import ApiModel, Page
from insureflow_common.security import Principal, ServicePrincipal, require_permissions

from .service import AuditService

DB = Annotated[Session, Depends(get_session)]
Reader = Annotated[Principal, Depends(require_permissions("audit:read"))]
router = APIRouter(prefix="/api/v1/audit-records", tags=["audit"])
internal = APIRouter(prefix="/internal", tags=["internal"])


class AuditOut(ApiModel):
    id: uuid.UUID
    event_id: uuid.UUID
    event_type: str
    occurred_at: datetime
    producer: str
    correlation_id: str | None
    actor_id: str | None
    actor_role: str | None
    entity_type: str
    entity_id: str | None
    summary: dict[str, Any]


def filters(
    actor_id: Annotated[str | None, Query(alias="actorId")] = None,
    event_type: Annotated[str | None, Query(alias="eventType")] = None,
    entity_type: Annotated[str | None, Query(alias="entityType")] = None,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    correlation_id: Annotated[str | None, Query(alias="correlationId")] = None,
    date_from: Annotated[datetime | None, Query(alias="from")] = None,
    date_to: Annotated[datetime | None, Query(alias="to")] = None,
    q: str | None = None,
) -> dict[str, Any]:
    return {
        "actor_id": actor_id,
        "event_type": event_type,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "correlation_id": correlation_id,
        "date_from": date_from,
        "date_to": date_to,
        "q": q,
    }


Filters = Annotated[dict[str, Any], Depends(filters)]


@router.get("", response_model=Page[AuditOut])
def search(
    _: Reader, db: DB, f: Filters, page: int = Query(1, ge=1), page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 50
) -> Page[AuditOut]:
    rows, total = AuditService(db).search(page, page_size, **f)
    return Page[AuditOut](items=[AuditOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/export")
def export(_: Reader, db: DB, f: Filters) -> Response:
    return Response(
        AuditService(db).export_csv(**f), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="audit-records.csv"'}
    )


@router.get("/event-types")
def event_types(_: Reader, db: DB) -> list[str]:
    return AuditService(db).event_types()


@internal.get("/stats")
def stats(_: ServicePrincipal, db: DB) -> dict[str, Any]:
    return AuditService(db).stats()
