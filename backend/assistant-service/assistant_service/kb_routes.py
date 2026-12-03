"""REST API for the knowledge-base assistant: chat + conversations (customers and staff) and documents (knowledge:manage).

Contract: RAG_IMPLEMENTATION.md, "API contract". All routes require a verified access token; the gateway forwards them.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.errors import ForbiddenError
from insureflow_common.schemas import ApiModel, Page
from insureflow_common.security import CurrentPrincipal, Principal, require_permissions

from .knowledge_docs import KnowledgeDocumentService
from .rag import DISCLAIMER, RagChat

router = APIRouter(prefix="/api/v1/assistant", tags=["knowledge assistant"])

DocumentType = Literal["POLICY_WORDING", "BROCHURE", "CLAIM_GUIDE", "FAQ", "PROCEDURE", "OTHER"]
Audience = Literal["CUSTOMER", "STAFF", "ALL"]
DocumentStatus = Literal["PENDING", "PROCESSING", "INDEXED", "FAILED", "DELETING"]

DB = Annotated[Session, Depends(get_session)]
Manager = Annotated[Principal, Depends(require_permissions("knowledge:manage"))]


def chat_user(principal: CurrentPrincipal) -> Principal:
    """Customers and staff only; service tokens cannot chat."""
    if not (principal.is_customer or principal.is_staff):
        raise ForbiddenError("Customer or staff account required")
    return principal


ChatUser = Annotated[Principal, Depends(chat_user)]


# ---------------------------------------------------------------- schemas


class SourceOut(ApiModel):
    document_id: str
    document_name: str
    document_type: str
    plan_code: str | None = None
    page: int
    version: int = 1  # document version the excerpt came from (older stored messages default to 1)
    chunk_id: str


class ChatIn(ApiModel):
    message: str = Field(min_length=2, max_length=2000)
    conversation_id: uuid.UUID | None = None

    @field_validator("message")
    @classmethod
    def strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("Message is too short")
        return v


class ChatOut(ApiModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    answer: str
    sources: list[SourceOut]
    grounded: bool
    provider: str
    disclaimer: str = DISCLAIMER


class ConversationSummary(ApiModel):
    id: uuid.UUID
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(ApiModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    sources: list[SourceOut]
    grounded: bool | None
    created_at: datetime


class ConversationDetail(ApiModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[ChatMessageOut]


class KnowledgeDocumentOut(ApiModel):
    id: uuid.UUID
    title: str
    filename: str
    document_type: str
    audience: str
    plan_code: str | None
    allowed_roles: list[str] | None = None
    content_type: str = "application/pdf"
    version: int
    status: str
    error_message: str | None
    size_bytes: int
    sha256: str
    page_count: int | None
    chunk_count: int | None
    embedding_model: str | None
    uploaded_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    indexed_at: datetime | None


class DocumentPatch(ApiModel):
    title: str | None = Field(None, max_length=200)
    document_type: DocumentType | None = None
    audience: Audience | None = None
    plan_code: str | None = Field(None, max_length=40)
    allowed_roles: list[str] | None = Field(None, max_length=10)  # BR-KB-13, STAFF documents only; [] or null = all staff


class ReindexAllOut(ApiModel):
    queued: int


# ---------------------------------------------------------------- helpers


def _chat(request: Request) -> RagChat:
    chat: RagChat = request.app.state.rag_chat
    return chat


def _docs(request: Request, db: Session) -> KnowledgeDocumentService:
    return KnowledgeDocumentService(db, request.app.state.blob_store, request.app.state.settings)


def _read_upload(request: Request, file: UploadFile) -> bytes:
    limit = request.app.state.settings.knowledge_max_upload_mb * 1024 * 1024
    return file.file.read(limit + 1)  # at most one byte over the limit is read; the service rejects it


# ---------------------------------------------------------------- chat


@router.post("/chat", response_model=ChatOut, response_model_by_alias=True)
def chat(body: ChatIn, request: Request, p: ChatUser, db: DB) -> ChatOut:
    """Ask a question about the uploaded insurance documents. Answers cite document name and page; when nothing relevant
    is found the assistant abstains (grounded=false). Customers search CUSTOMER/ALL documents, staff search all."""
    r = _chat(request).chat(db, p, body.message, body.conversation_id)
    return ChatOut(
        conversation_id=r.conversation_id,
        message_id=r.message_id,
        answer=r.answer,
        sources=[SourceOut.model_validate(src) for src in r.sources],
        grounded=r.grounded,
        provider=r.provider,
    )


@router.get("/conversations", response_model=Page[ConversationSummary], response_model_by_alias=True)
def list_conversations(
    p: ChatUser,
    db: DB,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[ConversationSummary]:
    """Your own conversations, newest first."""
    rows, total = RagChat.list_conversations(db, p, (page - 1) * page_size, page_size)
    return Page[ConversationSummary](
        items=[ConversationSummary.model_validate(r) for r in rows], total=total, page=page, page_size=page_size
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail, response_model_by_alias=True)
def get_conversation(conversation_id: uuid.UUID, p: ChatUser, db: DB) -> ConversationDetail:
    conv = RagChat.owned(db, p, conversation_id)
    messages = [
        ChatMessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            sources=[SourceOut.model_validate(x) for x in m.sources or []],
            grounded=m.grounded,
            created_at=m.created_at,  # type: ignore[arg-type]
        )
        for m in RagChat.messages(db, conv)
    ]
    return ConversationDetail(id=conv.id, title=conv.title, created_at=conv.created_at, updated_at=conv.updated_at, messages=messages)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: uuid.UUID, p: ChatUser, db: DB) -> Response:
    conv = RagChat.owned(db, p, conversation_id)
    db.delete(conv)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- documents (knowledge:manage)


@router.post("/documents", response_model=KnowledgeDocumentOut, status_code=status.HTTP_202_ACCEPTED, response_model_by_alias=True)
def upload_document(
    request: Request,
    p: Manager,
    db: DB,
    file: Annotated[UploadFile, File()],
    document_type: Annotated[DocumentType, Form(alias="documentType")],
    audience: Annotated[Audience, Form()],
    plan_code: Annotated[str | None, Form(alias="planCode", max_length=40)] = None,
    title: Annotated[str | None, Form(max_length=200)] = None,
    allowed_roles: Annotated[str | None, Form(alias="allowedRoles", max_length=200)] = None,
) -> Any:
    """Upload a PDF or Word (.docx) file. It is stored privately and indexed in the background
    (status PENDING -> PROCESSING -> INDEXED/FAILED). `allowedRoles` (comma-separated, STAFF documents only) limits which
    staff roles the assistant may answer from it."""
    return _docs(request, db).upload(
        p,
        data=_read_upload(request, file),
        filename=file.filename,
        document_type=document_type,
        audience=audience,
        plan_code=plan_code,
        title=title,
        allowed_roles=[r for r in (allowed_roles or "").split(",") if r.strip()],
    )


@router.post("/documents/reindex-all", response_model=ReindexAllOut, status_code=status.HTTP_202_ACCEPTED, response_model_by_alias=True)
def reindex_all_documents(request: Request, p: Manager, db: DB) -> Any:
    """Queue every document for re-indexing (e.g. after changing the embedding model or the search index)."""
    return {"queued": _docs(request, db).reindex_all(p)}


@router.get("/documents", response_model=Page[KnowledgeDocumentOut], response_model_by_alias=True)
def list_documents(
    request: Request,
    p: Manager,
    db: DB,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    audience: Audience | None = None,
    document_type: Annotated[DocumentType | None, Query(alias="documentType")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[KnowledgeDocumentOut]:
    rows, total = _docs(request, db).list(
        status=status_filter, audience=audience, document_type=document_type, q=q, offset=(page - 1) * page_size, limit=page_size
    )
    return Page[KnowledgeDocumentOut](
        items=[KnowledgeDocumentOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size
    )


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentOut, response_model_by_alias=True)
def get_document(document_id: uuid.UUID, request: Request, p: Manager, db: DB) -> Any:
    return _docs(request, db).get(document_id)


@router.patch("/documents/{document_id}", response_model=KnowledgeDocumentOut, response_model_by_alias=True)
def update_document(document_id: uuid.UUID, body: DocumentPatch, request: Request, p: Manager, db: DB) -> Any:
    """Edit metadata. Any change re-queues the document for indexing; narrowing the audience takes effect immediately."""
    changes = body.model_dump(exclude_unset=True)
    return _docs(request, db).update_metadata(p, document_id, changes)


@router.put(
    "/documents/{document_id}/file", response_model=KnowledgeDocumentOut, status_code=status.HTTP_202_ACCEPTED, response_model_by_alias=True
)
def replace_document_file(document_id: uuid.UUID, request: Request, p: Manager, db: DB, file: Annotated[UploadFile, File()]) -> Any:
    """Upload a new version of the PDF. The previous version keeps answering questions until the new one is indexed."""
    return _docs(request, db).replace_file(p, document_id, data=_read_upload(request, file), filename=file.filename)


@router.post(
    "/documents/{document_id}/reindex",
    response_model=KnowledgeDocumentOut,
    status_code=status.HTTP_202_ACCEPTED,
    response_model_by_alias=True,
)
def reindex_document(document_id: uuid.UUID, request: Request, p: Manager, db: DB) -> Any:
    return _docs(request, db).reindex(p, document_id)


@router.delete(
    "/documents/{document_id}", response_model=KnowledgeDocumentOut, status_code=status.HTTP_202_ACCEPTED, response_model_by_alias=True
)
def delete_document(document_id: uuid.UUID, request: Request, p: Manager, db: DB) -> Any:
    """Stop serving the document now; the index entries, stored files and the record are removed in the background."""
    return _docs(request, db).delete(p, document_id)
