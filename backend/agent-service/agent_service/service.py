"""Chat use case: conversations (owner-only), messages, and one AgentRun audit row per request."""

import logging
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import AppError, DependencyUnavailableError, NotFoundError
from insureflow_common.security import Principal

from .agents.base import AgentResult, Source
from .agents.claims_analysis import ClaimsAnalysisAgent
from .agents.document_verification import DocumentVerificationAgent
from .agents.support import CustomerSupportAgent
from .models import AgentConversation, AgentMessage, AgentRun, ClaimAnalysis, DocumentVerification
from .orchestrator.supervisor import SupervisorAgent
from .tools.http import StepLog, ToolUnavailableError

log = logging.getLogger("agent.service")


@dataclass
class ChatTurn:
    conversation: AgentConversation
    message: AgentMessage
    result: AgentResult
    run_id: uuid.UUID


def _title(text: str) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= 80 else one_line[:77].rstrip() + "..."


class AgentService:
    def __init__(
        self,
        session: Session,
        support: CustomerSupportAgent,
        documents: DocumentVerificationAgent | None = None,
        claims: ClaimsAnalysisAgent | None = None,
        supervisor: SupervisorAgent | None = None,
    ) -> None:
        self.s = session
        self.support = support
        self.documents = documents
        self.claims = claims
        self.supervisor = supervisor

    # ------------------------------------------------------------------ conversations (owner-only)

    def conversation(self, principal: Principal, conversation_id: uuid.UUID) -> AgentConversation:
        conv = self.s.get(AgentConversation, conversation_id)
        if conv is None or conv.user_id != principal.user_id:  # other users' threads are reported as not found
            raise NotFoundError("Conversation not found")
        return conv

    def conversations(self, principal: Principal, page: int, page_size: int) -> tuple[list[AgentConversation], int]:
        where = AgentConversation.user_id == principal.user_id
        total = self.s.scalar(select(func.count()).select_from(AgentConversation).where(where)) or 0
        rows = self.s.scalars(
            select(AgentConversation)
            .where(where)
            .order_by(AgentConversation.updated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(rows), total

    def delete(self, principal: Principal, conversation_id: uuid.UUID) -> None:
        self.s.delete(self.conversation(principal, conversation_id))
        self.s.commit()

    # ------------------------------------------------------------------ document verification (Phase 3)

    def verify_document(
        self, principal: Principal, token: str, document_id: uuid.UUID, force: bool
    ) -> tuple[AgentResult, DocumentVerification]:
        assert self.documents is not None
        steps, started = StepLog(), time.monotonic()
        try:
            result, row = self.documents.run(self.s, token, principal, document_id, steps, force=force)
        except AppError as exc:
            self.s.rollback()
            self._run(principal, None, steps, started, "FAILED", exc.code, kind="documents.verify")
            raise
        except ToolUnavailableError as exc:  # a service is down: nothing half-saved, the attempt is logged, 503 to the caller
            self.s.rollback()
            self._run(principal, None, steps, started, "FAILED", "DEPENDENCY_UNAVAILABLE", kind="documents.verify")
            raise DependencyUnavailableError("The document check is temporarily unavailable. Please try again shortly.") from exc
        self._run(principal, None, steps, started, "OK", None, [result.agent], kind="documents.verify", commit=False)
        self.s.commit()
        return result, row

    # ------------------------------------------------------------------ claim analysis (Phase 4, staff only)

    def analyse_claim(self, principal: Principal, token: str, claim_id: uuid.UUID) -> tuple[AgentResult, ClaimAnalysis]:
        assert self.claims is not None
        steps, started = StepLog(), time.monotonic()
        route = ["document_verification", "claims_analysis"]
        try:
            result, row = self.claims.run(self.s, token, principal, claim_id, steps)
        except AppError as exc:
            self.s.rollback()
            self._run(principal, None, steps, started, "FAILED", exc.code, kind="claims.analyze")
            raise
        except ToolUnavailableError as exc:
            self.s.rollback()
            self._run(principal, None, steps, started, "FAILED", "DEPENDENCY_UNAVAILABLE", kind="claims.analyze")
            raise DependencyUnavailableError("Claim analysis is temporarily unavailable. Please try again shortly.") from exc
        degraded = bool(result.data["analysis"].get("notes"))
        self._run(principal, None, steps, started, "DEGRADED" if degraded else "OK", None, route, kind="claims.analyze", commit=False)
        self.s.commit()
        return result, row

    # ------------------------------------------------------------------ chat

    def chat(
        self,
        principal: Principal,
        token: str,
        message: str,
        conversation_id: uuid.UUID | None,
        *,
        document_id: uuid.UUID | None = None,
        claim_id: uuid.UUID | None = None,
    ) -> ChatTurn:
        """Every chat message goes through the Supervisor, which runs only the agents the request needs."""
        assert self.supervisor is not None
        conv = self.conversation(principal, conversation_id) if conversation_id else None
        steps, started = StepLog(), time.monotonic()
        try:
            outcome = self.supervisor.run(
                self.s,
                principal,
                token,
                message,
                steps,
                document_id=document_id,
                claim_id=claim_id,
                assistant_conversation_id=conv.assistant_conversation_id if conv else None,
                memory=conv.context if conv else None,
            )
        except AppError as exc:  # rejected by a called service (401/403/404/429 ...): record it, then pass it on
            self.s.rollback()
            self._run(principal, conv, steps, started, "FAILED", exc.code)
            raise
        result = outcome.result

        if conv is None:
            conv = AgentConversation(user_id=principal.user_id, title=_title(message), context={})
            self.s.add(conv)
            self.s.flush()
        if result.state.get("assistant_conversation_id"):
            conv.assistant_conversation_id = uuid.UUID(result.state["assistant_conversation_id"])
        if outcome.remember:
            conv.context = {**(conv.context or {}), **outcome.remember}
        conv.updated_at = utcnow()
        self.s.add(AgentMessage(conversation_id=conv.id, role="user", content=message, sources=[], data={}))
        reply = AgentMessage(
            conversation_id=conv.id,
            role="assistant",
            content=result.answer,
            agent=result.agent,
            sources=[_source_dict(s) for s in result.sources],
            data=result.data,
            verified=result.verified,
        )
        self.s.add(reply)
        status = "DEGRADED" if result.degraded or result.data.get("errors") else "OK"
        run = self._run(principal, conv, steps, started, status, None, outcome.route, commit=False)
        self.s.commit()
        return ChatTurn(conv, reply, result, run.id)

    def _run(
        self,
        principal: Principal,
        conv: AgentConversation | None,
        steps: StepLog,
        started: float,
        status: str,
        error: str | None,
        route: list[str] | None = None,
        *,
        kind: str = "chat",
        commit: bool = True,
    ) -> AgentRun:
        run = AgentRun(
            id=uuid.uuid4(),
            user_id=principal.user_id,
            role=principal.primary_role,
            conversation_id=conv.id if conv else None,
            kind=kind,
            route=route or [],
            steps=steps.steps,
            status=status,
            error=error,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        self.s.add(run)
        if commit:
            self.s.commit()
        log.info(
            "agent run %s: kind=%s route=%s status=%s steps=%s ms=%s",
            run.id,
            kind,
            run.route,
            status,
            [f"{s['tool']}:{s['status']}" for s in steps.steps],
            run.duration_ms,
        )
        return run


def _source_dict(src: Source) -> dict[str, Any]:
    return {k: v for k, v in asdict(src).items() if v is not None}
