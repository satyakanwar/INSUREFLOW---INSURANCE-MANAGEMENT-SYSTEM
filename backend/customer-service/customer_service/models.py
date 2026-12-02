import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

KYC_STATUSES = ("NOT_SUBMITTED", "PENDING", "VERIFIED", "REJECTED")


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
    kyc_status: Mapped[str] = mapped_column(String(20), default="NOT_SUBMITTED", index=True, nullable=False)
    kyc_document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    kyc_id_type: Mapped[str | None] = mapped_column(String(30))
    kyc_id_last4: Mapped[str | None] = mapped_column(String(4))
    kyc_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kyc_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kyc_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kyc_rejection_reason: Mapped[str | None] = mapped_column(Text)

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
