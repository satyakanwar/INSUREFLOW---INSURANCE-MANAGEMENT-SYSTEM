"""Document Verification Agent: read -> extract -> compare -> report -> store (ADR-021, Phase 3).

`verify()` is called with either the signed-in user's own token (portal request) or this service's token (automatic
check after an upload). Access to the document, the claim and the profile is decided by the services that own them.
"""

import logging
import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.docread import OcrProvider, ReadResult, read_document
from insureflow_common.errors import AppError
from insureflow_common.events import record_event
from insureflow_common.security import Principal

from ..db import OutboxEvent
from ..models import DocumentVerification
from ..tools.http import StepLog, ToolUnavailableError
from ..tools.records import RecordTools
from .checks import Context, Finding, consistency, decide, missing_fields, requirements_status, review_flags
from .extract import DOC_TYPES, PROMPT_VERSION, RULES_VERSION, Extraction, LlmExtractor, extract_rules

log = logging.getLogger("agent.verification")

PRODUCER = "agent-service"
CHECKED_CATEGORIES = frozenset({"CLAIM", "MEDICAL", "KYC", "APPLICATION"})


class DocumentVerifier:
    def __init__(
        self,
        records: RecordTools,
        ocr: OcrProvider | None,
        llm: LlmExtractor | None,
        *,
        max_bytes: int,
        max_pages: int,
        min_ocr_confidence: float,
        workflow_max_documents: int,
    ) -> None:
        self.records = records
        self.ocr = ocr
        self.llm = llm
        self.max_bytes = max_bytes
        self.max_pages = max_pages
        self.min_ocr_confidence = min_ocr_confidence
        self.workflow_max_documents = workflow_max_documents

    # ------------------------------------------------------------------------------------------------------- public

    def latest(self, s: Session, document_id: uuid.UUID) -> DocumentVerification | None:
        return s.scalars(
            select(DocumentVerification)
            .where(DocumentVerification.document_id == document_id)
            .order_by(DocumentVerification.created_at.desc())
            .limit(1)
        ).first()

    def verify(
        self,
        s: Session,
        token: str,
        actor: Principal | None,
        document_id: uuid.UUID,
        steps: StepLog,
        *,
        force: bool = False,
        with_workflow: bool = True,
        claim_id: str | None = None,
    ) -> DocumentVerification:
        """`claim_id`: the claim this document belongs to, when the caller knows it. Documents attached while a claim is
        filed are listed in the claim's documentIds but carry no relatedEntityId, so without it they could not be
        compared with the claim."""
        meta = self.records.document(token, str(document_id), steps)  # 404 for documents the caller may not see
        if claim_id and not meta.get("relatedEntityId"):
            meta = {**meta, "relatedEntityType": "CLAIM", "relatedEntityId": claim_id}
        trigger = "UPLOAD" if actor is None else ("USER" if actor.is_customer else "STAFF")
        cached = self.latest(s, document_id)
        if (
            cached is not None
            and not force
            and str(cached.related_entity_id or "") == str(meta.get("relatedEntityId") or "")
            and cached.sha256 == meta.get("sha256")
            and cached.rules_version == RULES_VERSION
            and (cached.llm_used or self.llm is None)
        ):
            if with_workflow and cached.related_entity_type == "CLAIM":
                cached.report = {**cached.report, "workflow": self._workflow(s, token, cached, steps)}
            return cached

        data = self.records.document_content(token, str(document_id), steps)
        read = read_document(data, self.ocr, max_bytes=self.max_bytes, max_pages=self.max_pages)
        ex: Extraction | None = None
        if read.readable:
            ex = extract_rules(read.pages)
            if self.llm is not None:
                ex = self.llm.enrich(ex, read.pages)

        ctx, notes = self._context(token, actor, meta, ex, steps)
        findings = consistency(ex, ctx) if ex else []
        flags = review_flags(ex, read, self.min_ocr_confidence) if ex else []
        missing = missing_fields(ex) if ex else []
        status, recommendation = decide(ex, read, findings, flags, missing)

        row = DocumentVerification(
            id=uuid.uuid4(),
            document_id=document_id,
            owner_customer_id=uuid.UUID(str(meta["ownerCustomerId"])),
            category=str(meta.get("category") or "OTHER"),
            related_entity_type=meta.get("relatedEntityType"),
            related_entity_id=uuid.UUID(str(meta["relatedEntityId"])) if meta.get("relatedEntityId") else None,
            sha256=meta.get("sha256"),
            requested_by=actor.user_id if actor else None,
            trigger=trigger,
            status=status,
            document_type=ex.document_type if ex else "UNKNOWN",
            report=_report(document_id, meta, read, ex, status, recommendation, findings, flags, missing, notes),
            read_method=read.method,
            llm_used=bool(ex and ex.llm_used),
            rules_version=RULES_VERSION,
            prompt_version=PROMPT_VERSION if ex and ex.llm_used else None,
            created_at=utcnow(),
        )
        s.add(row)
        s.flush()
        if with_workflow and row.related_entity_type == "CLAIM":
            row.report = {**row.report, "workflow": self._workflow(s, token, row, steps)}
        record_event(
            s,
            OutboxEvent,
            producer=PRODUCER,
            event_type="DocumentAiVerificationCompleted",
            actor=actor,
            payload={  # no extracted personal data in events
                "document_id": str(document_id),
                "customer_id": str(row.owner_customer_id),
                "status": status,
                "document_type": row.document_type,
                "trigger": trigger,
            },
        )
        return row

    # ------------------------------------------------------------------------------------------------------ context

    def _context(
        self, token: str, actor: Principal | None, meta: dict[str, Any], ex: Extraction | None, steps: StepLog
    ) -> tuple[Context, list[str]]:
        ctx, notes = Context(today=date.today()), list[str]()
        if ex is None:
            return ctx, notes
        if meta.get("relatedEntityType") == "CLAIM" and meta.get("relatedEntityId"):
            try:
                ctx.claim = self.records.claim(token, str(meta["relatedEntityId"]), steps)
            except (ToolUnavailableError, AppError) as exc:
                notes.append(f"Claim details unavailable ({type(exc).__name__}); claim consistency checks skipped")
        needs_profile = ctx.claim is None or ex.document_type in ("ID_PROOF", "APPLICATION_FORM")
        if needs_profile:
            try:
                own = actor is not None and actor.is_customer
                ctx.customer = self.records.customer(token, str(meta["ownerCustomerId"]), own, steps)
            except (ToolUnavailableError, AppError) as exc:
                notes.append(f"Customer profile unavailable ({type(exc).__name__}); name checks skipped")
        return ctx, notes

    def _workflow(self, s: Session, token: str, row: DocumentVerification, steps: StepLog) -> dict[str, Any] | None:
        """Mandatory documents of the claim this document belongs to: which are present, which are still missing."""
        try:
            claim = self.records.claim(token, str(row.related_entity_id), steps)
            checklist = self.records.claim_checklist(token, str(claim.get("claimType") or "OTHER"), steps)
            siblings = self.records.claim_documents(token, claim, self.workflow_max_documents, steps)
        except (ToolUnavailableError, AppError) as exc:
            log.info("claim workflow check skipped: %s", type(exc).__name__)
            return None
        types: list[str] = []
        for doc in siblings:
            doc_id = uuid.UUID(str(doc["id"]))
            if doc_id == row.document_id:
                found: DocumentVerification | None = row
            else:
                found = self.latest(s, doc_id)
                if found is None or found.sha256 != doc.get("sha256"):
                    try:
                        found = self.verify(s, token, None, doc_id, steps, with_workflow=False, claim_id=str(row.related_entity_id))
                    except (ToolUnavailableError, AppError):
                        found = None
            if found is not None and found.status != "unreadable" and found.document_type != "UNKNOWN":
                types.append(found.document_type)
        status = requirements_status(checklist, types)
        return {
            "type": "CLAIM",
            "claimNo": claim.get("claimNo"),
            "claimType": claim.get("claimType"),
            "documentsChecked": len(siblings),
            "presentDocuments": status["met"],
            "missingDocuments": status["missing"],
        }


def _report(
    document_id: uuid.UUID,
    meta: dict[str, Any],
    read: ReadResult,
    ex: Extraction | None,
    status: str,
    recommendation: str,
    findings: list[Finding],
    flags: list[Finding],
    missing: list[str],
    notes: list[str],
) -> dict[str, Any]:
    """The full report (staff view). The customer view is derived from it in routes.py."""
    doc_type = ex.document_type if ex else "UNKNOWN"
    return {
        "documentId": str(document_id),
        "fileName": meta.get("originalFilename"),
        "documentStatus": status,
        "documentType": doc_type,
        "documentTypeLabel": DOC_TYPES.get(doc_type, doc_type),
        "typeConfidence": ex.type_confidence if ex else None,
        "extractedInformation": {k: v.as_dict() for k, v in (ex.fields.items() if ex else [])},
        "missingFields": missing,
        "inconsistencies": [f.as_dict() for f in findings],
        "reviewFlags": [f.as_dict() for f in flags],
        "customerMessages": [f.message for f in findings + flags if not f.staff_only],
        "recommendation": recommendation,
        "readMethod": read.method,
        "readIssue": read.issue_detail,
        "ocrConfidence": read.ocr_confidence,
        "notes": notes,
        "workflow": None,
    }
