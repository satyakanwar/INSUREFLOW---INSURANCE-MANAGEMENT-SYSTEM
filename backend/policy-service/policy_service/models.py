import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

APPLICATION_STATUSES = (
    "DRAFT",
    "SUBMITTED",
    "UNDER_REVIEW",
    "INFO_REQUESTED",
    "APPROVED",
    "REJECTED",
    "PAID",
    "CONVERTED",
    "EXPIRED",
    "WITHDRAWN",
)
POLICY_STATUSES = ("PENDING_ACTIVATION", "ACTIVE", "CANCELLATION_REQUESTED", "CANCELLED", "EXPIRED")


class Application(IdMixin, TimestampMixin, Base):
    __tablename__ = "applications"
    __table_args__ = (CheckConstraint(f"status IN {APPLICATION_STATUSES}", name="ck_applications_status"),)

    application_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(150), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(30), nullable=False)
    line: Mapped[str] = mapped_column(String(20), nullable=False)
    sum_insured: Mapped[int] = mapped_column(Integer, nullable=False)
    premium_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    quote_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    proposer: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    nominee: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    declarations_accepted: Mapped[bool] = mapped_column(default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True, nullable=False)
    assigned_underwriter_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    info_requests: Mapped[list["InfoRequest"]] = relationship(
        order_by="InfoRequest.created_at", lazy="selectin", cascade="all, delete-orphan"
    )
    timeline: Mapped[list["ApplicationEvent"]] = relationship(order_by="ApplicationEvent.at", lazy="selectin", cascade="all, delete-orphan")


class ApplicationEvent(IdMixin, Base):
    __tablename__ = "application_events"
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(String(64))
    actor_role: Mapped[str | None] = mapped_column(String(30))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class InfoRequest(IdMixin, Base):
    __tablename__ = "info_requests"
    __table_args__ = (CheckConstraint("status IN ('OPEN','ANSWERED')", name="ck_info_status"),)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    response: Mapped[str | None] = mapped_column(Text)
    document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="OPEN", nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Policy(IdMixin, TimestampMixin, Base):
    __tablename__ = "policies"
    __table_args__ = (
        CheckConstraint(f"status IN {POLICY_STATUSES}", name="ck_policies_status"),
        CheckConstraint("claims_approved_total >= 0", name="ck_policies_claims"),
    )
    policy_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(150), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(30), nullable=False)
    line: Mapped[str] = mapped_column(String(20), nullable=False)
    sum_insured: Mapped[int] = mapped_column(Integer, nullable=False)
    proposer: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    nominee: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date, index=True)
    current_term_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claims_approved_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal(0), nullable=False)

    terms: Mapped[list["PolicyTerm"]] = relationship(order_by="PolicyTerm.term_no", lazy="selectin", cascade="all, delete-orphan")
    history: Mapped[list["PolicyHistory"]] = relationship(order_by="PolicyHistory.at", lazy="selectin", cascade="all, delete-orphan")

    @property
    def current_term(self) -> "PolicyTerm":
        return self.terms[-1]


class PolicyTerm(IdMixin, Base):
    __tablename__ = "policy_terms"
    __table_args__ = (UniqueConstraint("policy_id", "term_no", name="uq_terms_policy_no"),)
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("policies.id", ondelete="CASCADE"), index=True, nullable=False)
    term_no: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    premium_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PolicyHistory(IdMixin, Base):
    __tablename__ = "policy_history"
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("policies.id", ondelete="CASCADE"), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64))
    actor_role: Mapped[str | None] = mapped_column(String(30))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Renewal(IdMixin, TimestampMixin, Base):
    __tablename__ = "renewals"
    __table_args__ = (CheckConstraint("status IN ('AWAITING_PAYMENT','COMPLETED','CANCELLED')", name="ck_renewals_status"),)
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("policies.id", ondelete="CASCADE"), index=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
    premium_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="AWAITING_PAYMENT", nullable=False)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CancellationRequest(IdMixin, Base):
    __tablename__ = "cancellation_requests"
    __table_args__ = (CheckConstraint("status IN ('REQUESTED','APPROVED','REJECTED')", name="ck_cancel_status"),)
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("policies.id", ondelete="CASCADE"), index=True, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="REQUESTED", nullable=False)
    refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    decision_note: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KycProjection(Base):
    """Local copy of each customer's KYC status, maintained from Customer Service events."""

    __tablename__ = "kyc_projection"
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RenewalReminder(IdMixin, Base):
    __tablename__ = "renewal_reminders"
    __table_args__ = (UniqueConstraint("policy_id", "term_no", "milestone_days", name="uq_reminder_once"),)
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    term_no: Mapped[int] = mapped_column(Integer, nullable=False)
    milestone_days: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
