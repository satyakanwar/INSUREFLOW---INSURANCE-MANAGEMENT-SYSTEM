"""Knowledge-document management (staff with knowledge:manage) and the background ingestion worker (ADR-017).

State machine (BR-KB-06):
    upload / new file / metadata edit / reindex  ->  PENDING
    worker claims                                ->  PROCESSING
    success                                      ->  INDEXED   (indexed_revision = revision)
    permanent error, or retries exhausted        ->  FAILED    (previous indexed revision, if any, stays live)
    delete                                       ->  DELETING  -> row removed once index + blobs are cleaned up

API requests never do the slow work: they store the file, write the row and an outbox event in one transaction, and return
202. The worker polls assistant_db (SELECT ... FOR UPDATE SKIP LOCKED on PostgreSQL), so several instances can run safely and
a crash mid-way is retried after INGESTION_STALE_MINUTES.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from insureflow_common.db import Database, utcnow
from insureflow_common.errors import AppError, ConflictError, NotFoundError
from insureflow_common.events import record_event
from insureflow_common.security import STAFF_ROLES, Principal

from .blobstore import BlobStore, BlobStoreError
from .chunking import chunk_pages
from .config import Settings
from .db import OutboxEvent
from .docx_extract import DOCX_CONTENT_TYPE, extract_docx_pages, looks_like_docx
from .embeddings import EmbeddingError
from .models import ChatConversation, KnowledgeChunk, KnowledgeDocument
from .ocr import OcrProvider
from .pdf_extract import ExtractionError, NoTextLayerError, extract_pages, looks_like_pdf
from .search_index import ChunkRecord, SearchBackend, SearchBackendError

log = logging.getLogger("assistant.knowledge")

PRODUCER = "assistant-service"
_PLAN_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,39}$")
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]+")


class InvalidFileError(AppError):
    status_code = 400
    code = "INVALID_FILE"


def clean_filename(name: str | None) -> str:
    base = (name or "document.pdf").replace("\\", "/").rsplit("/", 1)[-1]
    base = _UNSAFE_NAME.sub("_", base).strip(" .") or "document.pdf"
    return base[:255]


def clean_plan_code(code: str | None) -> str | None:
    if code is None or not code.strip():
        return None
    code = code.strip().upper()
    if not _PLAN_CODE.match(code):
        raise AppError("Plan code may contain only letters, digits, '-' and '_' (max 40)", code="VALIDATION_FAILED", status_code=422)
    return code


def clean_roles(roles: Sequence[str] | None, audience: str) -> list[str] | None:
    """BR-KB-13: optional staff-role restriction, only for STAFF documents."""
    if not roles:
        return None
    cleaned = sorted({r.strip().upper() for r in roles if r and r.strip()})
    unknown = [r for r in cleaned if r not in STAFF_ROLES]
    if unknown:
        raise AppError(
            f"Unknown staff role(s): {', '.join(unknown)}",
            code="VALIDATION_FAILED",
            status_code=422,
            details={"allowed": sorted(STAFF_ROLES)},
        )
    if audience != "STAFF":
        raise AppError("Allowed roles can only be set on STAFF documents", code="VALIDATION_FAILED", status_code=422)
    return cleaned or None


def _event_payload(doc: KnowledgeDocument, **extra: Any) -> dict[str, Any]:
    """Metadata only (non-negotiable 5): never document text, chat content or blob locations."""
    return {
        "document_id": str(doc.id),
        "title": doc.title,
        "document_type": doc.document_type,
        "audience": doc.audience,
        "plan_code": doc.plan_code,
        "version": doc.version,
        "status": doc.status,
        **extra,
    }


class KnowledgeDocumentService:
    def __init__(self, session: Session, blobs: BlobStore, settings: Settings) -> None:
        self.s = session
        self.blobs = blobs
        self.settings = settings

    # ---- queries ----
    def get(self, document_id: uuid.UUID) -> KnowledgeDocument:
        doc = self.s.get(KnowledgeDocument, document_id)
        if doc is None:
            raise NotFoundError("Document not found")
        return doc

    def list(
        self,
        *,
        status: str | None,
        audience: str | None,
        document_type: str | None,
        q: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[KnowledgeDocument], int]:
        stmt = select(KnowledgeDocument)
        if status:
            stmt = stmt.where(KnowledgeDocument.status == status)
        if audience:
            stmt = stmt.where(KnowledgeDocument.audience == audience)
        if document_type:
            stmt = stmt.where(KnowledgeDocument.document_type == document_type)
        if q:
            like = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(KnowledgeDocument.title).like(like),
                    func.lower(KnowledgeDocument.filename).like(like),
                    func.lower(func.coalesce(KnowledgeDocument.plan_code, "")).like(like),
                )
            )
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        items = self.s.scalars(stmt.order_by(KnowledgeDocument.created_at.desc()).offset(offset).limit(limit)).all()
        return list(items), int(total)

    # ---- commands ----
    def _validate_file(self, data: bytes) -> tuple[str, str]:
        """(sha256, content type). PDF or Word .docx, detected by content, never by extension or declared Content-Type."""
        if not data:
            raise InvalidFileError("The file is empty")
        max_bytes = self.settings.knowledge_max_upload_mb * 1024 * 1024
        if len(data) > max_bytes:
            raise InvalidFileError(f"The file is larger than {self.settings.knowledge_max_upload_mb} MB")
        if looks_like_pdf(data):
            content_type = "application/pdf"
        elif looks_like_docx(data):
            content_type = DOCX_CONTENT_TYPE
        else:
            raise InvalidFileError("Only PDF and Word (.docx) files are accepted")
        return hashlib.sha256(data).hexdigest(), content_type

    def _ensure_not_duplicate(self, sha256: str, except_id: uuid.UUID | None = None) -> None:
        stmt = select(KnowledgeDocument.id).where(KnowledgeDocument.sha256 == sha256, KnowledgeDocument.status != "DELETING")
        if except_id:
            stmt = stmt.where(KnowledgeDocument.id != except_id)
        existing = self.s.scalar(stmt)
        if existing:
            raise ConflictError("This file has already been uploaded", code="DUPLICATE_DOCUMENT", details={"documentId": str(existing)})

    @staticmethod
    def _blob_name(doc_id: uuid.UUID, version: int, sha256: str, content_type: str = "application/pdf") -> str:
        ext = ".docx" if content_type == DOCX_CONTENT_TYPE else ".pdf"
        return f"{doc_id}/v{version}-{sha256[:16]}{ext}"

    def _commit_or_compensate(self, new_blob: str, sha256: str) -> None:
        try:
            self.s.commit()
        except IntegrityError as exc:  # a concurrent upload of the same file won the unique index
            self.s.rollback()
            self.blobs.delete(new_blob)
            self._ensure_not_duplicate(sha256)
            raise ConflictError("This file has already been uploaded", code="DUPLICATE_DOCUMENT") from exc
        except Exception:
            self.s.rollback()
            self.blobs.delete(new_blob)  # no orphaned blob when the row could not be written
            raise

    def upload(
        self,
        actor: Principal,
        *,
        data: bytes,
        filename: str | None,
        document_type: str,
        audience: str,
        plan_code: str | None,
        title: str | None,
        allowed_roles: Sequence[str] | None = None,
    ) -> KnowledgeDocument:
        sha256, content_type = self._validate_file(data)
        roles = clean_roles(allowed_roles, audience)
        self._ensure_not_duplicate(sha256)
        name = clean_filename(filename)
        doc = KnowledgeDocument(
            id=uuid.uuid4(),
            title=(title or "").strip()[:200] or name.rsplit(".", 1)[0][:200],
            filename=name,
            document_type=document_type,
            audience=audience,
            plan_code=clean_plan_code(plan_code),
            allowed_roles=roles,
            content_type=content_type,
            version=1,
            revision=1,
            status="PENDING",
            sha256=sha256,
            size_bytes=len(data),
            blob_name="",
            uploaded_by=actor.user_id,
        )
        doc.blob_name = self._blob_name(doc.id, 1, sha256, content_type)
        try:
            self.blobs.put(doc.blob_name, data, content_type)
        except BlobStoreError as exc:
            raise AppError(str(exc), code="DEPENDENCY_UNAVAILABLE", status_code=503) from exc
        self.s.add(doc)
        record_event(
            self.s, OutboxEvent, producer=PRODUCER, event_type="KnowledgeDocumentUploaded", payload=_event_payload(doc), actor=actor
        )
        self._commit_or_compensate(doc.blob_name, sha256)
        log.info("knowledge document uploaded: id=%s size=%d", doc.id, doc.size_bytes)
        return doc

    def _requeue(self, doc: KnowledgeDocument, actor: Principal) -> None:
        doc.revision += 1
        doc.status = "PENDING"
        doc.attempts = 0
        doc.error_message = None
        doc.next_attempt_at = None
        doc.processing_started_at = None
        doc.updated_by = actor.user_id
        doc.updated_at = utcnow()

    def _editable(self, document_id: uuid.UUID) -> KnowledgeDocument:
        doc = self.s.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document_id).with_for_update())
        if doc is None:
            raise NotFoundError("Document not found")
        if doc.status == "DELETING":
            raise ConflictError("The document is being deleted", code="INVALID_STATE")
        return doc

    def update_metadata(self, actor: Principal, document_id: uuid.UUID, changes: dict[str, Any]) -> KnowledgeDocument:
        doc = self._editable(document_id)
        changed = []
        if "allowed_roles" in changes or "audience" in changes:
            audience = changes.get("audience", doc.audience)
            roles = changes.get("allowed_roles", doc.allowed_roles)
            if audience != "STAFF" and "allowed_roles" not in changes:
                roles = None  # widening a STAFF document to CUSTOMER/ALL drops its staff-role restriction
            roles = clean_roles(roles, audience)
            if (doc.allowed_roles or None) != roles:
                doc.allowed_roles = roles
                changed.append("allowed_roles")
        for field in ("title", "document_type", "audience", "plan_code"):
            if field not in changes:
                continue
            value = changes[field]
            if field == "plan_code":
                value = clean_plan_code(value)
            elif field == "title":
                value = (value or "").strip()[:200] or doc.title
            if getattr(doc, field) != value:
                setattr(doc, field, value)
                changed.append(field)
        if not changed:
            return doc
        # Audience narrowing takes effect at once: retrieval re-checks the database (rag.authorise_hits). The re-index then
        # rewrites the metadata stored in the search index.
        self._requeue(doc, actor)
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type="KnowledgeDocumentUpdated",
            payload=_event_payload(doc, change="metadata", fields=changed),
            actor=actor,
        )
        self.s.commit()
        return doc

    def replace_file(self, actor: Principal, document_id: uuid.UUID, *, data: bytes, filename: str | None) -> KnowledgeDocument:
        sha256, content_type = self._validate_file(data)
        doc = self._editable(document_id)
        if doc.sha256 == sha256:
            raise ConflictError(
                "The new file is identical to the current version", code="DUPLICATE_DOCUMENT", details={"documentId": str(doc.id)}
            )
        self._ensure_not_duplicate(sha256, except_id=doc.id)
        new_blob = self._blob_name(doc.id, doc.version + 1, sha256, content_type)
        try:
            self.blobs.put(new_blob, data, content_type)
        except BlobStoreError as exc:
            raise AppError(str(exc), code="DEPENDENCY_UNAVAILABLE", status_code=503) from exc
        if doc.previous_blob_name:
            # A replacement that never got indexed: its blob is superseded now; keep the last INDEXED one for clean-up.
            superseded = doc.blob_name
        else:
            superseded = None
            doc.previous_blob_name = doc.blob_name
        doc.blob_name = new_blob
        doc.version += 1
        doc.sha256 = sha256
        doc.content_type = content_type
        doc.size_bytes = len(data)
        doc.filename = clean_filename(filename) if filename else doc.filename
        doc.page_count = None
        self._requeue(doc, actor)
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type="KnowledgeDocumentUpdated",
            payload=_event_payload(doc, change="file"),
            actor=actor,
        )
        self._commit_or_compensate(new_blob, sha256)
        if superseded:
            self._safe_blob_delete(superseded)
        return doc

    def reindex(self, actor: Principal, document_id: uuid.UUID) -> KnowledgeDocument:
        doc = self._editable(document_id)
        self._requeue(doc, actor)
        record_event(
            self.s,
            OutboxEvent,
            producer=PRODUCER,
            event_type="KnowledgeDocumentUpdated",
            payload=_event_payload(doc, change="reindex"),
            actor=actor,
        )
        self.s.commit()
        return doc

    def reindex_all(self, actor: Principal | None) -> int:
        """Queue every live document (used after changing the embedding model / index). Answers keep using the current
        indexed revision of each document until its new revision is indexed."""
        docs = self.s.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.status != "DELETING").with_for_update(skip_locked=True)
        ).all()
        for doc in docs:
            doc.revision += 1
            doc.status = "PENDING"
            doc.attempts = 0
            doc.error_message = None
            doc.next_attempt_at = None
            doc.processing_started_at = None
            doc.updated_at = utcnow()
            if actor is not None:
                doc.updated_by = actor.user_id
            record_event(
                self.s,
                OutboxEvent,
                producer=PRODUCER,
                event_type="KnowledgeDocumentUpdated",
                payload=_event_payload(doc, change="reindex"),
                actor=actor,
            )
        self.s.commit()
        log.info("re-index queued for %d documents", len(docs))
        return len(docs)

    def delete(self, actor: Principal, document_id: uuid.UUID) -> KnowledgeDocument:
        doc = self.s.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document_id).with_for_update())
        if doc is None:
            raise NotFoundError("Document not found")
        if doc.status != "DELETING":
            # Retrieval stops serving it immediately (status filter); the worker removes index entries, blobs and the row.
            doc.status = "DELETING"
            doc.revision += 1
            doc.next_attempt_at = None
            doc.processing_started_at = None
            doc.updated_by = actor.user_id
            doc.updated_at = utcnow()
            record_event(
                self.s, OutboxEvent, producer=PRODUCER, event_type="KnowledgeDocumentDeleted", payload=_event_payload(doc), actor=actor
            )
            self.s.commit()
        return doc

    def _safe_blob_delete(self, key: str) -> None:
        try:
            self.blobs.delete(key)
        except Exception as exc:  # noqa: BLE001 - best-effort clean-up; the blob is removed with the document later
            log.warning("Could not delete superseded blob (%s); it will be removed with the document", type(exc).__name__)


# ------------------------------------------------------------------------------------------------------------------------
# Ingestion worker
# ------------------------------------------------------------------------------------------------------------------------

TRANSIENT = (BlobStoreError, SearchBackendError)  # retried with backoff
PERMANENT = (ExtractionError,)  # the file itself is the problem: FAILED at once


@dataclass(frozen=True)
class Claim:
    id: uuid.UUID
    action: str  # index | delete
    revision: int
    version: int
    blob_name: str
    previous_blob_name: str | None
    title: str
    document_type: str
    audience: str
    plan_code: str | None
    attempts: int


class IngestionWorker:
    def __init__(
        self,
        db: Database,
        blobs: BlobStore,
        search: SearchBackend,
        settings: Settings,
        ocr: OcrProvider | None = None,
    ) -> None:
        self.db = db
        self.blobs = blobs
        self.search = search
        self.settings = settings
        self.ocr = ocr
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_purge = 0.0

    # ---- thread control (same interface as the outbox relay: start/stop) ----
    def start(self) -> IngestionWorker:
        self._thread = threading.Thread(target=self._loop, name="knowledge-ingestion", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _loop(self) -> None:
        import time

        try:
            self.search.ensure_ready()
        except SearchBackendError as exc:
            log.error("Search index not ready: %s", exc)
        while not self._stop.is_set():
            try:
                worked = self.run_once()
                if time.monotonic() - self._last_purge > 3600:
                    self._last_purge = time.monotonic()
                    self.purge_old_conversations()
            except Exception:  # never let the worker thread die
                log.exception("Ingestion loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.ingestion_poll_seconds)

    # ---- one unit of work ----
    def _claim(self) -> Claim | None:
        now = utcnow()
        stale = now - timedelta(minutes=self.settings.ingestion_stale_minutes)
        due = or_(KnowledgeDocument.next_attempt_at.is_(None), KnowledgeDocument.next_attempt_at <= now)
        not_running = or_(KnowledgeDocument.processing_started_at.is_(None), KnowledgeDocument.processing_started_at < stale)
        stmt = (
            select(KnowledgeDocument)
            .where(
                or_(
                    (KnowledgeDocument.status == "PENDING") & due,
                    (KnowledgeDocument.status == "PROCESSING") & (KnowledgeDocument.processing_started_at < stale),
                    (KnowledgeDocument.status == "DELETING") & due & not_running,
                )
            )
            .order_by(KnowledgeDocument.updated_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        with self.db.session() as s:
            doc = s.scalar(stmt)
            if doc is None:
                return None
            action = "delete" if doc.status == "DELETING" else "index"
            if action == "index":
                doc.status = "PROCESSING"
                doc.attempts += 1
            doc.processing_started_at = now
            claim = Claim(
                doc.id,
                action,
                doc.revision,
                doc.version,
                doc.blob_name,
                doc.previous_blob_name,
                doc.title,
                doc.document_type,
                doc.audience,
                doc.plan_code,
                doc.attempts,
            )
            s.commit()
            return claim

    def run_once(self) -> bool:
        """Process at most one document. Returns True if something was processed."""
        claim = self._claim()
        if claim is None:
            return False
        if claim.action == "delete":
            self._delete(claim)
        else:
            self._index(claim)
        return True

    def run_until_idle(self, limit: int = 100) -> int:
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    def _extract(self, data: bytes) -> list[Any]:
        if looks_like_docx(data):
            return extract_docx_pages(data, self.settings.knowledge_max_pages)
        try:
            return extract_pages(data, self.settings.knowledge_max_pages)
        except NoTextLayerError:
            if self.ocr is None:
                raise
            log.info("No text layer; running OCR (%s)", self.ocr.name)
            return self.ocr.extract_pages(data)

    def _index(self, c: Claim) -> None:
        sid = str(c.id)
        try:
            data = self.blobs.get(c.blob_name)
            pages = self._extract(data)
            chunks = chunk_pages(pages, self.settings.chunk_size_chars, self.settings.chunk_overlap_chars)
            if not chunks:
                raise ExtractionError("No text could be indexed from this document")
            records = [
                ChunkRecord(
                    f"{sid}_r{c.revision}_{ch.index:04d}",
                    sid,
                    c.revision,
                    ch.index,
                    ch.page,
                    ch.text,
                    c.title,
                    c.document_type,
                    c.audience,
                    c.plan_code,
                )
                for ch in chunks
            ]
            self.search.index(records)
        except PERMANENT as exc:
            self._fail(c, str(exc), permanent=True)
            return
        except (*TRANSIENT, EmbeddingError) as exc:
            self._fail(c, str(exc), permanent=isinstance(exc, EmbeddingError) and "dimensions" in str(exc))
            return
        except Exception as exc:
            log.exception("Unexpected ingestion error for %s", sid)
            self._fail(c, f"Unexpected error while indexing ({type(exc).__name__})", permanent=False)
            return

        superseded_blob = None
        with self.db.session() as s:
            doc = s.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == c.id).with_for_update())
            if doc is None or doc.status != "PROCESSING" or doc.revision != c.revision:
                # Changed or deleted while we worked: this result is obsolete. Drop what we just indexed.
                s.rollback()
                self._drop_revision(sid, c.revision)
                log.info("Discarded obsolete indexing result for %s (revision %d)", sid, c.revision)
                return
            s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == c.id))
            s.add_all(
                KnowledgeChunk(id=r.id, document_id=c.id, revision=r.revision, chunk_index=r.chunk_index, page=r.page, content=r.content)
                for r in records
            )
            doc.status = "INDEXED"
            doc.indexed_revision = c.revision
            doc.indexed_at = utcnow()
            doc.page_count = len(pages)
            doc.chunk_count = len(records)
            doc.embedding_model = self.search.model_id
            doc.error_message = None
            doc.next_attempt_at = None
            doc.processing_started_at = None
            superseded_blob, doc.previous_blob_name = doc.previous_blob_name, None
            record_event(
                s,
                OutboxEvent,
                producer=PRODUCER,
                event_type="KnowledgeDocumentIndexed",
                payload=_event_payload(doc, chunk_count=len(records), page_count=len(pages), embedding_model=doc.embedding_model),
            )
            s.commit()
        log.info("knowledge document indexed: id=%s revision=%d chunks=%d pages=%d", sid, c.revision, len(records), len(pages))
        # Best-effort clean-up of older revisions and the replaced file; leftovers are removed by the next re-index/delete.
        try:
            self.search.delete_document(sid, keep_revision=c.revision)
        except SearchBackendError as exc:
            log.warning("Could not remove old index entries for %s: %s", sid, exc)
        if superseded_blob:
            try:
                self.blobs.delete(superseded_blob)
            except BlobStoreError as exc:
                log.warning("Could not delete replaced file for %s: %s", sid, exc)

    def _drop_revision(self, sid: str, revision: int) -> None:
        try:
            self.search.delete_document(sid, only_revision=revision)
        except SearchBackendError as exc:
            log.warning("Could not remove index entries of revision %d for %s: %s", revision, sid, exc)

    def _fail(self, c: Claim, message: str, *, permanent: bool) -> None:
        sid = str(c.id)
        self._drop_revision(sid, c.revision)  # no half-indexed revision is left in the index
        with self.db.session() as s:
            doc = s.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == c.id).with_for_update())
            if doc is None or doc.status != "PROCESSING" or doc.revision != c.revision:
                return
            doc.error_message = message[:1000]
            doc.processing_started_at = None
            if permanent or doc.attempts >= self.settings.ingestion_max_attempts:
                doc.status = "FAILED"
                doc.next_attempt_at = None
                record_event(
                    s,
                    OutboxEvent,
                    producer=PRODUCER,
                    event_type="KnowledgeDocumentIndexingFailed",
                    payload=_event_payload(doc, reason=message[:200]),
                )
                log.warning("knowledge document FAILED: id=%s attempts=%d reason=%s", sid, doc.attempts, message)
            else:
                doc.status = "PENDING"
                doc.next_attempt_at = utcnow() + timedelta(seconds=30 * (2 ** (doc.attempts - 1)))
                log.warning("knowledge document will retry: id=%s attempts=%d reason=%s", sid, doc.attempts, message)
            s.commit()

    def _delete(self, c: Claim) -> None:
        sid = str(c.id)
        try:
            self.search.delete_document(sid)
            for key in {c.blob_name, c.previous_blob_name} - {None, ""}:
                self.blobs.delete(key)  # type: ignore[arg-type]
        except TRANSIENT as exc:
            with self.db.session() as s:
                doc = s.get(KnowledgeDocument, c.id)
                if doc is not None:
                    doc.processing_started_at = None
                    doc.error_message = f"Clean-up will be retried: {exc}"[:1000]
                    doc.next_attempt_at = utcnow() + timedelta(minutes=1)
                    s.commit()
            log.warning("Deletion of %s will be retried: %s", sid, exc)
            return
        with self.db.session() as s:
            doc = s.get(KnowledgeDocument, c.id)
            if doc is not None:
                # explicit, not left to ON DELETE CASCADE, so no chunk text can outlive its document on any database
                s.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == c.id))
                s.delete(doc)
                s.commit()
        log.info("knowledge document deleted: id=%s", sid)

    def purge_old_conversations(self) -> int:
        """Delete conversations untouched for CONVERSATION_RETENTION_DAYS (BR-KB-09)."""
        cutoff = utcnow() - timedelta(days=self.settings.conversation_retention_days)
        with self.db.session() as s:
            ids = s.scalars(select(ChatConversation.id).where(ChatConversation.updated_at < cutoff)).all()
            for cid in ids:
                conv = s.get(ChatConversation, cid)
                if conv is not None:
                    s.delete(conv)
            s.commit()
        if ids:
            log.info("Purged %d conversations older than %d days", len(ids), self.settings.conversation_retention_days)
        return len(ids)
