import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Integer, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base


class Quote(IdMixin, TimestampMixin, Base):
    __tablename__ = "quotes"
    __table_args__ = (
        CheckConstraint("purpose IN ('NEW','RENEWAL')", name="ck_quotes_purpose"),
        CheckConstraint("status IN ('ACTIVE','USED')", name="ck_quotes_status"),
        CheckConstraint("total_premium >= 0", name="ck_quotes_total"),
    )
    quote_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(150), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(30), nullable=False)
    line: Mapped[str] = mapped_column(String(20), nullable=False)
    purpose: Mapped[str] = mapped_column(String(10), default="NEW", nullable=False)
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    sum_insured: Mapped[int] = mapped_column(Integer, nullable=False)
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    rating_version: Mapped[int] = mapped_column(Integer, nullable=False)
    breakdown: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    base_premium: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    loading_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_premium: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    tax_code: Mapped[str] = mapped_column(String(20), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_premium: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="ACTIVE", nullable=False)
    used_by_reference: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @property
    def effective_status(self) -> str:
        vu = self.valid_until if self.valid_until.tzinfo else self.valid_until.replace(tzinfo=utcnow().tzinfo)
        return "EXPIRED" if self.status == "ACTIVE" and vu < utcnow() else self.status
