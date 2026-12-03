"""Test helpers for the knowledge base: PDF builders and fakes for Azure clients (no network)."""

import io
import uuid
from types import SimpleNamespace
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def make_pdf(pages: list[str]) -> bytes:
    """A real PDF with one text page per entry (lines split on newlines)."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for text in pages:
        y = 800
        for line in text.split("\n"):
            c.drawString(40, y, line)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


def make_scanned_pdf() -> bytes:
    """A PDF whose page has only graphics (no text layer), like a scan."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.rect(50, 50, 400, 600, fill=1)
    c.showPage()
    c.save()
    return buf.getvalue()


POLICY_PAGES = [
    "FamilyShield Floater - Policy Wording\nSection 1. Hospitalisation cover.\n"
    "In-patient hospitalisation is covered up to the sum insured for stays longer than 24 hours.\n"
    "Room rent is covered up to 1% of the sum insured per day.",
    "Section 4. Waiting periods.\nPre-existing diseases are covered after a waiting period of 36 months of continuous cover.\n"
    "Specified illnesses such as cataract have a waiting period of 24 months.",
    "Section 7. Claims procedure.\nTo file a claim submit the claim form, original hospital bills, the discharge summary\n"
    "and investigation reports within 30 days of discharge.",
]

STAFF_PAGES = [
    "Underwriting manual (staff only).\n"
    "Internal loading guideline: applicants with diabetes receive a loading review by a senior underwriter.",
]


class FakeContainer:
    """Minimal azure.storage.blob ContainerClient double."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def upload_blob(self, name: str, data: bytes, overwrite: bool = False, content_settings: Any = None) -> None:
        self.blobs[name] = data

    def download_blob(self, name: str) -> Any:
        from azure.core.exceptions import ResourceNotFoundError

        if name not in self.blobs:
            raise ResourceNotFoundError("missing")
        return SimpleNamespace(readall=lambda: self.blobs[name])

    def delete_blob(self, name: str, delete_snapshots: str | None = None) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        if name not in self.blobs:
            raise ResourceNotFoundError("missing")
        del self.blobs[name]


class FakeEmbeddings:
    """openai client.embeddings double: deterministic vectors of the requested size; records batch sizes."""

    def __init__(self, dims: int = 8, wrong_dims: int | None = None) -> None:
        self.dims = dims
        self.wrong_dims = wrong_dims
        self.batches: list[list[str]] = []
        self.kwargs: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.kwargs.append(kwargs)
        batch = kwargs["input"]
        self.batches.append(batch)
        n = self.wrong_dims or kwargs.get("dimensions", self.dims)
        data = [SimpleNamespace(index=i, embedding=[float(len(t) % 7)] * n) for i, t in enumerate(batch)]
        return SimpleNamespace(data=list(reversed(data)))  # out of order on purpose: the embedder must sort by index


class FakeSearchClient:
    """azure.search.documents.SearchClient double with just enough filtering for the backend's queries."""

    def __init__(self, results: list[dict[str, Any]] | None = None) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.search_calls: list[dict[str, Any]] = []
        self.results = results

    def merge_or_upload_documents(self, documents: list[dict[str, Any]]) -> list[Any]:
        for d in documents:
            self.docs[d["id"]] = d
        return [SimpleNamespace(succeeded=True) for _ in documents]

    def delete_documents(self, documents: list[dict[str, Any]]) -> list[Any]:
        for d in documents:
            self.docs.pop(d["id"], None)
        return [SimpleNamespace(succeeded=True) for _ in documents]

    def search(self, search_text: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.search_calls.append({"search_text": search_text, **kwargs})
        flt = kwargs.get("filter", "")
        if search_text == "*":  # id listing for deletes: documentId eq '...' [and revision ne/eq N]
            doc_id = flt.split("documentId eq '")[1].split("'")[0]
            out = [d for d in self.docs.values() if d["documentId"] == doc_id]
            if " revision ne " in flt:
                keep = int(flt.split(" revision ne ")[1].split()[0])
                out = [d for d in out if d["revision"] != keep]
            if " revision eq " in flt:
                only = int(flt.split(" revision eq ")[1].split()[0])
                out = [d for d in out if d["revision"] == only]
            return [{"id": d["id"]} for d in out]
        return list(self.results or [])


class FakeIndexClient:
    def __init__(self, existing_dims: int | None = None) -> None:
        self.created: list[Any] = []
        self.existing_dims = existing_dims

    def get_index(self, name: str) -> Any:
        from azure.core.exceptions import ResourceNotFoundError

        if self.existing_dims is None:
            raise ResourceNotFoundError("no index")
        return SimpleNamespace(fields=[SimpleNamespace(name="contentVector", vector_search_dimensions=self.existing_dims)])

    def create_index(self, index: Any) -> None:
        self.created.append(index)


class FakeCompleter:
    """LLM double. `reply` may be a string or a function of (system, messages)."""

    name = "fake_llm"

    def __init__(
        self, reply: Any = "Pre-existing diseases are covered after 36 months [S1].", failed: bool = False, declined: bool = False
    ) -> None:
        self.reply = reply
        self.failed = failed
        self.declined = declined
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(self, system: str, messages: list[dict[str, str]]) -> Any:
        from assistant_service.rag import Completion

        self.calls.append((system, messages))
        if self.failed:
            return Completion("", self.name, failed=True)
        text = self.reply(system, messages) if callable(self.reply) else self.reply
        return Completion(text, self.name, declined=self.declined)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def new_id() -> uuid.UUID:
    return uuid.uuid4()
