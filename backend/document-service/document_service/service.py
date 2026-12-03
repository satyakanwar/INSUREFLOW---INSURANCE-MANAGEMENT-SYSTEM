import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import AppError, ForbiddenError, NotFoundError
from insureflow_common.events import EventEnvelope, record_event
from insureflow_common.http import ServiceClient
from insureflow_common.security import Principal, ensure_owner_or_perm

from .db import OutboxEvent
from .models import Document
from .pdf import policy_schedule_pdf
from .storage import Storage, StorageError, StorageNotFoundError

log = logging.getLogger("document.service")

PRODUCER = "document-service"
MAGIC = {"application/pdf": [b"%PDF-"], "image/png": [b"\x89PNG\r\n\x1a\n"], "image/jpeg": [b"\xff\xd8\xff"]}
EXT = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}
RELATED = {"APPLICATION", "CLAIM", "POLICY", "CUSTOMER"}


def sniff(data: bytes) -> str | None:
    for ctype, sigs in MAGIC.items():
        if any(data.startswith(s) for s in sigs):
            return ctype
    return None


def safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", (name or "file").replace("\\", "/").split("/")[-1]).strip()[:150]
    return base or "file"


def _default_container(category: str) -> str:
    return {"CLAIM": "claim-documents", "POLICY": "generated-policy-documents"}.get(category, "customer-documents")


class DocumentService:
    def __init__(
        self,
        session: Session,
        storage: Storage,
        clients: dict[str, ServiceClient],
        signing_key: str,
        max_mb: int,
        *,
        container_for: Callable[[str], str] = _default_container,
        legacy_container: str = "documents",
    ) -> None:
        self.s, self.storage, self.clients, self.key, self.max_bytes = session, storage, clients, signing_key, max_mb * 1024 * 1024
        self.container_for = container_for
        self.legacy_container = legacy_container

    # ---- storage (business rules stay here; adapters only move bytes)
    def _store(self, key: str, data: bytes, content_type: str, category: str) -> str:
        container = self.container_for(category)
        try:
            # Blob metadata: no personal data, only what helps operators reconcile files with rows.
            self.storage.put(key, data, content_type, container=container, metadata={"category": category})
        except StorageError as exc:
            raise AppError(
                "File storage is temporarily unavailable. Please try again.", code="DEPENDENCY_UNAVAILABLE", status_code=503
            ) from exc
        return container

    def discard(self, d: Document) -> None:
        """Compensation when the database transaction fails after the file was stored: never leave an orphaned blob."""
        try:
            self.storage.delete(d.storage_key, container=d.storage_container or self.legacy_container)
        except Exception as exc:  # noqa: BLE001 - best effort; logged
            log.warning("could not remove orphaned file (%s)", type(exc).__name__)

    def _duplicate(self, owner: uuid.UUID, sha256: str, category: str, entity_id: uuid.UUID | None) -> Document | None:
        """BR-D-04: the same file for the same purpose while an earlier copy is pending or verified."""
        return self.s.scalar(
            select(Document).where(
                Document.owner_customer_id == owner,
                Document.sha256 == sha256,
                Document.category == category,
                Document.related_entity_id.is_(None) if entity_id is None else Document.related_entity_id == entity_id,
                Document.status.in_(("PENDING", "VERIFIED")),
            )
        )

    def _event(self, et: str, d: Document, actor: Principal | None, causation: EventEnvelope | None = None, **extra: Any) -> None:
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type=et,
            actor=actor,
            causation=causation,
            payload={
                "document_id": d.id,
                "customer_id": d.owner_customer_id,
                "category": d.category,
                "related_entity_type": d.related_entity_type,
                "related_entity_id": d.related_entity_id,
                **extra,
            },
        )

    def _check_related(self, actor: Principal, entity_type: str | None, entity_id: uuid.UUID | None) -> None:
        if entity_type is None:
            return
        if entity_type not in RELATED or entity_id is None:
            raise AppError("Invalid related entity", code="INVALID_RELATED_ENTITY", status_code=422)
        if entity_type == "CUSTOMER":
            if entity_id != actor.user_id:
                raise NotFoundError("Related record not found")
            return
        path = {
            "APPLICATION": ("policy", f"/internal/applications/{entity_id}/owner"),
            "POLICY": ("policy", f"/internal/policies/{entity_id}/owner"),
            "CLAIM": ("claims", f"/internal/claims/{entity_id}/owner"),
        }[entity_type]
        owner = self.clients[path[0]].get(path[1])
        if uuid.UUID(owner["customerId"]) != actor.user_id:
            raise NotFoundError("Related record not found")

    def upload(
        self,
        actor: Principal,
        filename: str,
        declared_type: str | None,
        data: bytes,
        category: str,
        entity_type: str | None,
        entity_id: uuid.UUID | None,
    ) -> Document:
        if not actor.is_customer:
            raise ForbiddenError("Only customers upload documents here")
        if category not in {"KYC", "MEDICAL", "APPLICATION", "CLAIM", "OTHER"}:
            raise AppError("Invalid category", code="INVALID_CATEGORY", status_code=422)
        if not data:
            raise AppError("File is empty", code="EMPTY_FILE", status_code=422)
        if len(data) > self.max_bytes:
            raise AppError(f"File exceeds {self.max_bytes // (1024 * 1024)} MB", code="FILE_TOO_LARGE", status_code=413)
        actual = sniff(data)
        if actual is None:
            raise AppError("Only PDF, PNG and JPEG files are accepted", code="UNSUPPORTED_FILE_TYPE", status_code=415)
        if declared_type and declared_type.split(";")[0].strip() not in (actual, "application/octet-stream"):
            raise AppError("File content does not match its declared type", code="FILE_TYPE_MISMATCH", status_code=415)
        self._check_related(actor, entity_type, entity_id)
        sha256 = hashlib.sha256(data).hexdigest()
        existing = self._duplicate(actor.user_id, sha256, category, entity_id)
        if existing is not None:
            raise AppError(
                "This file has already been uploaded for this purpose",
                code="DUPLICATE_DOCUMENT",
                status_code=409,
                details={"documentId": str(existing.id), "status": existing.status},
            )
        key = f"{actor.user_id}/{utcnow():%Y/%m}/{secrets.token_hex(16)}{EXT[actual]}"
        container = self._store(key, data, actual, category)
        d = Document(
            owner_customer_id=actor.user_id,
            category=category,
            related_entity_type=entity_type,
            related_entity_id=entity_id,
            original_filename=safe_name(filename),
            content_type=actual,
            size_bytes=len(data),
            sha256=sha256,
            storage_key=key,
            storage_container=container,
            status="PENDING",
            uploaded_by=str(actor.sub),
        )
        self.s.add(d)
        self.s.flush()
        self._event("DocumentUploaded", d, actor)
        return d

    def get(self, doc_id: uuid.UUID) -> Document:
        d = self.s.get(Document, doc_id)
        if d is None:
            raise NotFoundError("Document not found", code="DOCUMENT_NOT_FOUND")
        return d

    def get_for(self, p: Principal, doc_id: uuid.UUID) -> Document:
        d = self.get(doc_id)
        ensure_owner_or_perm(p, d.owner_customer_id, "documents:read")
        return d

    def review(self, actor: Principal, doc_id: uuid.UUID, approve: bool, reason: str | None) -> Document:
        d = self.get(doc_id)
        if d.status != "PENDING":
            raise AppError(f"Document is {d.status}", code="INVALID_STATE", status_code=409)
        d.status = "VERIFIED" if approve else "REJECTED"
        d.verified_by, d.verified_at, d.rejection_reason = actor.user_id, utcnow(), None if approve else reason
        self._event("DocumentVerified" if approve else "DocumentRejected", d, actor, reason=reason)
        return d

    def content(self, d: Document) -> bytes:
        try:
            return self.storage.get(d.storage_key, container=d.storage_container or self.legacy_container)
        except StorageNotFoundError as exc:
            raise AppError("Stored file is missing", code="FILE_MISSING", status_code=410) from exc
        except StorageError as exc:
            raise AppError(
                "File storage is temporarily unavailable. Please try again.", code="DEPENDENCY_UNAVAILABLE", status_code=503
            ) from exc

    # ---- signed short-lived download links (no bearer token needed by the browser)
    def _sign(self, payload: str) -> str:
        return hmac.new(self.key.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def make_link(self, d: Document, base_url: str, ttl: int) -> tuple[str, datetime]:
        if not self.key:
            raise AppError("DOWNLOAD_SIGNING_KEY is not configured", code="CONFIG", status_code=500)
        exp = int(time.time()) + ttl
        payload = base64.urlsafe_b64encode(json.dumps({"d": str(d.id), "e": exp}).encode()).decode().rstrip("=")
        return f"{base_url}/api/v1/documents/download/{payload}.{self._sign(payload)}", datetime.fromtimestamp(exp, UTC)

    def resolve_link(self, token: str) -> Document:
        try:
            payload, sig = token.rsplit(".", 1)
            if not hmac.compare_digest(self._sign(payload), sig):
                raise ValueError("bad signature")
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except (ValueError, json.JSONDecodeError) as exc:
            raise ForbiddenError("Invalid download link", code="INVALID_LINK") from exc
        if int(data["e"]) < time.time():
            raise ForbiddenError("This download link has expired", code="LINK_EXPIRED")
        return self.get(uuid.UUID(data["d"]))

    def search(
        self,
        p: Principal,
        customer_id: uuid.UUID | None,
        category: str | None,
        status: str | None,
        related_id: uuid.UUID | None,
        page: int,
        size: int,
    ) -> tuple[list[Document], int]:
        stmt = select(Document)
        if p.is_customer:
            stmt = stmt.where(Document.owner_customer_id == p.user_id)
        elif not p.has("documents:read"):
            raise ForbiddenError("You do not have permission for this action")
        elif customer_id:
            stmt = stmt.where(Document.owner_customer_id == customer_id)
        if category:
            stmt = stmt.where(Document.category == category)
        if status:
            stmt = stmt.where(Document.status.in_(status.split(",")))
        if related_id:
            stmt = stmt.where(Document.related_entity_id == related_id)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        return list(self.s.scalars(stmt.order_by(Document.created_at.desc()).offset((page - 1) * size).limit(size))), total

    def generate_policy_pdf(self, env: EventEnvelope) -> Document | None:
        p = env.payload
        name = f"policy-{p['policy_no']}-term-{p.get('term_no', 1)}.pdf"
        policy_id = uuid.UUID(p["policy_id"])
        if self.s.scalar(select(Document).where(Document.related_entity_id == policy_id, Document.original_filename == name)):
            return None
        data = policy_schedule_pdf(p)
        key = f"{p['customer_id']}/policies/{secrets.token_hex(16)}.pdf"
        container = self._store(key, data, "application/pdf", "POLICY")
        d = Document(
            owner_customer_id=uuid.UUID(p["customer_id"]),
            category="POLICY",
            related_entity_type="POLICY",
            related_entity_id=policy_id,
            original_filename=name,
            content_type="application/pdf",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            storage_key=key,
            storage_container=container,
            status="GENERATED",
            uploaded_by="system",
        )
        self.s.add(d)
        self.s.flush()
        self._event("PolicyDocumentGenerated", d, None, env, policy_id=policy_id, policy_no=p["policy_no"])
        return d

    def stats(self) -> dict[str, Any]:
        by = dict(self.s.execute(select(Document.status, func.count()).group_by(Document.status)).all())  # type: ignore[arg-type]
        return {"byStatus": by, "pendingVerification": by.get("PENDING", 0)}
