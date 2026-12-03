"""Word (.docx) text extraction for the knowledge base, with page numbers where Word recorded them.

A .docx file has no fixed pages. Word stores where pages broke the last time the file was laid out
(`<w:lastRenderedPageBreak/>`) and any manual page breaks (`<w:br w:type="page"/>`); we count those, so citations show the
page a reader sees in Word. Files saved by tools that write neither marker come out as one "page" (citations then say page 1).

Safety: the archive is read with zipfile size limits (zip-bomb guard) and XML is parsed with defusedxml (no entities).
"""

import io
import zipfile

from defusedxml import ElementTree

from .pdf_extract import MIN_TEXT_CHARS, ExtractionError, PageText, normalise

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 50 * 1024 * 1024  # uncompressed document.xml limit


def looks_like_docx(data: bytes) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, ValueError):
        return False
    return "word/document.xml" in names and "[Content_Types].xml" in names


def extract_docx_pages(data: bytes, max_pages: int = 1000) -> list[PageText]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise ExtractionError("The Word document is too large to index")
            xml = z.read(info)
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ExtractionError("The file is not a readable Word (.docx) document") from exc
    except RuntimeError as exc:  # encrypted archive
        raise ExtractionError("The Word document is password-protected") from exc
    try:
        root = ElementTree.fromstring(xml)
    except Exception as exc:
        raise ExtractionError("The Word document could not be parsed") from exc

    pages: list[list[str]] = [[]]
    body = root.find(f"{_W}body")
    if body is None:
        raise ExtractionError("The Word document has no body")
    for para in body.iter(f"{_W}p"):
        parts: list[str] = []
        for el in para.iter():
            if el.tag == f"{_W}lastRenderedPageBreak" or (el.tag == f"{_W}br" and el.get(f"{_W}type") == "page"):
                if parts:
                    pages[-1].append("".join(parts))
                    parts = []
                if pages[-1]:
                    pages.append([])
            elif el.tag == f"{_W}t" and el.text:
                parts.append(el.text)
            elif el.tag == f"{_W}tab":
                parts.append(" ")
            elif el.tag == f"{_W}br":
                parts.append("\n")
        if parts:
            pages[-1].append("".join(parts))
        if len(pages) > max_pages:
            raise ExtractionError(f"The document has more than {max_pages} pages")
    out = [PageText(i, normalise("\n".join(lines))) for i, lines in enumerate(pages, start=1)]
    out = [p for p in out if p.text]
    if sum(len(p.text) for p in out) < MIN_TEXT_CHARS:
        raise ExtractionError("No text could be extracted from this Word document")
    return out
