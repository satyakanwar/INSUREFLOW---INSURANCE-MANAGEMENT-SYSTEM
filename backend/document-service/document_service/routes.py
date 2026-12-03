import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Page
from insureflow_common.security import CurrentPrincipal, CustomerPrincipal, Principal, ServicePrincipal, require_permissions

from .schemas import DocumentOut, DownloadLink, RejectIn
from .service import DocumentService

DB = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/documents", tags=["documents"])
internal = APIRouter(prefix="/internal", tags=["internal"])
Verifier = Annotated[Principal, Depends(require_permissions("documents:verify"))]


def svc(request: Request, db: DB) -> DocumentService:
    s = request.app.state.settings
    return DocumentService(
        db,
        request.app.state.storage,
        request.app.state.clients,
        s.download_signing_key,
        s.max_upload_mb,
        container_for=s.container_for,
        legacy_container=s.azure_storage_container,
    )


Svc = Annotated[DocumentService, Depends(svc)]


def file_response(data: bytes, content_type: str, filename: str) -> Response:
    return Response(
        data,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "no-store",
        },
    )


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload(
    p: CustomerPrincipal,
    service: Svc,
    db: DB,
    file: Annotated[UploadFile, File()],
    category: Annotated[str, Form(pattern="^(KYC|MEDICAL|APPLICATION|CLAIM|OTHER)$")],
    related_entity_type: Annotated[str | None, Form(alias="relatedEntityType")] = None,
    related_entity_id: Annotated[uuid.UUID | None, Form(alias="relatedEntityId")] = None,
) -> Any:
    data = await file.read(service.max_bytes + 1)
    d = service.upload(p, file.filename or "file", file.content_type, data, category, related_entity_type, related_entity_id)
    try:
        db.commit()
    except Exception:
        db.rollback()
        service.discard(d)  # the file was stored but the row was not: remove the file (no orphaned customer data)
        raise
    return d


@router.get("", response_model=Page[DocumentOut])
def list_documents(
    p: CurrentPrincipal,
    service: Svc,
    customer_id: Annotated[uuid.UUID | None, Query(alias="customerId")] = None,
    category: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    related_entity_id: Annotated[uuid.UUID | None, Query(alias="relatedEntityId")] = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[DocumentOut]:
    rows, total = service.search(p, customer_id, category, status_filter, related_entity_id, page, page_size)
    return Page[DocumentOut](items=[DocumentOut.model_validate(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/download/{token}")
def download_by_link(token: str, service: Svc) -> Response:
    d = service.resolve_link(token)
    return file_response(service.content(d), d.content_type, d.original_filename)


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> Any:
    return service.get_for(p, doc_id)


@router.get("/{doc_id}/content")
def content(doc_id: uuid.UUID, p: CurrentPrincipal, service: Svc) -> Response:
    d = service.get_for(p, doc_id)
    return file_response(service.content(d), d.content_type, d.original_filename)


@router.get("/{doc_id}/download-link", response_model=DownloadLink)
def download_link(doc_id: uuid.UUID, p: CurrentPrincipal, service: Svc, request: Request) -> DownloadLink:
    d = service.get_for(p, doc_id)
    s = request.app.state.settings
    url, exp = service.make_link(d, s.public_gateway_url, s.download_link_ttl_seconds)
    return DownloadLink(url=url, expires_at=exp)


@router.post("/{doc_id}/verify", response_model=DocumentOut)
def verify(doc_id: uuid.UUID, actor: Verifier, service: Svc, db: DB) -> Any:
    d = service.review(actor, doc_id, True, None)
    db.commit()
    return d


@router.post("/{doc_id}/reject", response_model=DocumentOut)
def reject(doc_id: uuid.UUID, body: RejectIn, actor: Verifier, service: Svc, db: DB) -> Any:
    d = service.review(actor, doc_id, False, body.reason)
    db.commit()
    return d


@internal.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, Any]:
    return service.stats()
