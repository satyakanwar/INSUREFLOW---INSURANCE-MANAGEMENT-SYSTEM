"""Runs queued KYC checks in the background (ADR-020).

Queue = kyc_checks rows in PENDING, picked with FOR UPDATE SKIP LOCKED; retries with backoff; a RUNNING check older than
KYC_AI_STALE_MINUTES is picked up again. No database transaction is held during downloads or model calls.
"""

import hashlib
import hmac
import logging
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from insureflow_common.db import Database, utcnow
from insureflow_common.docread import DocumentSource, OcrProvider, edited_hint, read_document
from insureflow_common.errors import AppError, DependencyUnavailableError, NotFoundError
from insureflow_common.llm.base import ChatModel

from ..models import Customer, KycCheck, KycFingerprint
from .checks import KycDoc, Profile, run_checks
from .extract import PROMPT_VERSION, clean_id, extract, last4
from .recommend import propose

log = logging.getLogger("customer.kyc_ai.worker")


class TransientError(Exception):
    """A dependency is down; retry later."""


@dataclass
class Job:
    check_id: uuid.UUID
    customer_id: uuid.UUID
    run_no: int
    attempts: int
    submitted_at: datetime | None


def enqueue(s: Session, c: Customer, trigger: str) -> KycCheck:
    """Queue a check of the customer's current submission; older queued checks are superseded."""
    s.execute(
        update(KycCheck)
        .where(KycCheck.customer_id == c.id, KycCheck.status == "PENDING")
        .values(status="SUPERSEDED", completed_at=utcnow())
    )
    run_no = (s.scalar(select(func.max(KycCheck.run_no)).where(KycCheck.customer_id == c.id)) or 0) + 1
    k = KycCheck(
        customer_id=c.id,
        run_no=run_no,
        trigger=trigger,
        submitted_at=c.kyc_submitted_at,
        status="PENDING",
        next_attempt_at=utcnow(),
        id_type=c.kyc_id_type,
    )
    s.add(k)
    s.flush()
    return k


def latest(s: Session, customer_id: uuid.UUID, completed_only: bool = False) -> KycCheck | None:
    stmt = select(KycCheck).where(KycCheck.customer_id == customer_id)
    if completed_only:
        stmt = stmt.where(KycCheck.status == "COMPLETED")
    return s.scalar(stmt.order_by(KycCheck.run_no.desc()).limit(1))


def _norm_name(name: str | None) -> str:
    return " ".join(sorted(t for t in re.split(r"[^a-z]+", (name or "").lower()) if len(t) > 1))


class KycChecker:
    def __init__(
        self, db: Database, settings: Any, source: DocumentSource | None, model: ChatModel | None, ocr: OcrProvider | None
    ) -> None:
        self.db, self.settings, self.source, self.model, self.ocr = db, settings, source, model, ocr
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- thread control ----
    def start(self) -> "KycChecker":
        self._thread = threading.Thread(target=self._loop, name="kyc-check", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:  # never let the worker thread die
                log.exception("KYC check loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.kyc_ai_poll_seconds)

    def run_until_idle(self, limit: int = 20) -> int:
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    # ---- one job ----
    def _claim_job(self) -> Job | None:
        now = utcnow()
        stale = now - timedelta(minutes=self.settings.kyc_ai_stale_minutes)
        stmt = (
            select(KycCheck)
            .where(
                or_(
                    (KycCheck.status == "PENDING") & or_(KycCheck.next_attempt_at.is_(None), KycCheck.next_attempt_at <= now),
                    (KycCheck.status == "RUNNING") & (KycCheck.started_at < stale),
                )
            )
            .order_by(KycCheck.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        with self.db.session() as s:
            k = s.scalar(stmt)
            if k is None:
                return None
            k.status, k.started_at, k.attempts = "RUNNING", now, k.attempts + 1
            job = Job(k.id, k.customer_id, k.run_no, k.attempts, k.submitted_at)
            s.commit()
            return job

    def run_once(self) -> bool:
        job = self._claim_job()
        if job is None:
            return False
        try:
            self._process(job)
        except TransientError as exc:
            self._retry_or_fail(job, str(exc))
        except Exception as exc:
            log.exception("KYC check %s failed", job.check_id)
            self._retry_or_fail(job, f"Unexpected error ({type(exc).__name__})", final=True)
        return True

    def _retry_or_fail(self, job: Job, message: str, final: bool = False) -> None:
        with self.db.session() as s:
            k = s.get(KycCheck, job.check_id, with_for_update=True)
            if k is None or k.status != "RUNNING":
                return
            if not final and job.attempts < self.settings.kyc_ai_max_attempts:
                k.status, k.next_attempt_at = "PENDING", utcnow() + timedelta(seconds=30 * 2 ** (job.attempts - 1))
            else:
                k.status, k.completed_at = "FAILED", utcnow()
            k.error_message = message[:500]
            s.commit()
        log.warning("KYC check %s: %s (attempt %s)", job.check_id, message, job.attempts)

    def _process(self, job: Job) -> None:
        with self.db.session() as s:
            c = s.get(Customer, job.customer_id)
            if c is None or c.kyc_id_type is None:
                return
            profile = Profile(c.full_name, c.date_of_birth, c.kyc_id_type, c.kyc_id_last4 or "")
            doc_ids, customer_id = list(c.kyc_document_ids), str(c.id)

        docs = [self._document(d, customer_id) for d in doc_ids]

        with self.db.session() as s:
            duplicates = self._fingerprints(s, job.customer_id, profile, docs)
            s.commit()
        outcome = run_checks(profile, docs, duplicates, min_ocr_confidence=self.settings.kyc_ai_min_ocr_confidence)
        summaries = [d.summary() for d in docs]
        proposal = propose(self.model, outcome, profile.id_type, summaries)
        for d in docs:  # drop the ID numbers from memory as soon as they are no longer needed
            if d.extracted:
                d.extracted.id_number = None

        with self.db.session() as s:
            k = s.get(KycCheck, job.check_id, with_for_update=True)
            c = s.get(Customer, job.customer_id, with_for_update=True)
            if k is None or c is None or k.status != "RUNNING":
                return
            if c.kyc_submitted_at != job.submitted_at:  # the customer re-submitted while we were checking
                k.status, k.completed_at = "SUPERSEDED", utcnow()
                s.commit()
                return
            k.status, k.completed_at, k.error_message = "COMPLETED", utcnow(), None
            k.mode, k.prompt_version = proposal.mode, PROMPT_VERSION
            k.model = self._model_label() if proposal.mode == "AI" else None
            k.documents, k.checks, k.risk_flags, k.reasons = summaries, outcome.checks, outcome.risk_flags, proposal.reasons
            k.recommendation, k.confidence, k.fast_track = proposal.recommendation, proposal.confidence, proposal.fast_track
            c.kyc_ai_recommendation, c.kyc_ai_confidence, c.kyc_ai_fast_track = k.recommendation, k.confidence, k.fast_track
            from ..service import CustomerService  # local import: service imports this module

            svc = CustomerService(s)
            if outcome.customer_issues and self._may_ask(c):
                message = (
                    "We could not complete your KYC check. Please fix the following and submit again:\n- "
                    + "\n- ".join(outcome.customer_issues[:6])
                )[:1500]
                k.customer_message = message
                c.kyc_status, c.kyc_resubmit_message = "RESUBMISSION_REQUIRED", message
                c.kyc_auto_resubmit_count += 1
                svc._event("KycResubmissionRequested", {"customer_id": c.id, "message": message}, None)
            svc._event(
                "KycCheckCompleted",
                {
                    "customer_id": c.id,
                    "run_no": k.run_no,
                    "recommendation": k.recommendation,
                    "confidence": k.confidence,
                    "fast_track": k.fast_track,
                },
                None,
            )
            s.commit()
        log.info(
            "KYC check run %s done: mode=%s recommendation=%s confidence=%s docs=%d",
            job.run_no,
            proposal.mode,
            proposal.recommendation,
            proposal.confidence,
            len(docs),
        )

    def _may_ask(self, c: Customer) -> bool:
        return (
            bool(self.settings.kyc_ai_auto_resubmit)
            and c.kyc_status == "PENDING"
            and c.kyc_auto_resubmit_count < self.settings.kyc_ai_max_auto_resubmits
        )

    def _model_label(self) -> str:
        deployment = getattr(self.settings, "foundry_model_deployment", "") or getattr(self.settings, "foundry_request_model", "")
        name = getattr(self.model, "name", "model")
        return f"{name}:{deployment}"[:80] if deployment else str(name)[:80]

    def _document(self, doc_id: str, customer_id: str) -> KycDoc:
        if self.source is None:
            return KycDoc(doc_id, "document", issue="FETCH_FAILED", issue_detail="Document service is not configured")
        try:
            meta = self.source.metadata(doc_id)
        except NotFoundError:
            return KycDoc(doc_id, "document", ignored="Document no longer exists")
        except DependencyUnavailableError as exc:
            raise TransientError("Document service unavailable") from exc
        except AppError as exc:
            return KycDoc(doc_id, "document", ignored=f"Document could not be accessed ({exc.code})")
        d = KycDoc(doc_id, meta.filename, meta.category, sha256=meta.sha256)
        if meta.owner_customer_id != customer_id:
            d.ignored = "Uploaded by another customer"
        elif meta.category != "KYC":
            d.ignored = f"Uploaded as {meta.category}, not as a KYC document"
        elif meta.status == "REJECTED":
            d.ignored = "Rejected by staff in document review"
        if d.ignored:
            return d
        max_bytes = self.settings.kyc_ai_max_document_mb * 1024 * 1024
        if meta.size_bytes > max_bytes:
            d.issue, d.issue_detail = "TOO_LARGE", f"Larger than {self.settings.kyc_ai_max_document_mb} MB"
            return d
        try:
            data = self.source.content(doc_id)
        except DependencyUnavailableError as exc:
            raise TransientError("Document service unavailable") from exc
        except AppError:
            d.issue, d.issue_detail = "FETCH_FAILED", "The file could not be downloaded"
            return d
        d.sha256 = d.sha256 or hashlib.sha256(data).hexdigest()
        read = read_document(data, self.ocr, max_bytes=max_bytes, max_pages=self.settings.kyc_ai_max_pages)
        d.read_method, d.issue, d.issue_detail, d.pages = read.method, read.issue, read.issue_detail, len(read.pages)
        d.ocr_confidence, d.edited_hint = read.ocr_confidence, edited_hint(read.pdf_info)
        if not read.readable:
            return d
        text = "\n\n".join(f"[page {n}]\n{t}" for n, t in read.pages)[: self.settings.kyc_ai_max_chars_per_document]
        d.extracted, d.extract_method = extract(self.model, text, meta.filename)
        return d

    def _hmac(self, kind: str, value: str) -> str:
        return hmac.new(self.settings.fingerprint_key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()

    def _fingerprints(self, s: Session, customer_id: uuid.UUID, profile: Profile, docs: list[KycDoc]) -> dict[str, list[str]]:
        """Record this customer's fingerprints and return other customers that share them (as opaque ids)."""
        prints: set[tuple[str, str]] = set()
        for d in docs:
            if d.ignored:
                continue
            if d.sha256:
                prints.add(("FILE", self._hmac("FILE", d.sha256)))
            e = d.extracted
            if e and e.doc_type == profile.id_type:
                number = clean_id(e.id_number)
                if number and "X" not in number and len(number) >= 6:
                    prints.add(("ID_NUMBER", self._hmac(f"ID_NUMBER:{e.doc_type}", number)))
                dob = e.date_of_birth or profile.date_of_birth
                l4 = last4(e.id_number) or profile.id_last4.upper()
                if e.name and dob and l4:
                    prints.add(("IDENTITY", self._hmac(f"IDENTITY:{e.doc_type}", f"{_norm_name(e.name)}|{dob}|{l4}")))
        found: dict[str, list[str]] = {}
        for kind, value in prints:
            others = s.scalars(
                select(KycFingerprint.customer_id).where(
                    KycFingerprint.kind == kind, KycFingerprint.value == value, KycFingerprint.customer_id != customer_id
                )
            )
            ids = sorted({str(o) for o in others})
            if ids:
                found.setdefault(kind, []).extend(ids)
            exists = s.scalar(
                select(KycFingerprint.id).where(
                    KycFingerprint.customer_id == customer_id, KycFingerprint.kind == kind, KycFingerprint.value == value
                )
            )
            if exists is None:
                s.add(KycFingerprint(customer_id=customer_id, kind=kind, value=value))
        return found
