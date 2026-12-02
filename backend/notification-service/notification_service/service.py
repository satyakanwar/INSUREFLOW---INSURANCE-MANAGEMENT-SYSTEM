import logging
import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import NotFoundError
from insureflow_common.events import EventEnvelope, EventHandlers

from .models import DeliveryLog, Notification, Recipient
from .providers import EmailProvider, SmsProvider, mask
from .templates import T

log = logging.getLogger("notification.service")


def upsert_recipient(session: Session, p: dict[str, Any], id_key: str = "user_id") -> None:
    uid = uuid.UUID(p[id_key])
    r = session.get(Recipient, uid)
    if r is None:
        session.add(Recipient(user_id=uid, email=p.get("email") or "", phone=p.get("phone"), full_name=p.get("full_name") or ""))
    else:
        r.email = p.get("email") or r.email
        r.phone = p.get("phone", r.phone)
        r.full_name = p.get("full_name") or r.full_name
    session.flush()


def build_handlers(email: EmailProvider, sms: SmsProvider) -> EventHandlers:
    handlers = EventHandlers()

    def notify(session: Session, env: EventEnvelope) -> None:
        p = env.payload
        if env.event_type in {"CustomerRegistered", "StaffUserCreated"}:
            upsert_recipient(session, p)
        elif env.event_type == "CustomerProfileUpdated":
            upsert_recipient(session, p, "customer_id")
            return
        tpl = T.get(env.event_type)
        if tpl is None or not p.get(tpl.recipient_key):
            return
        uid = uuid.UUID(str(p[tpl.recipient_key]))
        title, body, link = tpl.title(p), tpl.body(p), tpl.link(p)
        if "IN_APP" in tpl.channels:
            session.add(
                Notification(user_id=uid, category=tpl.category, title=title, body=body, link=link, source_event_type=env.event_type)
            )
        recipient = session.get(Recipient, uid)
        email_to = p.get("email") or (recipient.email if recipient else None)
        for channel, dest in (("EMAIL", email_to), ("SMS", recipient.phone if recipient else None)):
            if channel not in tpl.channels:
                continue
            if not dest:
                session.add(
                    DeliveryLog(
                        user_id=uid,
                        channel=channel,
                        destination="-",
                        subject=title,
                        status="SKIPPED",
                        provider="-",
                        source_event_type=env.event_type,
                        error="No contact on file",
                    )
                )
                continue
            provider: Any = email if channel == "EMAIL" else sms
            try:
                if channel == "EMAIL":
                    email.send(dest, title, f"{body}\n\n- InsureFlow")
                else:
                    sms.send(dest, f"InsureFlow: {title}")
                status, error = "SENT", None
            except Exception as exc:  # noqa: BLE001 - a provider outage must not block the in-app notification
                log.warning("%s delivery failed: %s", channel, exc)
                status, error = "FAILED", str(exc)[:300]
            session.add(
                DeliveryLog(
                    user_id=uid,
                    channel=channel,
                    destination=mask(dest),
                    subject=title,
                    status=status,
                    provider=provider.name,
                    source_event_type=env.event_type,
                    error=error,
                )
            )

    for event_type in {*T.keys(), "CustomerProfileUpdated"}:
        handlers.on(event_type)(notify)
    return handlers


class NotificationService:
    def __init__(self, session: Session) -> None:
        self.s = session

    def list_for(self, user_id: uuid.UUID, unread_only: bool, page: int, size: int) -> tuple[list[Notification], int]:
        stmt = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(Notification.is_read.is_(False))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Notification.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def unread_count(self, user_id: uuid.UUID) -> int:
        return (
            self.s.scalar(
                select(func.count()).select_from(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))
            )
            or 0
        )

    def mark_read(self, user_id: uuid.UUID, notification_id: uuid.UUID) -> Notification:
        n = self.s.get(Notification, notification_id)
        if n is None or n.user_id != user_id:
            raise NotFoundError("Notification not found")
        if not n.is_read:
            n.is_read, n.read_at = True, utcnow()
        return n

    def mark_all_read(self, user_id: uuid.UUID) -> int:
        res = self.s.execute(
            update(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
            .values(is_read=True, read_at=utcnow())
        )
        return res.rowcount or 0  # type: ignore[attr-defined]

    def delivery_logs(self, channel: str | None, status: str | None, page: int, size: int) -> tuple[list[DeliveryLog], int]:
        stmt = select(DeliveryLog)
        if channel:
            stmt = stmt.where(DeliveryLog.channel == channel)
        if status:
            stmt = stmt.where(DeliveryLog.status == status)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(DeliveryLog.created_at.desc()).offset((page - 1) * size).limit(size))), total
