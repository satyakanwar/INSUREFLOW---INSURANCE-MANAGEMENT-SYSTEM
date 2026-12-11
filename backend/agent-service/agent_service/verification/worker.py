"""Automatic document checks after an upload (DocumentUploaded event -> verification_jobs -> this worker).

Same pattern as the claim and KYC checks (ADR-019/020): the event handler only queues a job in the same transaction as
the inbox row; a background thread processes jobs one at a time with FOR UPDATE SKIP LOCKED, retries with backoff,
and recovers jobs left RUNNING by a crash. It uses this service's own service token (client credentials).
"""

import logging
import threading
import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from insureflow_common.db import Database, utcnow
from insureflow_common.events import EventEnvelope, EventHandlers

from ..models import VerificationJob
from ..tools.http import StepLog
from .service import CHECKED_CATEGORIES, DocumentVerifier

log = logging.getLogger("agent.verification.worker")
STALE_AFTER = timedelta(minutes=10)


def register_handlers(handlers: EventHandlers) -> None:
    @handlers.on("DocumentUploaded")
    def queue_check(session: Session, env: EventEnvelope) -> None:
        if str(env.payload.get("category")) not in CHECKED_CATEGORIES:
            return
        session.add(VerificationJob(document_id=uuid.UUID(str(env.payload["document_id"]))))


class VerificationWorker:
    def __init__(
        self,
        db: Database,
        verifier: DocumentVerifier,
        service_token: Callable[[], str],
        *,
        poll_seconds: float,
        max_attempts: int,
    ) -> None:
        self.db = db
        self.verifier = verifier
        self.service_token = service_token
        self.poll_seconds = poll_seconds
        self.max_attempts = max_attempts
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # thread control (create_service_app calls stop() on shutdown)
    def start(self) -> "VerificationWorker":
        self._recover_stale()
        self._thread = threading.Thread(target=self._loop, name="doc-verification-worker", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.run_once():
                    self._stop.wait(self.poll_seconds)
            except Exception:
                log.exception("verification worker loop error")
                self._stop.wait(self.poll_seconds)

    def run_until_idle(self, limit: int = 100) -> int:
        """Process every due job (tests and one-off runs). Returns how many jobs ran."""
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    def run_once(self) -> bool:
        job_id = self._claim()
        if job_id is None:
            return False
        with self.db.session() as s:
            job = s.get(VerificationJob, job_id)
            assert job is not None
            try:
                self.verifier.verify(s, self.service_token(), None, job.document_id, StepLog())
                job.status, job.last_error = "DONE", None
            except Exception as exc:  # noqa: BLE001 - recorded on the job and retried
                s.rollback()
                job = s.get(VerificationJob, job_id)
                assert job is not None
                job.last_error = f"{type(exc).__name__}: {exc}"[:300]
                if job.attempts >= self.max_attempts:
                    job.status = "FAILED"
                    log.warning("document check %s failed for good: %s", job.document_id, job.last_error)
                else:
                    job.status = "PENDING"
                    job.next_attempt_at = utcnow() + timedelta(seconds=30 * 2 ** (job.attempts - 1))
            s.commit()
        return True

    def _claim(self) -> uuid.UUID | None:
        with self.db.session() as s:
            job = s.scalars(
                select(VerificationJob)
                .where(VerificationJob.status == "PENDING", VerificationJob.next_attempt_at <= utcnow())
                .order_by(VerificationJob.next_attempt_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if job is None:
                return None
            job.status, job.attempts = "RUNNING", job.attempts + 1
            s.commit()
            return job.id

    def _recover_stale(self) -> None:
        with self.db.session() as s:
            s.execute(
                update(VerificationJob)
                .where(VerificationJob.status == "RUNNING", VerificationJob.updated_at < utcnow() - STALE_AFTER)
                .values(status="PENDING")
            )
            s.commit()
