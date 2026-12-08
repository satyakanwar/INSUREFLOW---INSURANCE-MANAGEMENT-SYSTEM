"""Reading uploaded documents for AI checks (ADR-019 claims, ADR-020 KYC). Shared by claims- and customer-service.

- Files come from document-service through its authorised API with the calling service's token (no service reads
  another service's database or storage). Callers decide which owners/categories they accept.
- Typed PDFs: text per page with pypdf. Scanned PDFs and photos (PNG/JPEG): Azure AI Document Intelligence
  ("prebuilt-read") when OCR_PROVIDER=azure_document_intelligence; otherwise the document is marked
  NOT_MACHINE_READABLE so the officer reads it (the customer is not blamed for it).
- Nothing here logs document text.
"""

import io
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from typing import Any
import httpx

log = logging.getLogger("insureflow.docread")

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG"
JPEG_MAGIC = b"\xff\xd8\xff"
MIN_CHARS_PER_PAGE = 40


@dataclass
class DocumentMeta:
    id: str
    owner_customer_id: str
    category: str
    filename: str
    content_type: str
    size_bytes: int
    status: str
    sha256: str | None = None


@dataclass
class ReadResult:
    pages: list[tuple[int, str]] = field(default_factory=list)  # (page number, text)
    method: str = "NONE"  # PDF_TEXT | OCR | NONE
    issue: str | None = None  # NOT_MACHINE_READABLE | UNREADABLE | TOO_LARGE | UNSUPPORTED_TYPE
    issue_detail: str | None = None
    ocr_confidence: float | None = None  # mean OCR word confidence when read by OCR
    pdf_info: dict[str, str] = field(default_factory=dict)  # producer / creator / dates of a PDF (no content)

    @property
    def readable(self) -> bool:
        return bool(self.pages) and self.issue is None


class DocumentSource(Protocol):
    def metadata(self, document_id: str) -> DocumentMeta: ...

    def content(self, document_id: str) -> bytes: ...


class DocumentServiceSource:
    """Reads files through document-service (`GET /api/v1/documents/{id}` and `/content`) with a service token."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def metadata(self, document_id: str) -> DocumentMeta:
        d = self.client.get(f"/api/v1/documents/{document_id}")
        return DocumentMeta(
            id=str(d["id"]),
            owner_customer_id=str(d["ownerCustomerId"]),
            category=d["category"],
            filename=d.get("originalFilename") or "document",
            content_type=d.get("contentType") or "application/octet-stream",
            size_bytes=int(d.get("sizeBytes") or 0),
            status=d.get("status") or "PENDING",
            sha256=d.get("sha256"),
        )

    def content(self, document_id: str) -> bytes:
        return bytes(self.client.get_bytes(f"/api/v1/documents/{document_id}/content"))


class OcrProvider(Protocol):
    name: str

    def read(self, data: bytes, content_type: str) -> list[tuple[int, str]]: ...


class OcrError(Exception):
    """OCR failed; the message is safe to show to staff."""


class AzureDocumentIntelligenceOcr:
    """Azure AI Document Intelligence prebuilt-read (REST 2024-11-30). PDFs, PNG and JPEG."""

    name = "azure_document_intelligence"
    API_VERSION = "2024-11-30"
    last_mean_confidence: float | None = None  # mean word confidence of the last read (0-1); low = blurred/poor scan

    def __init__(
        self,
        endpoint: str,
        key: str,
        *,
        timeout: float = 30.0,
        max_wait_seconds: float = 180.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not endpoint or not key:
            raise ValueError("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and AZURE_DOCUMENT_INTELLIGENCE_KEY are required for OCR")
        self.endpoint = endpoint.rstrip("/")
        self.client = httpx.Client(timeout=timeout, transport=transport, headers={"Ocp-Apim-Subscription-Key": key})
        self.max_wait = max_wait_seconds
        self.sleep = sleep

    def read(self, data: bytes, content_type: str) -> list[tuple[int, str]]:
        url = f"{self.endpoint}/documentintelligence/documentModels/prebuilt-read:analyze?api-version={self.API_VERSION}"
        try:
            r = self.client.post(url, content=data, headers={"Content-Type": content_type})
            if r.status_code != 202 or "operation-location" not in r.headers:
                raise OcrError(f"OCR request was rejected (HTTP {r.status_code})")
            op_url, waited, delay = r.headers["operation-location"], 0.0, 1.0
            while waited <= self.max_wait:
                self.sleep(delay)
                waited += delay
                poll = self.client.get(op_url)
                poll.raise_for_status()
                body = poll.json()
                if body.get("status") == "succeeded":
                    pages = body.get("analyzeResult", {}).get("pages", [])
                    conf = [w.get("confidence") for p in pages for w in p.get("words", []) if isinstance(w.get("confidence"), (int, float))]
                    self.last_mean_confidence = sum(conf) / len(conf) if conf else None
                    return [
                        (int(p.get("pageNumber", i + 1)), normalise("\n".join(ln.get("content", "") for ln in p.get("lines", []))))
                        for i, p in enumerate(pages)
                    ]
                if body.get("status") == "failed":
                    raise OcrError("OCR could not read the document")
                delay = min(delay * 2, 8.0)
            raise OcrError("OCR timed out")
        except httpx.HTTPError as exc:
            log.warning("Document Intelligence call failed: %s", type(exc).__name__)
            raise OcrError("OCR service is unavailable") from exc


def build_ocr(settings: Any) -> OcrProvider | None:
    if settings.ocr_provider == "azure_document_intelligence":
        return AzureDocumentIntelligenceOcr(
            settings.azure_document_intelligence_endpoint, settings.azure_document_intelligence_key.get_secret_value()
        )
    return None


_WS = re.compile(r"[ \t\f\v\xa0]+")
_BLANKS = re.compile(r"\n{3,}")


def normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "\n".join(_WS.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


def sniff(data: bytes) -> str | None:
    head = data[:1024].lstrip()
    if head.startswith(PDF_MAGIC):
        return "application/pdf"
    if data.startswith(PNG_MAGIC):
        return "image/png"
    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    return None


def pdf_text(data: bytes, max_pages: int) -> list[tuple[int, str]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("password-protected")
    pages = []
    for i, page in enumerate(reader.pages[:max_pages], start=1):
        try:
            pages.append((i, normalise(page.extract_text() or "")))
        except Exception:  # noqa: BLE001 - one broken page must not lose the rest
            pages.append((i, ""))
    return pages


_EDITORS = (
    "photoshop",
    "gimp",
    "canva",
    "paint",
    "ilovepdf",
    "smallpdf",
    "sejda",
    "pdfescape",
    "pdffiller",
    "pdf-xchange editor",
    "foxit phantompdf",
    "nitro",
    "inkscape",
    "affinity",
    "pixlr",
    "picsart",
)


def pdf_info(data: bytes) -> dict[str, str]:
    """Producer/creator and dates from a PDF's metadata (for edit-detection hints). Never the content."""
    try:
        from pypdf import PdfReader

        meta: Any = PdfReader(io.BytesIO(data), strict=False).metadata or {}
    except Exception:  # noqa: BLE001 - metadata is optional
        return {}
    out = {}
    for key, name in (("/Producer", "producer"), ("/Creator", "creator"), ("/CreationDate", "created"), ("/ModDate", "modified")):
        value = meta.get(key)
        if value:
            out[name] = str(value)[:120]
    return out


def edited_hint(info: dict[str, str]) -> str | None:
    """A reason to look closer when a PDF was produced or modified by an image/PDF editor, else None. A hint, not proof."""
    tool = " ".join(info.get(k, "") for k in ("producer", "creator")).lower()
    hit = next((e for e in _EDITORS if e in tool), None)
    if hit:
        return f"PDF was produced or edited with {hit.title()}"
    created, modified = info.get("created", ""), info.get("modified", "")
    if created[2:10].isdigit() and modified[2:10].isdigit() and modified[2:10] > created[2:10]:
        return "PDF was modified after it was created"
    return None


def read_document(data: bytes, ocr: OcrProvider | None, *, max_bytes: int, max_pages: int) -> ReadResult:
    if len(data) > max_bytes:
        return ReadResult(issue="TOO_LARGE", issue_detail=f"File is larger than {max_bytes // (1024 * 1024)} MB")
    kind = sniff(data)
    if kind is None:
        return ReadResult(issue="UNSUPPORTED_TYPE", issue_detail="Not a PDF, PNG or JPEG file")
    if kind == "application/pdf":
        try:
            pages = pdf_text(data, max_pages)
        except Exception:  # noqa: BLE001 - malformed / encrypted PDFs
            return ReadResult(issue="UNREADABLE", issue_detail="The PDF could not be opened (damaged or password-protected)")
        chars = sum(len(t) for _, t in pages)
        if pages and chars >= MIN_CHARS_PER_PAGE * max(1, min(len(pages), 3)) // 2:
            return ReadResult(pages=[(n, t) for n, t in pages if t], method="PDF_TEXT", pdf_info=pdf_info(data))
    # scanned PDF or photo: OCR
    if ocr is None:
        return ReadResult(issue="NOT_MACHINE_READABLE", issue_detail="Scanned document or photo; OCR is not configured")
    try:
        pages = [(n, t) for n, t in ocr.read(data, kind)[:max_pages] if t]
    except OcrError as exc:
        return ReadResult(issue="NOT_MACHINE_READABLE", issue_detail=str(exc))
    conf = getattr(ocr, "last_mean_confidence", None)
    info = pdf_info(data) if kind == "application/pdf" else {}
    if sum(len(t) for _, t in pages) < MIN_CHARS_PER_PAGE:
        return ReadResult(
            issue="UNREADABLE",
            issue_detail="Almost no text could be read (blurred, cropped or not a document)",
            ocr_confidence=conf,
            pdf_info=info,
        )
    return ReadResult(pages=pages, method="OCR", ocr_confidence=conf, pdf_info=info)
