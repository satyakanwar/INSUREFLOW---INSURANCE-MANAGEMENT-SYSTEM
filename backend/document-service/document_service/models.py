import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from insureflow_common.db import IdMixin, TimestampMixin

from .db import Base

CATEGORIES = ("KYC", "MEDICAL", "APPLICATION", "CLAIM", "POLICY", "OTHER")
STATUSES = ("PENDING", "VERIFIED", "REJECTED", "GENERATED")


class Document(IdMixin, TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(f"category IN {CATEGORIES}", name="ck_documents_category"),
        CheckConstraint(f"status IN {STATUSES}", name="ck_documents_status"),
        CheckConstraint("size_bytes > 0", name="ck_documents_size"),
        Index("ix_documents_owner_sha256", "owner_customer_id", "sha256"),  # duplicate detection (BR-D-04)
    )
    owner_customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    related_entity_type: Mapped[str | None] = mapped_column(String(20))
    related_entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    original_filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    # Blob container the file is in (STORAGE_PROVIDER=azure_blob); NULL = stored before per-category containers existed.
    storage_container: Mapped[str | None] = mapped_column(String(63))
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_by: Mapped[str] = mapped_column(String(64), nullable=False)
