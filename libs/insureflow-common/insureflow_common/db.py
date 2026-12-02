"""Database helpers: engine/session factory, common mixins, outbox/inbox tables, number sequences."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from sqlalchemy import JSON, DateTime, Index, Integer, String, Text, Uuid, create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool


def utcnow() -> datetime:
    return datetime.now(UTC)


class Database:
    def __init__(self, url: str, echo: bool = False) -> None:
        if not url:
            raise RuntimeError("DATABASE_URL is not configured (copy .env.example to .env)")
        kwargs: dict[str, Any] = {"echo": echo, "future": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in url:
                kwargs["poolclass"] = StaticPool
        else:
            kwargs.update(pool_pre_ping=True, pool_size=5, max_overflow=10)
        self.url = url
        self.engine: Engine = create_engine(url, **kwargs)
        self.SessionLocal = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    def session(self) -> Session:
        return self.SessionLocal()

    def ping(self) -> bool:
        from sqlalchemy import text

        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True


def get_session(request: Request) -> Iterator[Session]:
    db: Database = request.app.state.db
    session = db.session()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


def make_infra_tables(base: Any) -> tuple[Any, Any, Any]:
    """Create the outbox, processed-events (inbox) and number-sequence tables on a service's own Base."""

    class OutboxEvent(base):  # type: ignore[valid-type,misc]
        __tablename__ = "outbox_events"
        __table_args__ = (Index("ix_outbox_events_unpublished", "published_at", "created_at"),)
        id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
        event_type: Mapped[str] = mapped_column(String(100), nullable=False)
        routing_key: Mapped[str] = mapped_column(String(200), nullable=False)
        envelope: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
        published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
        last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    class ProcessedEvent(base):  # type: ignore[valid-type,misc]
        __tablename__ = "processed_events"
        event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
        event_type: Mapped[str] = mapped_column(String(100), nullable=False)
        processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    class NumberSequence(base):  # type: ignore[valid-type,misc]
        __tablename__ = "number_sequences"
        name: Mapped[str] = mapped_column(String(50), primary_key=True)
        last_value: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    return OutboxEvent, ProcessedEvent, NumberSequence


def next_number(session: Session, sequence_model: Any, prefix: str, width: int = 6) -> str:
    """Business numbers like POL-HLT-2026-000045. Row-locked so concurrent requests never collide."""
    year = utcnow().year
    name = f"{prefix}-{year}"
    for _ in range(3):
        row = session.execute(select(sequence_model).where(sequence_model.name == name).with_for_update()).scalar_one_or_none()
        if row is None:
            try:
                with session.begin_nested():
                    row = sequence_model(name=name, last_value=0)
                    session.add(row)
                    session.flush()
            except IntegrityError:
                continue
        row.last_value += 1
        session.flush()
        return f"{name}-{row.last_value:0{width}d}"
    raise RuntimeError("Could not allocate a sequence number")
