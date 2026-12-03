from typing import Literal

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from insureflow_common.errors import ForbiddenError
from insureflow_common.schemas import ApiModel
from insureflow_common.security import TokenVerifier

from .generator import Turn
from .service import ANONYMOUS, Asker, Assistant

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

MAX_QUESTION = 500
MAX_TURNS = 6
MAX_TURN_CHARS = 2000


class HistoryTurn(ApiModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_TURN_CHARS)


class AskIn(ApiModel):
    question: str = Field(min_length=2, max_length=MAX_QUESTION)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=MAX_TURNS)

    @field_validator("question")
    @classmethod
    def strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("Question is too short")
        return v


class SourceOut(ApiModel):
    title: str
    url: str | None


class AskOut(ApiModel):
    answer: str
    sources: list[SourceOut]
    provider: str
    used_account: bool = False
    disclaimer: str = "Automated answer from InsureFlow help articles. Plans and premiums are illustrative and not insurer-approved."


def asker_from(request: Request) -> Asker:
    """No token: anonymous. A token must be valid (else 401): customer -> own records; staff -> staff articles."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return ANONYMOUS
    token = auth[7:].strip()
    verifier: TokenVerifier = request.app.state.verifier
    principal = verifier.verify(token)  # raises UnauthorizedError (401) for an invalid or expired token
    if principal.is_staff:
        return Asker(audience="staff")
    if principal.is_customer:
        return Asker(audience="customer", customer_token=token)
    raise ForbiddenError("Service tokens cannot use the assistant")


@router.post("/ask", response_model=AskOut, response_model_by_alias=True)
def ask(body: AskIn, request: Request) -> AskOut:
    """Answer a help question (RAG over help articles and public plans). Public. With a customer token, also uses that
    customer's own policies, applications, claims and payments (allow-listed fields); with a staff token, staff articles."""
    assistant: Assistant = request.app.state.assistant
    answer = assistant.ask(body.question, [Turn(t.role, t.content) for t in body.history], asker_from(request))
    seen: set[str] = set()
    sources = []
    for title, url in answer.account_pages:
        seen.add(title)
        sources.append(SourceOut(title=title, url=url))
    for h in answer.hits:
        if h.chunk.title not in seen:
            seen.add(h.chunk.title)
            sources.append(SourceOut(title=h.chunk.title, url=h.chunk.url))
    return AskOut(answer=answer.result.answer, sources=sources, provider=answer.result.provider, used_account=bool(answer.account_pages))
