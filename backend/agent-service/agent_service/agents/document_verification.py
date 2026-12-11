"""Document Verification Agent (ADR-021, agent 2): the role-aware face of verification/service.py.

Staff see the full report (extracted values with evidence, inconsistencies, review flags such as edited-PDF hints).
Customers see only what helps them fix their upload: whether it could be read, which details or documents are
missing, and plain-language problems. Fraud / tamper hints and internal reasoning are never shown to customers.
"""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from insureflow_common.security import Principal

from ..models import DocumentVerification
from ..tools.http import StepLog
from ..verification.service import DocumentVerifier
from .base import AgentResult, Source

NAME = "document_verification"

CUSTOMER_STATUS = {"no_issues_found": "looks_complete", "review_required": "under_review", "unreadable": "unreadable"}
CUSTOMER_MESSAGE = {
    "no_issues_found": "We could read your document and found no problems. Our team will still check it.",
    "review_required": "We could read your document. Some details need a closer look by our team; see below.",
    "unreadable": "We could not read this document. Please upload a clearer copy: a PDF, or a sharp photo of the whole page.",
}


def staff_view(row: DocumentVerification) -> dict[str, Any]:
    return {**row.report, "checkedAt": row.created_at.isoformat(), "trigger": row.trigger, "llmUsed": row.llm_used}


def customer_view(row: DocumentVerification) -> dict[str, Any]:
    r = row.report
    workflow = r.get("workflow") or None
    return {
        "documentId": r["documentId"],
        "fileName": r.get("fileName"),
        "documentStatus": CUSTOMER_STATUS[row.status],
        "documentTypeLabel": r.get("documentTypeLabel"),
        "message": CUSTOMER_MESSAGE[row.status],
        "missingFields": r.get("missingFields", []),
        "problems": r.get("customerMessages", []),
        "missingDocuments": (workflow or {}).get("missingDocuments", []),
        "checkedAt": row.created_at.isoformat(),
    }


def view_for(principal: Principal, row: DocumentVerification) -> dict[str, Any]:
    return staff_view(row) if principal.is_staff else customer_view(row)


class DocumentVerificationAgent:
    name = NAME

    def __init__(self, verifier: DocumentVerifier) -> None:
        self.verifier = verifier

    def run(
        self, s: Session, token: str, principal: Principal, document_id: uuid.UUID, steps: StepLog, *, force: bool = False
    ) -> tuple[AgentResult, DocumentVerification]:
        row = self.verifier.verify(s, token, principal, document_id, steps, force=force)
        view = view_for(principal, row)
        answer = view["message"] if principal.is_customer else row.report["recommendation"]
        return (
            AgentResult(
                NAME,
                answer,
                verified=row.status != "unreadable",
                sources=[Source("document", str(row.report.get("fileName") or "Uploaded document"), document_id=str(document_id))],
                data={"verification": view},
            ),
            row,
        )
