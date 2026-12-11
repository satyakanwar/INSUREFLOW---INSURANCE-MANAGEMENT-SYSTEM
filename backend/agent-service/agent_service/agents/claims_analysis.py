"""Claims Analysis Agent (ADR-021, agent 3): staff-only wrapper around claims/analysis.py that stores each analysis."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import ForbiddenError
from insureflow_common.events import record_event
from insureflow_common.security import Principal

from ..claims.analysis import ClaimAnalyzer, analysis_allowed
from ..db import OutboxEvent
from ..models import ClaimAnalysis
from ..tools.http import StepLog
from .base import AgentResult, Source

NAME = "claims_analysis"


class ClaimsAnalysisAgent:
    name = NAME

    def __init__(self, analyzer: ClaimAnalyzer) -> None:
        self.analyzer = analyzer

    def run(
        self,
        s: Session,
        token: str,
        principal: Principal,
        claim_id: uuid.UUID,
        steps: StepLog,
        prechecked: list[dict[str, Any]] | None = None,
    ) -> tuple[AgentResult, ClaimAnalysis]:
        if not analysis_allowed(principal):  # checked before any other service is called
            raise ForbiddenError("Claim analysis is available to claims staff only")
        gathered = self.analyzer.gather(s, token, str(claim_id), steps, prechecked)
        report = self.analyzer.analyse(gathered)
        row = ClaimAnalysis(
            id=uuid.uuid4(),
            claim_id=claim_id,
            requested_by=principal.user_id,
            recommendation=report["recommendation"],
            coverage_status=report["coverageStatus"],
            documents_status=report["documentsStatus"],
            confidence=report["confidence"],
            report=report,
            llm_used=self.analyzer.summary_model is not None,
            created_at=utcnow(),
        )
        s.add(row)
        record_event(
            s,
            OutboxEvent,
            producer="agent-service",
            event_type="ClaimAiAnalysisCompleted",
            actor=principal,
            payload={
                "claim_id": str(claim_id),
                "recommendation": row.recommendation,
                "coverage_status": row.coverage_status,
                "documents_status": row.documents_status,
            },
        )
        sources = [Source("document", str(d.get("fileName") or "document"), document_id=d["documentId"]) for d in report["documents"]]
        return AgentResult(
            NAME, report["recommendationText"], True, sources, {"analysis": {**report, "analysedAt": row.created_at.isoformat()}}
        ), row

    @staticmethod
    def latest(s: Session, claim_id: uuid.UUID) -> ClaimAnalysis | None:
        return s.scalars(
            select(ClaimAnalysis).where(ClaimAnalysis.claim_id == claim_id).order_by(ClaimAnalysis.created_at.desc()).limit(1)
        ).first()
