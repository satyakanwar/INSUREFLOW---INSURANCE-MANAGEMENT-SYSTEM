import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

# RESUBMISSION_REQUIRED: the automatic KYC check found a problem the customer can fix (ADR-020); they re-submit as after a rejection.
KYC_STATUSES = ("NOT_SUBMITTED", "PENDING", "VERIFIED", "REJECTED", "RESUBMISSION_REQUIRED")


class Customer(TimestampMixin, Base):
    """id is the Auth user id (single identity across services)."""

    __tablename__ = "customers"
    __table_args__ = (CheckConstraint(f"kyc_status IN {KYC_STATUSES}", name="ck_customers_kyc"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(20))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(20))
    occupation: Mapped[str | None] = mapped_column(String(100))
    annual_income_band: Mapped[str | None] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    kyc_status: Mapped[str] = mapped_column(String(30), default="NOT_SUBMITTED", index=True, nullable=False)
    kyc_document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    kyc_id_type: Mapped[str | None] = mapped_column(String(30))
    kyc_id_last4: Mapped[str | None] = mapped_column(String(4))
    kyc_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kyc_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kyc_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kyc_rejection_reason: Mapped[str | None] = mapped_column(Text)
    # AI KYC validation (ADR-020): a summary for sorting the underwriter queue and the customer-facing re-upload message.
    kyc_resubmit_message: Mapped[str | None] = mapped_column(Text)
    kyc_auto_resubmit_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    kyc_ai_recommendation: Mapped[str | None] = mapped_column(String(15))  # VERIFY | NEEDS_REVIEW | REJECT | RESUBMIT
    kyc_ai_confidence: Mapped[str | None] = mapped_column(String(8))
    kyc_ai_fast_track: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    kyc_ai_outcome: Mapped[str | None] = mapped_column(String(12))  # AGREED | REVIEWED | OVERRIDDEN | NO_AI

    addresses: Mapped[list["Address"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="Address.created_at")
    nominees: Mapped[list["Nominee"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="Nominee.created_at")
    family_members: Mapped[list["FamilyMember"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="FamilyMember.created_at"
    )


class Address(IdMixin, TimestampMixin, Base):
    __tablename__ = "addresses"
    __table_args__ = (CheckConstraint("address_type IN ('HOME','WORK','OTHER')", name="ck_addresses_type"),)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False)
    address_type: Mapped[str] = mapped_column(String(10), default="HOME", nullable=False)
    line1: Mapped[str] = mapped_column(String(200), nullable=False)
    line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    pincode: Mapped[str] = mapped_column(String(6), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Nominee(IdMixin, TimestampMixin, Base):
    __tablename__ = "nominees"
    __table_args__ = (CheckConstraint("share_percent > 0 AND share_percent <= 100", name="ck_nominee_share"),)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    relationship: Mapped[str] = mapped_column(String(30), nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    phone: Mapped[str | None] = mapped_column(String(20))
    share_percent: Mapped[int] = mapped_column(Integer, nullable=False)


class FamilyMember(IdMixin, TimestampMixin, Base):
    __tablename__ = "family_members"
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    relationship: Mapped[str] = mapped_column(String(30), nullable=False)
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=False)
    gender: Mapped[str | None] = mapped_column(String(20))


class InsuranceHistory(IdMixin, Base):
    """Read model built from policy events, so the profile can show history without calling Policy."""

    __tablename__ = "insurance_history"
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    policy_no: Mapped[str | None] = mapped_column(String(40))
    plan_name: Mapped[str | None] = mapped_column(String(150))
    event: Mapped[str] = mapped_column(String(40), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class KycCheck(IdMixin, Base):
    """One automatic KYC check run (ADR-020). Stores results only: never the ID number, address or document text."""

    __tablename__ = "kyc_checks"
    __table_args__ = (
        UniqueConstraint("customer_id", "run_no", name="uq_kyc_checks_run"),
        Index("ix_kyc_checks_queue", "status", "next_attempt_at"),
        CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','FAILED','SUPERSEDED')", name="ck_kyc_checks_status"),
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False)
    run_no: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String(12), nullable=False)  # SUBMITTED | RERUN
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # the submission this run checks
    status: Mapped[str] = mapped_column(String(12), default="PENDING", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(String(500))
    mode: Mapped[str | None] = mapped_column(String(12))  # AI | RULES_ONLY
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    id_type: Mapped[str | None] = mapped_column(String(30))
    documents: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)  # type: ignore[type-arg]
    checks: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)  # type: ignore[type-arg]
    risk_flags: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)  # type: ignore[type-arg]
    reasons: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)  # type: ignore[type-arg]
    recommendation: Mapped[str | None] = mapped_column(String(15))
    confidence: Mapped[str | None] = mapped_column(String(8))
    fast_track: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    customer_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class KycFingerprint(IdMixin, Base):
    """Keyed hashes (HMAC) that let us spot the same ID or file on two accounts without storing the ID itself."""

    __tablename__ = "kyc_fingerprints"
    __table_args__ = (
        UniqueConstraint("customer_id", "kind", "value", name="uq_kyc_fingerprint"),
        Index("ix_kyc_fingerprint_lookup", "kind", "value"),
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # ID_NUMBER | IDENTITY | FILE
    value: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
