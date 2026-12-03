"""assistant_db tables: knowledge documents and their chunks, chat conversations and messages (ADR-017)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from insureflow_common.db import IdMixin, TimestampMixin, utcnow

from .db import Base

DOCUMENT_TYPES = ("POLICY_WORDING", "BROCHURE", "CLAIM_GUIDE", "FAQ", "PROCEDURE", "OTHER")
AUDIENCES = ("CUSTOMER", "STAFF", "ALL")
STATUSES = ("PENDING", "PROCESSING", "INDEXED", "FAILED", "DELETING")
ROLES = ("user", "assistant")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class KnowledgeDocument(IdMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        CheckConstraint(_in("document_type", DOCUMENT_TYPES), name="ck_kdoc_type"),
        CheckConstraint(_in("audience", AUDIENCES), name="ck_kdoc_audience"),
        CheckConstraint(_in("status", STATUSES), name="ck_kdoc_status"),
        CheckConstraint("version >= 1", name="ck_kdoc_version"),
        CheckConstraint("size_bytes > 0", name="ck_kdoc_size"),
        # Duplicate detection (BR-KB-03): one live document per file content. A document being deleted does not count.
        Index(
            "uq_kdoc_sha256_live",
            "sha256",
            unique=True,
            postgresql_where=text("status <> 'DELETING'"),
            sqlite_where=text("status <> 'DELETING'"),
        ),
        Index("ix_kdoc_status_next", "status", "next_attempt_at"),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type: Mapped[str] = mapped_column(String(20), nullable=False)
    audience: Mapped[str] = mapped_column(String(10), nullable=False)
    plan_code: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)  # product plan code (BR-KB-02)
    # BR-KB-13: optional list of staff roles allowed to retrieve a STAFF document in chat (empty/NULL = every staff role).
    allowed_roles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    content_type: Mapped[str] = mapped_column(String(100), default="application/pdf", server_default="application/pdf", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Every change that needs (re)indexing (upload, new file, metadata edit, re-index) bumps `revision`. Chunks are stored
    # and indexed per revision; `indexed_revision` is the one that is live for retrieval. It stays on the old revision while
    # a new one is processing, so answers keep working during a re-index; NULL until the first successful indexing.
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    indexed_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="PENDING", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    blob_name: Mapped[str] = mapped_column(String(400), nullable=False)
    previous_blob_name: Mapped[str | None] = mapped_column(String(400), nullable=True)  # deleted after the new version indexes
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)  # "<deployment>:<dims>" or "bm25"
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)  # safe, user-facing
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # retry backoff
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(back_populates="document", cascade="all, delete-orphan", passive_deletes=True)


class KnowledgeChunk(Base):
    """Text of each indexed chunk. Source of truth for the local BM25 backend and for re-embedding without re-extraction."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        CheckConstraint("page >= 1", name="ck_kchunk_page"),
        Index("ix_kchunk_document", "document_id", "revision", "chunk_index"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)  # "<document uuid>_r<revision>_<index>", also the search key
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")


class ChatConversation(IdMixin, TimestampMixin, Base):
    __tablename__ = "chat_conversations"
    __table_args__ = (
        CheckConstraint("user_type IN ('customer', 'staff')", name="ck_conv_user_type"),
        Index("ix_conv_user_updated", "user_id", "updated_at"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)  # owner from the verified token (BR-KB-08)
    user_type: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Not passive: the ORM deletes the messages itself, so deleting a conversation never leaves message text behind.
    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.created_at"
    )


class ChatMessage(IdMixin, Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="ck_msg_role"),
        Index("ix_msg_conversation_created", "conversation_id", "created_at"),
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    grounded: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conversation: Mapped[ChatConversation] = relationship(back_populates="messages")
