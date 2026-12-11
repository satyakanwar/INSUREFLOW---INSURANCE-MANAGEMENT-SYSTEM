"""AI agent API (ADR-021). Reached through the gateway at /api/v1/ai/*. Signed-in customers and staff only."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.errors import DependencyUnavailableError, ForbiddenError, NotFoundError, UnauthorizedError
from insureflow_common.schemas import ApiModel, Page
from insureflow_common.security import CurrentPrincipal, Principal

from .agents.claims_analysis import NAME as CLAIMS_ANALYSIS
from .agents.claims_analysis import ClaimsAnalysisAgent
from .agents.document_verification import NAME as DOC_VERIFY
from .agents.document_verification import view_for
from .agents.support import NAME as SUPPORT
from .claims.analysis import analysis_allowed
from .models import AgentConversation, AgentMessage
from .service import AgentService
from .tools.http import StepLog, ToolUnavailableError

router = APIRouter(prefix="/api/v1/ai", tags=["ai agents"])

DB = Annotated[Session, Depends(get_session)]
DISCLAIMER = (
    "AI answers are based on InsureFlow documents and the plan catalogue and may be incomplete. They are not advice and "
    "do not change any policy, claim or application; decisions are always made by InsureFlow staff."
)


# Documents the bearer token in OpenAPI so Swagger UI (/docs) shows an "Authorize" button. Verification itself is done
# by CurrentPrincipal (the shared TokenVerifier), exactly as in every other service.
bearer_scheme = HTTPBearer(auto_error=False, description="Access token from POST /api/v1/auth/customer/login or /staff/login")


def ai_user(
    principal: CurrentPrincipal,
    _doc: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
) -> Principal:
    """Customers and staff; service tokens cannot use the agents."""
    if not (principal.is_customer or principal.is_staff):
        raise ForbiddenError("Customer or staff account required")
    return principal


AiUser = Annotated[Principal, Depends(ai_user)]


def bearer(request: Request) -> str:
    """The caller's own token, forwarded to the services the agents call (never a service token)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise UnauthorizedError("Missing bearer token")
    return auth[7:].strip()


# ---------------------------------------------------------------- schemas


class SourceOut(ApiModel):
    kind: Literal["document", "product"]
    title: str
    document_id: str | None = None
    page: int | None = None
    plan_code: str | None = None


class ChatIn(ApiModel):
    message: str = Field(min_length=2, max_length=2000)
    conversation_id: uuid.UUID | None = None
    # Optional context chosen in the portal. The supervisor still checks access through the owning services.
    document_id: uuid.UUID | None = None  # "check this document"
    claim_id: uuid.UUID | None = None  # claims staff: "analyse this claim"

    @field_validator("message")
    @classmethod
    def strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("Ask a question of at least 2 characters")
        return v


class ChatOut(ApiModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    agent: str  # the agent that answered, or "supervisor" when several agents contributed
    route: list[str]  # agents the supervisor ran, in order
    answer: str
    verified: bool
    degraded: bool
    sources: list[SourceOut]
    data: dict[str, Any]
    disclaimer: str = DISCLAIMER


class ConversationSummary(ApiModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(ApiModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    agent: str | None
    verified: bool | None
    sources: list[SourceOut]
    data: dict[str, Any]
    created_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[MessageOut]


class VerifyIn(ApiModel):
    document_id: uuid.UUID
    force: bool = False  # re-check even if this exact file was already checked


class VerificationOut(ApiModel):
    agent: str
    answer: str
    # Staff: the full report (extracted values with evidence, inconsistencies, review flags, missing documents).
    # Customers: status, what to fix and missing documents only.
    verification: dict[str, Any]
    disclaimer: str = DISCLAIMER


class AnalyzeIn(ApiModel):
    claim_id: uuid.UUID


class ClaimAnalysisOut(ApiModel):
    agent: str
    answer: str
    # claimSummary, coverageStatus, coverageChecks, documentsStatus, documents, missingDocuments, identifiedIssues,
    # recommendation (request_additional_information | further_investigation | human_review), confidence (+ note),
    # assessmentReference, explanation, decisionNote
    analysis: dict[str, Any]
    disclaimer: str = DISCLAIMER


class AiHealth(ApiModel):
    status: Literal["ok", "degraded"]
    agents: dict[str, str]
    llm_configured: bool
    knowledge_assistant: Literal["up", "down"]


# ---------------------------------------------------------------- routes


def _service(request: Request, db: Session) -> AgentService:
    st = request.app.state
    return AgentService(db, st.support_agent, st.document_agent, st.claims_agent, st.supervisor)


def claims_staff(p: AiUser) -> Principal:
    """Claims Analysis Agent: claims staff only (claims:read). Checked before any other service is called."""
    if not analysis_allowed(p):
        raise ForbiddenError("Claim analysis is available to claims staff only")
    return p


ClaimsStaff = Annotated[Principal, Depends(claims_staff)]


def _message_out(m: AgentMessage) -> MessageOut:
    return MessageOut(
        id=m.id,
        role=m.role,  # type: ignore[arg-type]
        content=m.content,
        agent=m.agent,
        verified=m.verified,
        sources=[SourceOut.model_validate(s) for s in m.sources or []],
        data=m.data or {},
        created_at=m.created_at,
    )


@router.post("/chat", response_model=ChatOut, response_model_by_alias=True)
def chat(body: ChatIn, request: Request, p: AiUser, db: DB) -> ChatOut:
    """Ask the AI assistant. The Supervisor reads the request and runs only the agents it needs:
    questions -> Customer Support Agent (knowledge base with page sources, catalogue comparisons);
    "check my bill" or a selected `documentId` -> Document Verification Agent (own documents only);
    claims staff, "analyse claim CLM-..." or a selected `claimId` -> document check, then Claims Analysis Agent.
    Continue a thread with `conversationId`; follow-ups such as "check it again" reuse the last document / claim."""
    turn = _service(request, db).chat(
        p, bearer(request), body.message, body.conversation_id, document_id=body.document_id, claim_id=body.claim_id
    )
    return ChatOut(
        conversation_id=turn.conversation.id,
        message_id=turn.message.id,
        agent=turn.result.agent,
        route=list(turn.result.data.get("route", [])),
        answer=turn.result.answer,
        verified=turn.result.verified,
        degraded=turn.result.degraded,
        sources=[SourceOut.model_validate(s) for s in turn.message.sources],
        data=turn.result.data,
    )


@router.get("/conversations", response_model=Page[ConversationSummary], response_model_by_alias=True)
def list_conversations(
    request: Request,
    p: AiUser,
    db: DB,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[ConversationSummary]:
    rows, total = _service(request, db).conversations(p, page, page_size)
    return Page[ConversationSummary](
        items=[ConversationSummary.model_validate(c) for c in rows], total=total, page=page, page_size=page_size
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail, response_model_by_alias=True)
def get_conversation(conversation_id: uuid.UUID, request: Request, p: AiUser, db: DB) -> ConversationDetail:
    c: AgentConversation = _service(request, db).conversation(p, conversation_id)
    return ConversationDetail(
        id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at, messages=[_message_out(m) for m in c.messages]
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: uuid.UUID, request: Request, p: AiUser, db: DB) -> Response:
    _service(request, db).delete(p, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/documents/verify", response_model=VerificationOut, response_model_by_alias=True)
def verify_document(body: VerifyIn, request: Request, p: AiUser, db: DB) -> VerificationOut:
    """Check one uploaded document: type, key details, missing fields, consistency with the claim / profile, and (for
    claim documents) which mandatory documents are still missing. Customers can check their own documents; staff need
    documents:read. Never marks a document as verified; staff still do that in the document review."""
    result, _ = _service(request, db).verify_document(p, bearer(request), body.document_id, body.force)
    return VerificationOut(agent=result.agent, answer=result.answer, verification=result.data["verification"])


@router.get("/documents/{document_id}/verification", response_model=VerificationOut, response_model_by_alias=True)
def latest_verification(document_id: uuid.UUID, request: Request, p: AiUser, db: DB) -> VerificationOut:
    """The latest automated check of a document (also the ones run automatically after upload)."""
    try:  # access check by document-service itself: other customers' documents are a 404 there
        request.app.state.records.document(bearer(request), str(document_id), StepLog())
    except ToolUnavailableError as exc:
        raise DependencyUnavailableError("Document service is unavailable; try again shortly") from exc
    row = request.app.state.document_verifier.latest(db, document_id)
    if row is None:
        raise NotFoundError("This document has not been checked yet")
    view = view_for(p, row)
    answer = view["message"] if p.is_customer else row.report["recommendation"]
    return VerificationOut(agent=DOC_VERIFY, answer=answer, verification=view)


@router.post("/claims/analyze", response_model=ClaimAnalysisOut, response_model_by_alias=True)
def analyze_claim(body: AnalyzeIn, request: Request, p: ClaimsStaff, db: DB) -> ClaimAnalysisOut:
    """Explainable analysis of one claim for a claims officer: summary, coverage, documents (checked by the Document
    Verification Agent), missing documents, issues with their source, and the suggested next step. It never approves,
    rejects or changes the claim; the officer decides in the claim review as before."""
    result, _ = _service(request, db).analyse_claim(p, bearer(request), body.claim_id)
    return ClaimAnalysisOut(agent=result.agent, answer=result.answer, analysis=result.data["analysis"])


@router.get("/claims/{claim_id}/analysis", response_model=ClaimAnalysisOut, response_model_by_alias=True)
def latest_claim_analysis(claim_id: uuid.UUID, request: Request, p: ClaimsStaff, db: DB) -> ClaimAnalysisOut:
    """The latest analysis of a claim (any officer's)."""
    try:  # the officer must still be allowed to read the claim itself
        request.app.state.records.claim(bearer(request), str(claim_id), StepLog())
    except ToolUnavailableError as exc:
        raise DependencyUnavailableError("Claims service is unavailable; try again shortly") from exc
    row = ClaimsAnalysisAgent.latest(db, claim_id)
    if row is None:
        raise NotFoundError("This claim has not been analysed yet")
    return ClaimAnalysisOut(
        agent=CLAIMS_ANALYSIS, answer=row.report["recommendationText"], analysis={**row.report, "analysedAt": row.created_at.isoformat()}
    )


@router.get("/health", response_model=AiHealth, response_model_by_alias=True)
def ai_health(request: Request) -> AiHealth:
    """Which agents are available. Public and safe: no URLs, keys or model names."""
    try:
        up = request.app.state.assistant_caller.client.get("/health/live", timeout=2.0).status_code == 200
    except httpx.HTTPError:
        up = False
    return AiHealth(
        status="ok" if up else "degraded",
        agents={"supervisor": "ready", SUPPORT: "ready" if up else "degraded", DOC_VERIFY: "ready", CLAIMS_ANALYSIS: "ready"},
        llm_configured=bool(request.app.state.llm_ready),
        knowledge_assistant="up" if up else "down",
    )
