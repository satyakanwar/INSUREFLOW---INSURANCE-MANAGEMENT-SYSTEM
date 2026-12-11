"""Supervisor Agent (ADR-021): the single entry point for chat requests.

It understands the request, runs only the agents it needs (LangGraph workflow in workflow.py), passes results from one
agent to the next (claim documents checked first, then handed to the Claims Analysis Agent), handles failures and
retries, and returns one combined answer. It decides nothing about claims, documents or policies itself.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from insureflow_common.llm.base import ChatModel
from insureflow_common.security import Principal

from ..agents.base import AgentResult
from ..agents.claims_analysis import ClaimsAnalysisAgent
from ..agents.document_verification import DocumentVerificationAgent
from ..agents.support import CustomerSupportAgent
from ..tools.http import StepLog
from ..tools.records import RecordTools
from .state import RunContext
from .workflow import build_workflow

NAME = "supervisor"


@dataclass
class SupervisorOutcome:
    result: AgentResult
    route: list[str]  # agents that ran, in order
    routed_by: str
    remember: dict[str, str] = field(default_factory=dict)  # last_document_id / last_claim_id for follow-up questions


class SupervisorAgent:
    name = NAME

    def __init__(
        self,
        support: CustomerSupportAgent,
        documents: DocumentVerificationAgent,
        claims: ClaimsAnalysisAgent,
        records: RecordTools,
        *,
        llm: ChatModel | None = None,
        retries: int = 1,
    ) -> None:
        self.support = support  # kept for callers that need a single agent directly
        self.graph = build_workflow(support, documents, claims, records, llm=llm, retries=retries)

    def run(
        self,
        session: Session,
        principal: Principal,
        token: str,
        message: str,
        steps: StepLog,
        *,
        document_id: uuid.UUID | None = None,
        claim_id: uuid.UUID | None = None,
        assistant_conversation_id: uuid.UUID | None = None,
        memory: dict[str, Any] | None = None,
    ) -> SupervisorOutcome:
        memory = memory or {}
        ctx = RunContext(
            session=session,
            principal=principal,
            token=token,
            steps=steps,
            assistant_conversation_id=assistant_conversation_id,
            extra={k: v for k, v in memory.items() if k in ("last_document_id", "last_claim_id") and v},
        )
        final_state = self.graph.invoke(
            {
                "message": message,
                "document_id": str(document_id) if document_id else None,
                "claim_id": str(claim_id) if claim_id else None,
            },
            context=ctx,
        )
        errors = final_state.get("errors", [])
        results = final_state.get("results", [])
        if not results and len(errors) == 1 and "exception" in errors[0] and not final_state.get("clarification"):
            # One agent, refused by the service that owns the data (404 / 403 / 429 ...): keep that HTTP status.
            raise errors[0]["exception"]
        remember = {k: str(ctx.extra[k]) for k in ("last_document_id", "last_claim_id") if ctx.extra.get(k)}
        return SupervisorOutcome(final_state["final"], final_state.get("route", []), final_state.get("routed_by", "default"), remember)
