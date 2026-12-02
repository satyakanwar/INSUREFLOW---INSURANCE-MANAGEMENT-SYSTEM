import csv
import io
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import distinct, func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.events import EVENT_CATALOG, EventEnvelope, EventHandlers

from .models import AuditRecord

# Never copy secrets or health details into the audit trail.
DROP_KEYS = {"verification_url", "reset_url", "diagnosis_summary", "medical_history", "members", "token", "password"}


def summarise(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k not in DROP_KEYS}


handlers = EventHandlers()


@handlers.on_any
def record(session: Session, env: EventEnvelope) -> None:
    entity_type, id_key = EVENT_CATALOG.get(env.event_type, ("unknown", "unknown", ""))[1:]
    entity_id = env.payload.get(id_key)
    session.add(
        AuditRecord(
            event_id=env.event_id,
            event_type=env.event_type,
            event_version=env.event_version,
            occurred_at=env.occurred_at,
            producer=env.producer,
            correlation_id=env.correlation_id,
            actor_id=env.actor.user_id,
            actor_role=env.actor.role,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id else None,
            summary=summarise(env.payload),
        )
    )


class AuditService:
    def __init__(self, session: Session) -> None:
        self.s = session

    def _query(
        self,
        actor_id: str | None,
        event_type: str | None,
        entity_type: str | None,
        entity_id: str | None,
        correlation_id: str | None,
        date_from: datetime | None,
        date_to: datetime | None,
        q: str | None,
    ) -> Any:
        stmt = select(AuditRecord)
        if actor_id:
            stmt = stmt.where(AuditRecord.actor_id == actor_id)
        if event_type:
            stmt = stmt.where(AuditRecord.event_type.in_(event_type.split(",")))
        if entity_type:
            stmt = stmt.where(AuditRecord.entity_type == entity_type)
        if entity_id:
            stmt = stmt.where(AuditRecord.entity_id == entity_id)
        if correlation_id:
            stmt = stmt.where(AuditRecord.correlation_id == correlation_id)
        if date_from:
            stmt = stmt.where(AuditRecord.occurred_at >= date_from)
        if date_to:
            stmt = stmt.where(AuditRecord.occurred_at <= date_to)
        if q:
            stmt = stmt.where(
                or_(AuditRecord.event_type.ilike(f"%{q}%"), AuditRecord.entity_id.ilike(f"%{q}%"), AuditRecord.actor_id.ilike(f"%{q}%"))
            )
        return stmt

    def search(self, page: int, size: int, **filters: Any) -> tuple[list[AuditRecord], int]:
        stmt = self._query(**filters)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(AuditRecord.occurred_at.desc()).offset((page - 1) * size).limit(size))), total

    def export_csv(self, limit: int = 10_000, **filters: Any) -> str:
        rows = self.s.scalars(self._query(**filters).order_by(AuditRecord.occurred_at.desc()).limit(limit))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            ["occurred_at", "event_type", "actor_role", "actor_id", "entity_type", "entity_id", "producer", "correlation_id", "summary"]
        )
        for r in rows:
            w.writerow(
                [
                    r.occurred_at.isoformat(),
                    r.event_type,
                    r.actor_role,
                    r.actor_id,
                    r.entity_type,
                    r.entity_id,
                    r.producer,
                    r.correlation_id,
                    "; ".join(f"{k}={v}" for k, v in r.summary.items()),
                ]
            )
        return buf.getvalue()

    def event_types(self) -> list[str]:
        return list(self.s.scalars(select(distinct(AuditRecord.event_type)).order_by(AuditRecord.event_type)))

    def stats(self) -> dict[str, Any]:
        total = self.s.scalar(select(func.count()).select_from(AuditRecord)) or 0
        last24 = (
            self.s.scalar(select(func.count()).select_from(AuditRecord).where(AuditRecord.occurred_at >= utcnow() - timedelta(days=1))) or 0
        )
        recent = self.s.scalars(select(AuditRecord).order_by(AuditRecord.occurred_at.desc()).limit(10))
        return {
            "records": total,
            "last24h": last24,
            "recent": [
                {
                    "eventType": r.event_type,
                    "actorRole": r.actor_role,
                    "entityType": r.entity_type,
                    "entityId": r.entity_id,
                    "occurredAt": r.occurred_at.isoformat(),
                }
                for r in recent
            ],
        }
