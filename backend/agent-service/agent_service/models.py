"""agent_db tables (ADR-021). This service owns only these; everything else is read through other services' APIs."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

MESSAGE_ROLES = ("user", "assistant")
RUN_STATUSES = ("OK", "DEGRADED", "FAILED")


class AgentConversation(IdMixin, TimestampMixin, Base):
    """One chat thread. Only its owner (user_id = JWT subject) can read or continue it."""

    __tablename__ = "agent_conversations"
    __table_args__ = (Index("ix_agent_conv_user_updated", "user_id", "updated_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    # The matching conversation in assistant-service, so follow-up questions keep their RAG context there too
    assistant_conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # What the supervisor remembers for follow-ups ("check it again"): last_document_id, last_claim_id
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    messages: Mapped[list["AgentMessage"]] = relationship(
        back_populates="conversation", order_by="AgentMessage.created_at", cascade="all, delete-orphan"
    )


class AgentMessage(IdMixin, Base):
    __tablename__ = "agent_messages"
    __table_args__ = (CheckConstraint(f"role IN {MESSAGE_ROLES}", name="ck_agent_msg_role"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    agent: Mapped[str | None] = mapped_column(String(40), nullable=True)  # which agent answered (assistant messages)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # structured extras, e.g. plan comparison
    verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # answer grounded in retrieved documents
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conversation: Mapped[AgentConversation] = relationship(back_populates="messages")


class AgentRun(IdMixin, Base):
    """Audit log of one request: which agents and tools ran, how long they took and how it ended (no message text)."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="ck_agent_run_status"),
        Index("ix_agent_runs_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # chat | documents.verify | claims.analyze
    route: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)  # agents in the order they ran
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)  # tool calls: name, status, ms
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


VERIFICATION_STATUSES = ("no_issues_found", "review_required", "unreadable")
VERIFICATION_TRIGGERS = ("USER", "STAFF", "UPLOAD")
JOB_STATUSES = ("PENDING", "RUNNING", "DONE", "FAILED")


class DocumentVerification(IdMixin, Base):
    """One automated check of one uploaded document (Document Verification Agent). The original file stays untouched in
    document-service; this row keeps the findings and the evidence lines they are based on."""

    __tablename__ = "document_verifications"
    __table_args__ = (
        CheckConstraint(f"status IN {VERIFICATION_STATUSES}", name="ck_docver_status"),
        CheckConstraint(f"trigger IN {VERIFICATION_TRIGGERS}", name="ck_docver_trigger"),
        Index("ix_docver_document_created", "document_id", "created_at"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    owner_customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    related_entity_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    related_entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # None = automatic after upload
    trigger: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    document_type: Mapped[str] = mapped_column(String(30), nullable=False)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)  # full staff report (see verification/service.py)
    read_method: Mapped[str] = mapped_column(String(12), nullable=False)  # PDF_TEXT | OCR | NONE
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class VerificationJob(IdMixin, TimestampMixin, Base):
    """Queue for automatic checks after an upload (DocumentUploaded event); processed by verification/worker.py."""

    __tablename__ = "verification_jobs"
    __table_args__ = (
        CheckConstraint(f"status IN {JOB_STATUSES}", name="ck_vjob_status"),
        Index("ix_vjob_status_next", "status", "next_attempt_at"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="PENDING", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)


CLAIM_NEXT_STEPS = ("request_additional_information", "further_investigation", "human_review")


class ClaimAnalysis(IdMixin, Base):
    """One Claims Analysis Agent run for a claims officer. Advisory only: no decision is stored or made here."""

    __tablename__ = "claim_analyses"
    __table_args__ = (
        CheckConstraint(f"recommendation IN {CLAIM_NEXT_STEPS}", name="ck_claim_analysis_rec"),
        Index("ix_claim_analysis_claim_created", "claim_id", "created_at"),
    )

    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    recommendation: Mapped[str] = mapped_column(String(40), nullable=False)
    coverage_status: Mapped[str] = mapped_column(String(30), nullable=False)
    documents_status: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float] = mapped_column(nullable=False)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
