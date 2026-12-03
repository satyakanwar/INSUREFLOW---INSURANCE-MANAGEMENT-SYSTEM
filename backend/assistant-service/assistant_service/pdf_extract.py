"""PDF text extraction, page by page, so every chunk keeps its real page number for citations."""

import io
import logging
import re
from dataclasses import dataclass

log = logging.getLogger("assistant.pdf")

PDF_MAGIC = b"%PDF-"
MIN_TEXT_CHARS = 40  # fewer extractable characters than this in the whole file = no usable text layer (scanned PDF)


@dataclass(frozen=True)
class PageText:
    page: int  # 1-based
    text: str


class ExtractionError(Exception):
    """Extraction failed. The message is safe to show to staff."""


class NoTextLayerError(ExtractionError):
    """The PDF has no extractable text (typically a scanned document). OCR is needed (see ocr.py)."""


def looks_like_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(PDF_MAGIC)


_WS = re.compile(r"[ \t\f\v\xa0]+")
_BLANKS = re.compile(r"\n{3,}")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")


def normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)  # re-join words hyphenated across lines
    text = "\n".join(_WS.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


def extract_pages(data: bytes, max_pages: int = 1000) -> list[PageText]:
    """Text of each page. Raises ExtractionError for unreadable/encrypted/oversized files, NoTextLayerError for scans."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not looks_like_pdf(data):
        raise ExtractionError("The file is not a PDF")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise ExtractionError("The PDF is password-protected")
            except ExtractionError:
                raise
            except Exception as exc:
                raise ExtractionError("The PDF is password-protected") from exc
        count = len(reader.pages)
        if count == 0:
            raise ExtractionError("The PDF has no pages")
        if count > max_pages:
            raise ExtractionError(f"The PDF has {count} pages; the limit is {max_pages}")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                raw = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - one damaged page should not lose the whole document
                log.warning("Could not extract text from page %d", i)
                raw = ""
            pages.append(PageText(i, normalise(raw)))
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise ExtractionError("The PDF could not be read (it may be damaged)") from exc
    if sum(len(p.text) for p in pages) < MIN_TEXT_CHARS:
        raise NoTextLayerError(
            "No extractable text found. The PDF looks scanned; enable OCR (OCR_PROVIDER=azure_document_intelligence) "
            "or upload a PDF with a text layer."
        )
    return pages


def page_count(data: bytes) -> int | None:
    try:
        from pypdf import PdfReader

        return len(PdfReader(io.BytesIO(data), strict=False).pages)
    except Exception:  # noqa: BLE001 - informational only; None means unknown
        return None
