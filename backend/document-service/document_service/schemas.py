import uuid
from datetime import datetime

from pydantic import Field

from insureflow_common.schemas import ApiModel


class DocumentOut(ApiModel):
    id: uuid.UUID
    owner_customer_id: uuid.UUID
    category: str
    related_entity_type: str | None
    related_entity_id: uuid.UUID | None
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    status: str
    rejection_reason: str | None
    verified_at: datetime | None
    created_at: datetime


class RejectIn(ApiModel):
    reason: str = Field(min_length=5, max_length=500)


class DownloadLink(ApiModel):
    url: str
    expires_at: datetime
