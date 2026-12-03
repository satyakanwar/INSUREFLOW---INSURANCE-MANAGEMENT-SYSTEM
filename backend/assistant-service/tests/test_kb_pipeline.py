"""Unit tests for the ingestion building blocks: PDF extraction, chunking, embeddings, Azure AI Search, blob storage, OCR,
retries. Azure clients are fakes; nothing here touches the network. Rule IDs: specs/business-rules.md (BR-KB)."""

import json
from itertools import pairwise
from typing import Any

import httpx
import pytest

from assistant_service.blobstore import AzureBlobStore, BlobStoreError, LocalBlobStore
from assistant_service.chunking import chunk_pages
from assistant_service.config import Settings
from assistant_service.embeddings import AzureOpenAIEmbedder, EmbeddingError
from assistant_service.ocr import AzureDocumentIntelligenceOcr, build_ocr
from assistant_service.pdf_extract import ExtractionError, NoTextLayerError, PageText, extract_pages, looks_like_pdf
from assistant_service.retry import with_retries
from assistant_service.search_index import (
    CUSTOMER_AUDIENCES,
    STAFF_AUDIENCES,
    AzureSearchBackend,
    ChunkRecord,
    SearchBackendError,
    audience_filter,
    odata_str,
)

from .kb_helpers import POLICY_PAGES, FakeContainer, FakeEmbeddings, FakeIndexClient, FakeSearchClient, make_pdf, make_scanned_pdf

# ---------------------------------------------------------------- PDF extraction (BR-KB-04)


def test_extracts_text_per_page_with_real_page_numbers() -> None:
    pages = extract_pages(make_pdf(POLICY_PAGES))
    assert [p.page for p in pages] == [1, 2, 3]
    assert "36 months" in pages[1].text and "discharge summary" in pages[2].text


def test_rejects_non_pdf_and_damaged_files() -> None:
    assert not looks_like_pdf(b"MZ\x90\x00 not a pdf")
    with pytest.raises(ExtractionError, match="not a PDF"):
        extract_pages(b"hello world")
    with pytest.raises(ExtractionError):
        extract_pages(b"%PDF-1.7\n garbage that is not a pdf body")


def test_scanned_pdf_is_not_treated_as_success() -> None:
    with pytest.raises(NoTextLayerError, match="OCR"):
        extract_pages(make_scanned_pdf())


def test_page_limit() -> None:
    with pytest.raises(ExtractionError, match="limit is 2"):
        extract_pages(make_pdf(POLICY_PAGES), max_pages=2)


# ---------------------------------------------------------------- chunking


def test_chunks_respect_size_overlap_and_page_boundaries() -> None:
    long = " ".join(f"Clause {i} explains the hospitalisation benefit limits clearly." for i in range(80))
    chunks = chunk_pages([PageText(1, long), PageText(2, "Exclusions apply to cosmetic surgery.")], size=300, overlap=60)
    assert all(len(c.text) <= 300 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    page1 = [c for c in chunks if c.page == 1]
    assert len(page1) > 3
    for a, b in pairwise(page1):  # each chunk starts with the tail of the previous one
        tail = a.text[-40:].split(" ", 1)[1]
        assert tail in b.text
    assert chunks[-1].page == 2 and chunks[-1].text == "Exclusions apply to cosmetic surgery."
    assert not any("Exclusions" in c.text for c in page1)  # never crosses pages


def test_chunking_hard_splits_a_giant_token_and_validates_args() -> None:
    chunks = chunk_pages([PageText(1, "x" * 1000)], size=300, overlap=0)
    assert [len(c.text) for c in chunks] == [300, 300, 300, 100]
    with pytest.raises(ValueError):
        chunk_pages([], size=100, overlap=100)


def test_empty_pages_make_no_chunks() -> None:
    assert chunk_pages([PageText(1, ""), PageText(2, "   ")]) == []


# ---------------------------------------------------------------- embeddings (BR-KB-05)


def _client(emb: FakeEmbeddings) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(embeddings=emb)


def test_embeddings_are_batched_ordered_and_sized() -> None:
    emb = FakeEmbeddings()
    e = AzureOpenAIEmbedder(_client(emb), "text-embedding-3-small", dimensions=8, batch_size=2)
    vectors = e.embed(["a", "bb", "ccc", "dddd", "eeeee"])
    assert [len(b) for b in emb.batches] == [2, 2, 1]
    assert all(k["model"] == "text-embedding-3-small" and k["dimensions"] == 8 for k in emb.kwargs)
    assert [v[0] for v in vectors] == [1.0, 2.0, 3.0, 4.0, 5.0]  # sorted back into input order
    assert e.model_id == "text-embedding-3-small:8"


def test_embedding_dimension_mismatch_is_refused() -> None:
    e = AzureOpenAIEmbedder(_client(FakeEmbeddings(wrong_dims=1536)), "emb", dimensions=8)
    with pytest.raises(EmbeddingError, match="1536 dimensions but EMBEDDING_DIMENSIONS is 8"):
        e.embed(["x"])


def test_embedder_needs_a_deployment() -> None:
    with pytest.raises(ValueError):
        AzureOpenAIEmbedder(_client(FakeEmbeddings()), "", dimensions=8)


def test_settings_validate_knowledge_configuration() -> None:
    s = Settings(_env_file=None, search_backend="azure_search")  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="AZURE_SEARCH_ENDPOINT"):
        s.assert_knowledge_config()
    s = Settings(_env_file=None, chunk_size_chars=100, chunk_overlap_chars=100)  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="CHUNK_OVERLAP"):
        s.assert_knowledge_config()
    s = Settings(_env_file=None, app_env="prod", database_url="postgresql://x")  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="KNOWLEDGE_STORAGE=local is not allowed in prod"):
        s.assert_knowledge_config()


def test_chat_deployment_env_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_CHAT_DEPLOYMENT", "gpt-chat")
    assert Settings(_env_file=None).azure_openai_deployment == "gpt-chat"  # type: ignore[call-arg]
    monkeypatch.delenv("AZURE_OPENAI_CHAT_DEPLOYMENT")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "legacy-name")
    assert Settings(_env_file=None).azure_openai_deployment == "legacy-name"  # type: ignore[call-arg]


# ---------------------------------------------------------------- Azure AI Search (hybrid)


def _record(i: int, revision: int = 1, doc: str = "doc-1") -> ChunkRecord:
    return ChunkRecord(
        f"{doc}_r{revision}_{i:04d}", doc, revision, i, 1 + i, f"text {i}", "Policy", "POLICY_WORDING", "CUSTOMER", "FAM-SHIELD"
    )


def _backend(
    results: list[dict[str, Any]] | None = None, existing_dims: int | None = None
) -> tuple[AzureSearchBackend, FakeSearchClient, FakeEmbeddings]:
    emb = FakeEmbeddings()
    search = FakeSearchClient(results)
    backend = AzureSearchBackend(search, FakeIndexClient(existing_dims), "kb", AzureOpenAIEmbedder(_client(emb), "emb", 8), min_score=0.02)
    return backend, search, emb


def test_index_uploads_embedded_records_with_metadata() -> None:
    backend, search, emb = _backend()
    backend.index([_record(0), _record(1)])
    doc = search.docs["doc-1_r1_0000"]
    assert doc["contentVector"] == [float(len("Policy\ntext 0") % 7)] * 8
    assert doc["audience"] == "CUSTOMER" and doc["planCode"] == "FAM-SHIELD" and doc["embeddingModel"] == "emb:8"
    assert doc["page"] == 1 and doc["revision"] == 1


def test_hybrid_query_filters_audience_and_embedding_model_and_score() -> None:
    results = [
        {"id": "a", "documentId": "d", "revision": 1, "page": 3, "content": "c1", "@search.score": 0.03},
        {"id": "b", "documentId": "d", "revision": 1, "page": 4, "content": "c2", "@search.score": 0.01},  # below threshold
    ]
    backend, search, _ = _backend(results)
    hits = backend.search("waiting period?", CUSTOMER_AUDIENCES, 5)
    assert [h.chunk_id for h in hits] == ["a"] and hits[0].page == 3
    call = search.search_calls[-1]
    assert call["search_text"] == "waiting period?"  # keyword half of the hybrid query
    vq = call["vector_queries"][0]
    assert vq.fields == "contentVector" and len(vq.vector) == 8  # vector half, same embedding model as indexing
    assert call["filter"] == "search.in(audience, 'ALL,CUSTOMER', ',') and embeddingModel eq 'emb:8'"


def test_audience_filters() -> None:
    assert audience_filter(CUSTOMER_AUDIENCES) == "search.in(audience, 'ALL,CUSTOMER', ',')"
    assert audience_filter(STAFF_AUDIENCES) == "search.in(audience, 'ALL,CUSTOMER,STAFF', ',')"
    assert odata_str("O'Brien") == "'O''Brien'"


def test_delete_document_variants() -> None:
    backend, search, _ = _backend()
    backend.index([_record(0, 1), _record(1, 1), _record(0, 2), _record(0, 1, doc="other")])
    backend.delete_document("doc-1", keep_revision=2)
    assert set(search.docs) == {"doc-1_r2_0000", "other_r1_0000"}
    backend.delete_document("doc-1", only_revision=2)
    assert set(search.docs) == {"other_r1_0000"}
    backend.delete_document("other")
    assert search.docs == {}


def test_ensure_ready_creates_index_or_rejects_wrong_vector_size() -> None:
    backend, _, _ = _backend()
    backend.ensure_ready()
    created = backend.index_client.created[0]
    vec = next(f for f in created.fields if f.name == "contentVector")
    assert vec.vector_search_dimensions == 8
    assert {f.name for f in created.fields} >= {"id", "documentId", "revision", "page", "content", "audience", "planCode", "embeddingModel"}
    mismatched, _, _ = _backend(existing_dims=1536)
    with pytest.raises(SearchBackendError, match="vector size 1536 but EMBEDDING_DIMENSIONS is 8"):
        mismatched.ensure_ready()


def test_search_embedding_failure_is_a_search_error() -> None:
    backend = AzureSearchBackend(
        FakeSearchClient(), FakeIndexClient(), "kb", AzureOpenAIEmbedder(_client(FakeEmbeddings(wrong_dims=3)), "emb", 8)
    )
    with pytest.raises(SearchBackendError):
        backend.search("q", CUSTOMER_AUDIENCES, 3)


# ---------------------------------------------------------------- blob storage (private)


def test_local_blob_store_round_trip_and_path_safety(tmp_path: Any) -> None:
    store = LocalBlobStore(str(tmp_path))
    store.put("abc/v1-x.pdf", b"%PDF-1", "application/pdf")
    assert store.get("abc/v1-x.pdf") == b"%PDF-1"
    store.delete("abc/v1-x.pdf")
    store.delete("abc/v1-x.pdf")  # idempotent
    with pytest.raises(BlobStoreError):
        store.get("abc/v1-x.pdf")
    with pytest.raises(ValueError):
        store.put("../escape.pdf", b"x", "application/pdf")


def test_azure_blob_store_round_trip_and_missing_blobs() -> None:
    container = FakeContainer()
    store = AzureBlobStore(container)
    store.put("d/v1.pdf", b"%PDF-1", "application/pdf")
    assert store.get("d/v1.pdf") == b"%PDF-1"
    store.delete("d/v1.pdf")
    store.delete("d/v1.pdf")  # missing blob: not an error
    with pytest.raises(BlobStoreError, match="missing"):
        store.get("d/v1.pdf")


# ---------------------------------------------------------------- OCR extension point


def test_ocr_adapter_polls_and_returns_pages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert request.headers["Ocp-Apim-Subscription-Key"] == "k"
            return httpx.Response(202, headers={"operation-location": "https://di.example/op/1"})
        body = {
            "status": "succeeded",
            "analyzeResult": {"pages": [{"pageNumber": 1, "lines": [{"content": "Scanned"}, {"content": "policy text"}]}]},
        }
        return httpx.Response(200, content=json.dumps(body))

    ocr = AzureDocumentIntelligenceOcr("https://di.example", "k", transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    assert ocr.extract_pages(b"%PDF-") == [PageText(1, "Scanned\npolicy text")]


def test_ocr_selection() -> None:
    assert build_ocr("none", "", "") is None
    with pytest.raises(ValueError):
        build_ocr("azure_document_intelligence", "", "")
    with pytest.raises(RuntimeError):
        build_ocr("tesseract", "", "")


# ---------------------------------------------------------------- retries


def test_retries_with_exponential_backoff() -> None:
    calls, waits = [], []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("blip")
        return "ok"

    assert with_retries(flaky, attempts=3, base_delay=1.0, retry_on=(ConnectionError,), sleep=waits.append) == "ok"
    assert len(waits) == 2 and 0.5 <= waits[0] <= 1.0 and 1.0 <= waits[1] <= 2.0
    with pytest.raises(ConnectionError):
        with_retries(lambda: (_ for _ in ()).throw(ConnectionError("down")), attempts=2, retry_on=(ConnectionError,), sleep=lambda _s: None)
