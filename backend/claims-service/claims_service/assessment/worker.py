"""Runs queued claim assessments in the background (ADR-019).

Queue = claim_assessments rows in PENDING. One job at a time per worker, picked with FOR UPDATE SKIP LOCKED so several
claims-service instances can share the queue. No database transaction is held open during document downloads or model
calls. A RUNNING job older than CLAIM_AI_STALE_MINUTES (crashed worker) is picked up again.
"""

import hashlib
import logging
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from insureflow_common.db import Database, utcnow
from insureflow_common.errors import AppError, DependencyUnavailableError, NotFoundError
from insureflow_common.llm.base import ChatModel

from ..models import Claim, ClaimAssessment, ClaimDocumentFingerprint, ClaimInfoRequest
from .checklist import checklist_for
from .checks import ClaimFacts, DocResult, run_checks
from .extract import PROMPT_VERSION, extract
from .reading import DocumentSource, OcrProvider, read_document
from .recommend import propose

log = logging.getLogger("claims.assessment.worker")
USABLE_CATEGORIES = ("CLAIM", "MEDICAL")
MAX_AUTO_REQUESTS = 2


class TransientError(Exception):
    """A dependency is down; retry later."""


@dataclass
class Job:
    assessment_id: uuid.UUID
    claim_id: uuid.UUID
    run_no: int
    attempts: int


def enqueue(s: Session, claim: Claim, trigger: str) -> ClaimAssessment:
    """Queue a new run for the claim; older queued runs are superseded (only the latest documents matter)."""
    s.execute(
        update(ClaimAssessment)
        .where(ClaimAssessment.claim_id == claim.id, ClaimAssessment.status == "PENDING")
        .values(status="SUPERSEDED", completed_at=utcnow())
    )
    run_no = (s.scalar(select(func.max(ClaimAssessment.run_no)).where(ClaimAssessment.claim_id == claim.id)) or 0) + 1
    a = ClaimAssessment(claim_id=claim.id, run_no=run_no, trigger=trigger, status="PENDING", next_attempt_at=utcnow())
    s.add(a)
    s.flush()
    return a


def latest(s: Session, claim_id: uuid.UUID, completed_only: bool = False) -> ClaimAssessment | None:
    stmt = select(ClaimAssessment).where(ClaimAssessment.claim_id == claim_id)
    if completed_only:
        stmt = stmt.where(ClaimAssessment.status == "COMPLETED")
    return s.scalar(stmt.order_by(ClaimAssessment.run_no.desc()).limit(1))


def bill_key(hospital: str | None, bill_no: str | None) -> str | None:
    if not bill_no:
        return None
    h = re.sub(r"[^a-z0-9]", "", (hospital or "").lower())[:80]
    b = re.sub(r"[^a-z0-9]", "", bill_no.lower())
    return f"{h}|{b}"[:200] if len(b) >= 3 else None


class ClaimAssessor:
    def __init__(
        self,
        db: Database,
        settings: Any,
        source: DocumentSource | None,
        policy: Any,
        product: Any | None,
        model: ChatModel | None,
        ocr: OcrProvider | None,
    ) -> None:
        self.db, self.settings, self.source, self.policy, self.product = db, settings, source, policy, product
        self.model, self.ocr = model, ocr
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- thread control ----
    def start(self) -> "ClaimAssessor":
        self._thread = threading.Thread(target=self._loop, name="claim-assessment", daemon=True)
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
                log.exception("Claim assessment loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.claim_ai_poll_seconds)

    def run_until_idle(self, limit: int = 20) -> int:
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    # ---- one job ----
    def _claim_job(self) -> Job | None:
        now = utcnow()
        stale = now - timedelta(minutes=self.settings.claim_ai_stale_minutes)
        stmt = (
            select(ClaimAssessment)
            .where(
                or_(
                    (ClaimAssessment.status == "PENDING")
                    & or_(ClaimAssessment.next_attempt_at.is_(None), ClaimAssessment.next_attempt_at <= now),
                    (ClaimAssessment.status == "RUNNING") & (ClaimAssessment.started_at < stale),
                )
            )
            .order_by(ClaimAssessment.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        with self.db.session() as s:
            a = s.scalar(stmt)
            if a is None:
                return None
            a.status, a.started_at, a.attempts = "RUNNING", now, a.attempts + 1
            job = Job(a.id, a.claim_id, a.run_no, a.attempts)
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
        except Exception as exc:  # unexpected: record and move on; the officer can re-run
            log.exception("Claim assessment %s failed", job.assessment_id)
            self._retry_or_fail(job, f"Unexpected error ({type(exc).__name__})", final=True)
        return True

    def _retry_or_fail(self, job: Job, message: str, final: bool = False) -> None:
        with self.db.session() as s:
            a = s.get(ClaimAssessment, job.assessment_id, with_for_update=True)
            if a is None or a.status != "RUNNING":
                return
            if not final and job.attempts < self.settings.claim_ai_max_attempts:
                a.status, a.next_attempt_at = "PENDING", utcnow() + timedelta(seconds=30 * 2 ** (job.attempts - 1))
            else:
                a.status, a.completed_at = "FAILED", utcnow()
            a.error_message = message[:500]
            s.commit()
        log.warning("Claim assessment %s: %s (attempt %s)", job.assessment_id, message, job.attempts)

    def _process(self, job: Job) -> None:
        with self.db.session() as s:
            c = s.get(Claim, job.claim_id)
            if c is None:
                return
            facts = ClaimFacts(
                c.claim_type,
                c.incident_date,
                c.admission_date,
                c.discharge_date,
                Decimal(c.claimed_amount),
                c.member_name,
                c.hospital_name,
                c.diagnosis_summary,
            )
            customer_id, policy_id, member_id, doc_ids = str(c.customer_id), c.policy_id, c.member_id, list(c.document_ids)
            for r in c.info_requests:
                doc_ids += [d for d in r.document_ids if d not in doc_ids]

        # 1. policy + plan (outside any transaction)
        try:
            elig = self.policy.get(
                f"/internal/policies/{policy_id}/eligibility", params={"memberId": member_id, "incidentDate": str(facts.incident_date)}
            )
        except DependencyUnavailableError as exc:
            raise TransientError("Policy service unavailable") from exc
        plan = None
        if self.product is not None and elig.get("planId"):
            try:
                plan = self.product.get(f"/api/v1/plans/{elig['planId']}")
            except (DependencyUnavailableError, NotFoundError, AppError):
                log.warning("Plan terms unavailable for claim assessment; using standard waiting periods")

        # 2. documents: fetch, read, extract
        docs = [self._document(d, customer_id) for d in doc_ids]

        # 3. duplicates (short transaction) and checks
        with self.db.session() as s:
            self._fingerprints(s, job.claim_id, docs)
            s.commit()
        outcome = run_checks(facts, elig, plan, docs)
        summaries = [d.summary() for d in docs]
        proposal = propose(self.model, facts, outcome, summaries)

        # 4. save, and ask the customer for missing documents when nobody is handling the claim yet
        with self.db.session() as s:
            a = s.get(ClaimAssessment, job.assessment_id, with_for_update=True)
            c = s.get(Claim, job.claim_id, with_for_update=True)
            if a is None or c is None or a.status != "RUNNING":
                return  # superseded while running
            a.status, a.completed_at, a.error_message = "COMPLETED", utcnow(), None
            a.mode, a.model, a.prompt_version = proposal.mode, self._model_label() if proposal.mode == "AI" else None, PROMPT_VERSION
            a.documents, a.checks, a.deductions, a.risk_flags = summaries, outcome.checks, outcome.deductions, outcome.risk_flags
            a.facts = {**outcome.facts, "planTermsAvailable": plan is not None}
            a.checklist = {**checklist_for(facts.claim_type), "missing": outcome.missing}
            a.recommendation, a.recommended_amount, a.confidence = proposal.recommendation, proposal.amount, proposal.confidence
            a.reasons = proposal.reasons
            if outcome.customer_issues and self._may_ask_customer(s, c):
                a.customer_request = self._ask_customer(s, c, outcome.customer_issues)
            from ..service import ClaimsService  # local import: service imports this module

            ClaimsService(s, None, 0)._event(
                "ClaimAssessmentCompleted", c, None, run_no=a.run_no, recommendation=a.recommendation, confidence=a.confidence
            )
            s.commit()
        log.info(
            "Claim assessment run %s done: mode=%s recommendation=%s confidence=%s docs=%d",
            job.run_no,
            proposal.mode,
            proposal.recommendation,
            proposal.confidence,
            len(docs),
        )

    def _model_label(self) -> str:
        deployment = getattr(self.settings, "foundry_model_deployment", "") or getattr(self.settings, "foundry_request_model", "")
        name = getattr(self.model, "name", "model")
        return f"{name}:{deployment}"[:80] if deployment else str(name)[:80]

    def _document(self, doc_id: str, customer_id: str) -> DocResult:
        if self.source is None:
            return DocResult(doc_id, "document", "UNKNOWN", issue="FETCH_FAILED", issue_detail="Document service is not configured")
        try:
            meta = self.source.metadata(doc_id)
        except NotFoundError:
            return DocResult(doc_id, "document", "UNKNOWN", ignored="Document no longer exists")
        except DependencyUnavailableError as exc:
            raise TransientError("Document service unavailable") from exc
        except AppError as exc:
            return DocResult(doc_id, "document", "UNKNOWN", ignored=f"Document could not be accessed ({exc.code})")
        r = DocResult(doc_id, meta.filename, meta.category, sha256=meta.sha256)
        if meta.owner_customer_id != customer_id:
            r.ignored = "Uploaded by another customer"
        elif meta.category not in USABLE_CATEGORIES:
            r.ignored = f"Uploaded as {meta.category}, not as a claim or medical document"
        elif meta.status == "REJECTED":
            r.ignored = "Rejected by staff in document review"
        if r.ignored:
            return r
        max_bytes = self.settings.claim_ai_max_document_mb * 1024 * 1024
        if meta.size_bytes > max_bytes:
            r.issue, r.issue_detail = "TOO_LARGE", f"Larger than {self.settings.claim_ai_max_document_mb} MB"
            return r
        try:
            data = self.source.content(doc_id)
        except DependencyUnavailableError as exc:
            raise TransientError("Document service unavailable") from exc
        except AppError:
            r.issue, r.issue_detail = "FETCH_FAILED", "The file could not be downloaded"
            return r
        r.sha256 = r.sha256 or hashlib.sha256(data).hexdigest()
        read = read_document(data, self.ocr, max_bytes=max_bytes, max_pages=self.settings.claim_ai_max_pages)
        r.read_method, r.issue, r.issue_detail, r.pages = read.method, read.issue, read.issue_detail, len(read.pages)
        if not read.readable:
            return r
        text = "\n\n".join(f"[page {n}]\n{t}" for n, t in read.pages)[: self.settings.claim_ai_max_chars_per_document]
        r.extracted, r.extract_method = extract(self.model, text, meta.filename)
        return r

    def _fingerprints(self, s: Session, claim_id: uuid.UUID, docs: list[DocResult]) -> None:
        for d in docs:
            if d.ignored:
                continue
            key = bill_key(d.extracted.hospital_name, d.extracted.bill_number) if d.extracted else None
            conds = [ClaimDocumentFingerprint.document_id == d.document_id]
            if d.sha256:
                conds.append(ClaimDocumentFingerprint.sha256 == d.sha256)
            if key:
                conds.append(ClaimDocumentFingerprint.bill_key == key)
            others = s.execute(
                select(Claim.claim_no, Claim.status)
                .join(ClaimDocumentFingerprint, ClaimDocumentFingerprint.claim_id == Claim.id)
                .where(ClaimDocumentFingerprint.claim_id != claim_id, or_(*conds))
            ).all()
            d.duplicate_of = sorted({no for no, st in others})
            fp = s.scalar(
                select(ClaimDocumentFingerprint).where(
                    ClaimDocumentFingerprint.claim_id == claim_id, ClaimDocumentFingerprint.document_id == d.document_id
                )
            )
            if fp is None:
                s.add(ClaimDocumentFingerprint(claim_id=claim_id, document_id=d.document_id, sha256=d.sha256, bill_key=key))
            else:
                fp.sha256, fp.bill_key = d.sha256, key

    def _may_ask_customer(self, s: Session, c: Claim) -> bool:
        if not self.settings.claim_ai_auto_request_documents or c.status != "SUBMITTED" or c.assigned_officer_id is not None:
            return False
        asked = s.scalar(
            select(func.count())
            .select_from(ClaimAssessment)
            .where(ClaimAssessment.claim_id == c.id, ClaimAssessment.customer_request.is_not(None))
        )
        return (asked or 0) < MAX_AUTO_REQUESTS

    @staticmethod
    def _ask_customer(s: Session, c: Claim, issues: list[str]) -> str:
        from ..service import ClaimsService

        message = (
            f"To review claim {c.claim_no} we need the following. Please upload them from the claim page:\n- " + "\n- ".join(issues[:10])
        )[:2000]
        c.info_requests.append(ClaimInfoRequest(message=message))
        svc = ClaimsService(s, None, 0)
        svc._move(c, "ADDITIONAL_INFO_REQUIRED", None, "Automatic document check: documents missing or unreadable")
        svc._event("ClaimInfoRequested", c, None, message=message, automatic=True)
        return message
