"""OCR extension point for scanned PDFs (no text layer).

By default (OCR_PROVIDER=none) a scanned PDF FAILS ingestion with a clear message: an empty extraction is never treated as
success (BR-KB-04). Setting OCR_PROVIDER=azure_document_intelligence sends such files to the Azure AI Document
Intelligence "prebuilt-read" model (REST API 2024-11-30) and indexes the recognised text page by page.

To plug in another engine, implement `OcrProvider.extract_pages` and return it from `build_ocr`.

Status: the Azure Document Intelligence adapter is unit-tested against a mocked HTTP transport only; it has not been run
against a live Azure resource in this repository.
"""

import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from .pdf_extract import ExtractionError, PageText, normalise

log = logging.getLogger("assistant.ocr")


class OcrProvider(Protocol):
    name: str

    def extract_pages(self, data: bytes) -> list[PageText]: ...


class AzureDocumentIntelligenceOcr:
    name = "azure_document_intelligence"
    API_VERSION = "2024-11-30"

    def __init__(
        self,
        endpoint: str,
        key: str,
        *,
        timeout: float = 30.0,
        max_wait_seconds: float = 300.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not endpoint or not key:
            raise ValueError("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and AZURE_DOCUMENT_INTELLIGENCE_KEY are required for OCR")
        self.endpoint = endpoint.rstrip("/")
        self.client = httpx.Client(timeout=timeout, transport=transport, headers={"Ocp-Apim-Subscription-Key": key})
        self.max_wait = max_wait_seconds
        self.sleep = sleep

    def extract_pages(self, data: bytes) -> list[PageText]:
        url = f"{self.endpoint}/documentintelligence/documentModels/prebuilt-read:analyze?api-version={self.API_VERSION}"
        try:
            r = self.client.post(url, content=data, headers={"Content-Type": "application/pdf"})
            if r.status_code != 202 or "operation-location" not in r.headers:
                raise ExtractionError(f"OCR request was rejected (HTTP {r.status_code})")
            op_url = r.headers["operation-location"]
            waited, delay = 0.0, 1.0
            while waited <= self.max_wait:
                self.sleep(delay)
                waited += delay
                poll = self.client.get(op_url)
                poll.raise_for_status()
                body = poll.json()
                status = body.get("status")
                if status == "succeeded":
                    return self._pages(body)
                if status == "failed":
                    raise ExtractionError("OCR could not read the document")
                delay = min(delay * 2, 10.0)
            raise ExtractionError("OCR timed out")
        except httpx.HTTPError as exc:
            log.warning("Document Intelligence call failed: %s", type(exc).__name__)
            raise ExtractionError("OCR service is unavailable") from exc

    @staticmethod
    def _pages(body: dict[str, Any]) -> list[PageText]:
        pages: list[PageText] = []
        for p in body.get("analyzeResult", {}).get("pages", []):
            text = "\n".join(line.get("content", "") for line in p.get("lines", []))
            pages.append(PageText(int(p.get("pageNumber", len(pages) + 1)), normalise(text)))
        if not any(p.text for p in pages):
            raise ExtractionError("OCR found no text in the document")
        return pages


def build_ocr(provider: str, endpoint: str, key: str, timeout: float = 30.0) -> OcrProvider | None:
    if provider == "azure_document_intelligence":
        return AzureDocumentIntelligenceOcr(endpoint, key, timeout=timeout)
    if provider not in ("", "none"):
        raise RuntimeError(f"Unknown OCR_PROVIDER {provider!r}; use none or azure_document_intelligence")
    return None
