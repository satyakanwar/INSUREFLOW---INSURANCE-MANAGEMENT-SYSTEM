"""Tool: the existing knowledge-base RAG chat in assistant-service (ADR-017).

assistant-service already does ingestion (Blob), hybrid retrieval (Azure AI Search), grounding, citations, refusal of
off-topic questions and "could not find" answers. The Customer Support Agent reuses it instead of building a second RAG.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from .http import StepLog, ToolUnavailableError, UserTokenCaller


@dataclass
class DocumentSource:
    document_id: str
    document_name: str
    document_type: str
    page: int | None
    plan_code: str | None = None


@dataclass
class RagAnswer:
    answer: str
    grounded: bool
    conversation_id: uuid.UUID
    sources: list[DocumentSource] = field(default_factory=list)
    provider: str = ""


class AssistantTool:
    def __init__(self, caller: UserTokenCaller) -> None:
        self.caller = caller

    def chat(self, token: str, message: str, conversation_id: uuid.UUID | None, steps: StepLog) -> RagAnswer:
        body: dict[str, Any] = {"message": message}
        if conversation_id is not None:
            body["conversationId"] = str(conversation_id)
        data = self.caller.call("POST", "/api/v1/assistant/chat", token, steps, tool="assistant.chat", json=body)
        try:
            return RagAnswer(
                answer=str(data["answer"]),
                grounded=bool(data["grounded"]),
                conversation_id=uuid.UUID(str(data["conversationId"])),
                provider=str(data.get("provider") or ""),
                sources=[
                    DocumentSource(
                        document_id=str(s["documentId"]),
                        document_name=str(s["documentName"]),
                        document_type=str(s.get("documentType") or ""),
                        page=int(s["page"]) if s.get("page") is not None else None,
                        plan_code=s.get("planCode"),
                    )
                    for s in data.get("sources") or []
                ],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ToolUnavailableError("assistant-service returned an unexpected response") from exc
