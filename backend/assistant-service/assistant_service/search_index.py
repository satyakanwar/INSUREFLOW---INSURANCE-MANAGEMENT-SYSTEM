"""Search backends for knowledge chunks (ADR-017), selected by SEARCH_BACKEND.

- `LocalSearchBackend` (dev/tests): BM25 over the chunks stored in assistant_db. Keyword only, no embeddings.
- `AzureSearchBackend`: Azure AI Search hybrid query (BM25 keyword + HNSW vector, fused by RRF), filtered by audience and
  by embedding model so vectors from different models are never mixed.

Either way the caller re-checks every hit against the database (`authorise_hits` in rag.py): the index is a cache and
never the authority on who may see a document.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .embeddings import Embedder, EmbeddingError
from .models import KnowledgeChunk, KnowledgeDocument
from .retrieval import Bm25Index, Chunk, tokenize

log = logging.getLogger("assistant.search")

CUSTOMER_AUDIENCES = frozenset({"CUSTOMER", "ALL"})
STAFF_AUDIENCES = frozenset({"CUSTOMER", "STAFF", "ALL"})


class SearchBackendError(Exception):
    """Search/indexing failure. The message is safe to show to staff."""


@dataclass(frozen=True)
class ChunkRecord:
    id: str
    document_id: str
    revision: int
    chunk_index: int
    page: int
    content: str
    title: str
    document_type: str
    audience: str
    plan_code: str | None


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    document_id: str
    revision: int
    page: int
    content: str
    score: float


class SearchBackend(Protocol):
    name: str

    @property
    def model_id(self) -> str:
        """Stored on each document as `embedding_model`."""
        ...

    def ensure_ready(self) -> None: ...

    def index(self, records: list[ChunkRecord]) -> None: ...

    def delete_document(self, document_id: str, *, keep_revision: int | None = None, only_revision: int | None = None) -> None:
        """Remove a document's chunks from the index: all, all but `keep_revision`, or only `only_revision`."""
        ...

    def search(self, query: str, audiences: frozenset[str], top_k: int) -> list[SearchHit]: ...


# --------------------------------------------------------------------------------------------------------------------
# Local: BM25 over assistant_db
# --------------------------------------------------------------------------------------------------------------------


class LocalSearchBackend:
    """Keyword search over live chunks in PostgreSQL. The in-memory index is rebuilt when the set of live documents changes."""

    name = "local"
    model_id = "bm25"

    def __init__(self, session_factory: Callable[[], Session], min_score: float = 1.0) -> None:
        self.session_factory = session_factory
        self.min_score = min_score
        self._lock = threading.Lock()
        self._signature: tuple[Any, ...] | None = None
        self._index = Bm25Index([])
        self._meta: dict[str, tuple[str, int, int]] = {}  # chunk id -> (document id, revision, page)

    def ensure_ready(self) -> None:
        return None

    def index(self, records: list[ChunkRecord]) -> None:
        return None  # chunks are already in assistant_db; the next search sees the new signature and rebuilds

    def delete_document(self, document_id: str, *, keep_revision: int | None = None, only_revision: int | None = None) -> None:
        return None  # chunk rows are deleted by the ingestion service in the same transaction as the document change

    def _live_signature(self, s: Session) -> tuple[Any, ...]:
        row = s.execute(
            select(func.count(KnowledgeDocument.id), func.max(KnowledgeDocument.indexed_at), func.max(KnowledgeDocument.updated_at)).where(
                KnowledgeDocument.indexed_revision.is_not(None), KnowledgeDocument.status != "DELETING"
            )
        ).one()
        return tuple(row)

    def _rebuild(self, s: Session) -> None:
        rows = s.execute(
            select(KnowledgeChunk, KnowledgeDocument.title, KnowledgeDocument.audience)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(
                KnowledgeDocument.indexed_revision.is_not(None),
                KnowledgeDocument.status != "DELETING",
                KnowledgeChunk.revision == KnowledgeDocument.indexed_revision,
            )
        ).all()
        chunks, meta = [], {}
        for ch, title, audience in rows:
            chunks.append(
                Chunk(
                    id=ch.id,
                    title=title,
                    source=str(ch.document_id),
                    text=ch.content,
                    tokens=tuple(tokenize(f"{title} {ch.content}")),
                    audience=audience,
                )
            )
            meta[ch.id] = (str(ch.document_id), ch.revision, ch.page)
        self._index, self._meta = Bm25Index(chunks), meta
        log.info("Local knowledge index rebuilt: %d chunks", len(chunks))

    def search(self, query: str, audiences: frozenset[str], top_k: int) -> list[SearchHit]:
        with self.session_factory() as s:
            sig = self._live_signature(s)
            if sig != self._signature:
                with self._lock:
                    if sig != self._signature:
                        self._rebuild(s)
                        self._signature = sig
        hits = self._index.search(query, k=top_k, min_score=self.min_score, audiences=audiences)
        out = []
        for h in hits:
            doc_id, revision, page = self._meta[h.chunk.id]
            out.append(SearchHit(h.chunk.id, doc_id, revision, page, h.chunk.text, h.score))
        return out


# --------------------------------------------------------------------------------------------------------------------
# Azure AI Search: hybrid keyword + vector
# --------------------------------------------------------------------------------------------------------------------

VECTOR_FIELD = "contentVector"
_SELECT = ["id", "documentId", "revision", "page", "content"]


def odata_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def audience_filter(audiences: frozenset[str]) -> str:
    return f"search.in(audience, {odata_str(','.join(sorted(audiences)))}, ',')"


def index_definition(name: str, dimensions: int) -> Any:
    from azure.search.documents.indexes.models import (
        HnswAlgorithmConfiguration,
        SearchableField,
        SearchField,
        SearchFieldDataType,
        SearchIndex,
        SimpleField,
        VectorSearch,
        VectorSearchProfile,
    )

    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=True),
        SimpleField(name="documentId", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="revision", type=SearchFieldDataType.Int32, filterable=True),
        SimpleField(name="chunkIndex", type=SearchFieldDataType.Int32, sortable=True),
        SimpleField(name="page", type=SearchFieldDataType.Int32),
        SearchableField(name="title", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
        SearchableField(name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
        SimpleField(name="documentType", type=SearchFieldDataType.String, filterable=True, facetable=True),
        SimpleField(name="audience", type=SearchFieldDataType.String, filterable=True, facetable=True),
        SimpleField(name="planCode", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="embeddingModel", type=SearchFieldDataType.String, filterable=True),
        SearchField(
            name=VECTOR_FIELD,
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=dimensions,
            vector_search_profile_name="kb-vector-profile",
        ),
    ]
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="kb-hnsw")],
        profiles=[VectorSearchProfile(name="kb-vector-profile", algorithm_configuration_name="kb-hnsw")],
    )
    return SearchIndex(name=name, fields=fields, vector_search=vector_search)


class AzureSearchBackend:
    def __init__(
        self,
        search_client: Any,
        index_client: Any,
        index_name: str,
        embedder: Embedder,
        min_score: float = 0.01,
        upload_batch_size: int = 100,
    ) -> None:
        self.search_client = search_client
        self.index_client = index_client
        self.index_name = index_name
        self.embedder = embedder
        self.min_score = min_score
        self.upload_batch_size = upload_batch_size
        self.name = "azure_search"

    @property
    def model_id(self) -> str:
        return self.embedder.model_id

    @classmethod
    def from_settings(cls, s: Any, embedder: Embedder) -> "AzureSearchBackend":  # pragma: no cover - needs Azure
        from azure.search.documents import SearchClient
        from azure.search.documents.indexes import SearchIndexClient

        if s.azure_search_admin_key:
            from azure.core.credentials import AzureKeyCredential

            cred: Any = AzureKeyCredential(s.azure_search_admin_key)
        else:
            from azure.identity import DefaultAzureCredential

            cred = DefaultAzureCredential()
        opts = {"retry_total": s.azure_max_retries, "connection_timeout": 10, "read_timeout": s.azure_timeout_seconds}
        return cls(
            SearchClient(s.azure_search_endpoint, s.azure_search_index_name, cred, **opts),
            SearchIndexClient(s.azure_search_endpoint, cred, **opts),
            s.azure_search_index_name,
            embedder,
            s.azure_search_min_score,
        )

    def ensure_ready(self) -> None:
        """Create the index if missing; refuse to run if its vector size differs from EMBEDDING_DIMENSIONS."""
        from azure.core.exceptions import AzureError, ResourceNotFoundError

        try:
            existing = self.index_client.get_index(self.index_name)
        except ResourceNotFoundError:
            existing = None
        except AzureError as exc:
            raise SearchBackendError("Azure AI Search is unavailable") from exc
        if existing is not None:
            field = next((f for f in existing.fields if f.name == VECTOR_FIELD), None)
            dims = getattr(field, "vector_search_dimensions", None) if field else None
            if dims != self.embedder.dimensions:
                raise SearchBackendError(
                    f"Index {self.index_name!r} has vector size {dims} but EMBEDDING_DIMENSIONS is {self.embedder.dimensions}. "
                    "Create a new index (AZURE_SEARCH_INDEX_NAME) and re-index all documents; see RAG_IMPLEMENTATION.md."
                )
            return
        try:
            self.index_client.create_index(index_definition(self.index_name, self.embedder.dimensions))
            log.info("Created Azure AI Search index %s (%d dims)", self.index_name, self.embedder.dimensions)
        except AzureError as exc:
            raise SearchBackendError("Could not create the Azure AI Search index") from exc

    def index(self, records: list[ChunkRecord]) -> None:
        from azure.core.exceptions import AzureError

        if not records:
            return
        vectors = self.embedder.embed([f"{r.title}\n{r.content}" for r in records])  # EmbeddingError propagates
        docs = [
            {
                "id": r.id,
                "documentId": r.document_id,
                "revision": r.revision,
                "chunkIndex": r.chunk_index,
                "page": r.page,
                "title": r.title,
                "content": r.content,
                "documentType": r.document_type,
                "audience": r.audience,
                "planCode": r.plan_code,
                "embeddingModel": self.embedder.model_id,
                VECTOR_FIELD: v,
            }
            for r, v in zip(records, vectors, strict=True)
        ]
        for start in range(0, len(docs), self.upload_batch_size):
            batch = docs[start : start + self.upload_batch_size]
            try:
                results = self.search_client.merge_or_upload_documents(documents=batch)
            except AzureError as exc:
                raise SearchBackendError("Uploading chunks to Azure AI Search failed") from exc
            failed = [r for r in results if not r.succeeded]
            if failed:
                raise SearchBackendError(f"Azure AI Search rejected {len(failed)} of {len(batch)} chunks")

    def _ids_for(self, document_id: str, keep_revision: int | None, only_revision: int | None) -> list[str]:
        flt = f"documentId eq {odata_str(document_id)}"
        if keep_revision is not None:
            flt += f" and revision ne {int(keep_revision)}"
        if only_revision is not None:
            flt += f" and revision eq {int(only_revision)}"
        return [r["id"] for r in self.search_client.search(search_text="*", filter=flt, select=["id"], top=1000)]

    def delete_document(self, document_id: str, *, keep_revision: int | None = None, only_revision: int | None = None) -> None:
        from azure.core.exceptions import AzureError

        try:
            while True:  # page until nothing is left (deletes become visible within seconds)
                ids = self._ids_for(document_id, keep_revision, only_revision)
                if not ids:
                    return
                for start in range(0, len(ids), self.upload_batch_size):
                    self.search_client.delete_documents(documents=[{"id": i} for i in ids[start : start + self.upload_batch_size]])
                if len(ids) < 1000:
                    return
        except AzureError as exc:
            raise SearchBackendError("Removing chunks from Azure AI Search failed") from exc

    def search(self, query: str, audiences: frozenset[str], top_k: int) -> list[SearchHit]:
        from azure.core.exceptions import AzureError
        from azure.search.documents.models import VectorizedQuery

        try:
            vector = self.embedder.embed([query])[0]
        except EmbeddingError as exc:
            raise SearchBackendError(str(exc)) from exc
        flt = f"{audience_filter(audiences)} and embeddingModel eq {odata_str(self.embedder.model_id)}"
        try:
            results = self.search_client.search(
                search_text=query,
                vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=max(top_k * 2, 10), fields=VECTOR_FIELD)],
                filter=flt,
                select=_SELECT,
                top=top_k,
            )
            hits = []
            for r in results:
                score = float(r.get("@search.score", 0.0))
                if score < self.min_score:
                    continue
                hits.append(SearchHit(r["id"], r["documentId"], int(r["revision"]), int(r["page"]), r["content"], score))
            return hits
        except AzureError as exc:
            log.warning("Azure AI Search query failed: %s", type(exc).__name__)
            raise SearchBackendError("Search is unavailable") from exc


def build_search_backend(s: Any, session_factory: Callable[[], Session]) -> SearchBackend:
    if s.search_backend == "azure_search":  # pragma: no cover - needs Azure
        from .embeddings import build_embedder

        return AzureSearchBackend.from_settings(s, build_embedder(s))
    return LocalSearchBackend(session_factory, s.local_search_min_score)
