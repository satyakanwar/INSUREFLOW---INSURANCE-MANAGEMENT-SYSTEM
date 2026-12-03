import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

CLAIM_STATUSES = ("SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED", "APPROVED", "REJECTED", "SETTLEMENT_PENDING", "SETTLED")
CLAIM_TYPES = ("HOSPITALISATION", "DAY_CARE", "CRITICAL_ILLNESS", "OTHER")


class Claim(IdMixin, TimestampMixin, Base):
    __tablename__ = "claims"
    __table_args__ = (
        CheckConstraint(f"status IN {CLAIM_STATUSES}", name="ck_claims_status"),
        CheckConstraint(f"claim_type IN {CLAIM_TYPES}", name="ck_claims_type"),
        CheckConstraint("claimed_amount > 0", name="ck_claims_claimed"),
        CheckConstraint(
            "approved_amount IS NULL OR (approved_amount >= 0 AND approved_amount <= claimed_amount)", name="ck_claims_approved"
        ),
    )
    claim_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    policy_no: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    member_id: Mapped[str] = mapped_column(String(64), nullable=False)
    member_name: Mapped[str] = mapped_column(String(150), nullable=False)
    member_relationship: Mapped[str] = mapped_column(String(20), nullable=False)
    claim_type: Mapped[str] = mapped_column(String(20), nullable=False)
    incident_date: Mapped[date] = mapped_column(Date, nullable=False)
    admission_date: Mapped[date | None] = mapped_column(Date)
    discharge_date: Mapped[date | None] = mapped_column(Date)
    hospital_name: Mapped[str] = mapped_column(String(200), nullable=False)
    diagnosis_summary: Mapped[str] = mapped_column(Text, nullable=False)  # sensitive health data
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(30), default="SUBMITTED", index=True, nullable=False)
    assigned_officer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settlement_reference: Mapped[str | None] = mapped_column(String(100))
    settled_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    settled_on: Mapped[date | None] = mapped_column(Date)
    document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    # AI assessment vs the officer's final decision (ADR-019), set when the officer decides.
    ai_recommendation: Mapped[str | None] = mapped_column(String(12))
    ai_recommended_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    ai_outcome: Mapped[str | None] = mapped_column(String(12))  # AGREED | CHANGED | OVERRIDDEN | NO_AI

    history: Mapped[list["ClaimStatusHistory"]] = relationship(
        order_by="ClaimStatusHistory.at", lazy="selectin", cascade="all, delete-orphan"
    )
    info_requests: Mapped[list["ClaimInfoRequest"]] = relationship(
        order_by="ClaimInfoRequest.created_at", lazy="selectin", cascade="all, delete-orphan"
    )


class ClaimStatusHistory(IdMixin, Base):
    __tablename__ = "claim_status_history"
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(String(64))
    actor_role: Mapped[str | None] = mapped_column(String(30))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ClaimInfoRequest(IdMixin, Base):
    __tablename__ = "claim_info_requests"
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    response: Mapped[str | None] = mapped_column(Text)
    document_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="OPEN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


ASSESSMENT_STATUSES = ("PENDING", "RUNNING", "COMPLETED", "FAILED", "SUPERSEDED")
RECOMMENDATIONS = ("APPROVE", "PARTIAL", "REJECT", "NEED_INFO")


class ClaimAssessment(IdMixin, Base):
    """One AI assessment run for a claim (ADR-019). The latest run (highest run_no) is the one shown to officers.

    Holds only structured results (document types, extracted fields, checks, proposal); never the full document text."""

    __tablename__ = "claim_assessments"
    __table_args__ = (
        UniqueConstraint("claim_id", "run_no", name="uq_assessment_run"),
        CheckConstraint(f"status IN {ASSESSMENT_STATUSES}", name="ck_assessment_status"),
        CheckConstraint(f"recommendation IS NULL OR recommendation IN {RECOMMENDATIONS}", name="ck_assessment_rec"),
        Index("ix_assessment_queue", "status", "next_attempt_at"),
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=False)
    run_no: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # SUBMITTED | NEW_DOCUMENTS | RERUN
    status: Mapped[str] = mapped_column(String(12), default="PENDING", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(String(500))
    mode: Mapped[str | None] = mapped_column(String(12))  # AI | RULES_ONLY (no model configured / model failed)
    documents: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    checklist: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    recommendation: Mapped[str | None] = mapped_column(String(12))
    recommended_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    deductions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    confidence: Mapped[str | None] = mapped_column(String(8))  # HIGH | MEDIUM | LOW
    risk_flags: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    customer_request: Mapped[str | None] = mapped_column(Text)  # message sent to the customer, if any
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ClaimDocumentFingerprint(IdMixin, Base):
    """Identifies a bill or file across claims to flag re-used documents (risk flag only, never an automatic rejection)."""

    __tablename__ = "claim_document_fingerprints"
    __table_args__ = (UniqueConstraint("claim_id", "document_id", name="uq_fingerprint_claim_doc"),)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    bill_key: Mapped[str | None] = mapped_column(String(200), index=True)  # normalised hospital + bill number
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
