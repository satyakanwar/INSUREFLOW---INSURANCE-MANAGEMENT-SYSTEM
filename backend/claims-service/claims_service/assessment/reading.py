"""Document reading moved to insureflow_common.docread (shared with customer-service, ADR-020). Re-exported here."""

from insureflow_common.docread import (
    JPEG_MAGIC,
    MIN_CHARS_PER_PAGE,
    PDF_MAGIC,
    PNG_MAGIC,
    AzureDocumentIntelligenceOcr,
    DocumentMeta,
    DocumentServiceSource,
    DocumentSource,
    OcrError,
    OcrProvider,
    ReadResult,
    build_ocr,
    normalise,
    pdf_text,
    read_document,
    sniff,
)

__all__ = [
    "JPEG_MAGIC",
    "MIN_CHARS_PER_PAGE",
    "PDF_MAGIC",
    "PNG_MAGIC",
    "AzureDocumentIntelligenceOcr",
    "DocumentMeta",
    "DocumentServiceSource",
    "DocumentSource",
    "OcrError",
    "OcrProvider",
    "ReadResult",
    "build_ocr",
    "normalise",
    "pdf_text",
    "read_document",
    "sniff",
]
