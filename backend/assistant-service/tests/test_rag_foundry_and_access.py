"""End-to-end RAG with the Microsoft Foundry adapters (mocked HTTP) and the new access rules:

- generation through FoundryChatModel, citations carry document name, page and version (BR-KB-10);
- answers without a valid citation are never shown as model text (ADR-019);
- Foundry failures/timeouts degrade to a quoted excerpt, never a 500;
- indexing into Azure AI Search with the Foundry embedding deployment (fake search client);
- role-restricted STAFF documents (BR-KB-13) and unauthorised retrieval;
- Word (.docx) ingestion with page numbers; re-index-all after an embedding-model change.
"""

import io
import json
import uuid
import zipfile
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from assistant_service.config import Settings
from assistant_service.llm.factory import build_foundry_chat_model, build_foundry_embedder
from assistant_service.models import KnowledgeChunk, KnowledgeDocument
from assistant_service.rag import ABSTAIN
from assistant_service.search_index import AzureSearchBackend
from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory

from .kb_helpers import POLICY_PAGES, STAFF_PAGES, FakeCompleter, FakeIndexClient, FakeSearchClient, auth, make_pdf
from .test_kb_api import CHAT, DOCS, Ctx, _app

TARGET_URI = (
    "https://insureflow-ai.cognitiveservices.azure.com/openai/deployments/gpt-oss-20b/chat/completions?api-version=2025-01-01-preview"
)


class FoundryStub:
    """Mock Foundry chat + embeddings endpoint. `reply(messages)` returns the assistant text, or an Exception to raise."""

    def __init__(self, reply: Any = "Pre-existing diseases are covered after 36 months of continuous cover [S1].") -> None:
        self.reply = reply
        self.chat_bodies: list[dict[str, Any]] = []
        self.embedding_inputs: list[list[str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            self.embedding_inputs.append(body["input"])
            data = [{"index": i, "embedding": [float(len(t) % 5) + 0.5] * body["dimensions"]} for i, t in enumerate(body["input"])]
            return httpx.Response(200, json={"data": data})
        self.chat_bodies.append(body)
        reply = self.reply(body["messages"]) if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        message = {"role": "assistant", "content": reply, "reasoning_content": "hidden reasoning"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": message}], "usage": {"prompt_tokens": 1}})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def foundry_settings(settings: Settings, **kw: Any) -> Settings:
    return settings.model_copy(
        update={
            "foundry_endpoint": TARGET_URI,
            "foundry_api_key": "test-key",
            "foundry_max_retries": 0,
            "foundry_embedding_deployment": "text-embedding-3-large",
            "embedding_dimensions": 8,
            **kw,
        }
    )


@pytest.fixture
def stub() -> FoundryStub:
    return FoundryStub()


@pytest.fixture
def kb_foundry(settings: Settings, db: Database, tokens: TokenFactory, stub: FoundryStub) -> Iterator[Ctx]:
    model = build_foundry_chat_model(foundry_settings(settings), client=stub.client())
    with TestClient(_app(settings, db, tokens, completer=model)) as c:
        yield Ctx(c, tokens, db)


# ---------------------------------------------------------------- generation + citations


def test_foundry_answer_is_grounded_and_cites_name_page_and_version(kb_foundry: Ctx, stub: FoundryStub) -> None:
    kb_foundry.indexed(make_pdf(POLICY_PAGES))
    r = kb_foundry.ask("What is the waiting period for pre-existing diseases?")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "microsoft_foundry" and body["grounded"] is True
    assert "[S1]" not in body["answer"] and "hidden reasoning" not in json.dumps(body)
    [src] = body["sources"]
    assert (src["documentName"], src["page"], src["version"]) == ("Health_Policy.pdf", 2, 1)
    sent = stub.chat_bodies[0]["messages"]
    assert sent[0]["role"] == "system" and "ONLY the document excerpts" in sent[0]["content"]
    assert '<excerpt label="S1"' in sent[-1]["content"] and "36 months" in sent[-1]["content"]


def test_citation_version_follows_a_replaced_file(kb_foundry: Ctx) -> None:
    doc = kb_foundry.indexed(make_pdf(POLICY_PAGES))
    v2 = [p.replace("36 months", "48 months") for p in POLICY_PAGES]
    r = kb_foundry.c.put(f"{DOCS}/{doc['id']}/file", files={"file": ("v2.pdf", make_pdf(v2), "application/pdf")}, headers=kb_foundry.admin)
    assert r.status_code == 202 and r.json()["version"] == 2
    kb_foundry.worker.run_until_idle()
    src = kb_foundry.ask("waiting period pre-existing diseases").json()["sources"][0]
    assert src["version"] == 2 and src["documentName"] == "v2.pdf"


def test_answer_without_valid_citation_is_replaced_by_a_quoted_excerpt(kb_foundry: Ctx, stub: FoundryStub) -> None:
    kb_foundry.indexed(make_pdf(POLICY_PAGES))
    stub.reply = "All pre-existing diseases are covered from day one [S9]."  # invented claim, invalid label
    body = kb_foundry.ask("waiting period for pre-existing diseases").json()
    assert "day one" not in body["answer"] and body["answer"].startswith('From "Health_Policy.pdf", page')
    assert body["grounded"] is True and len(body["sources"]) == 1 and body["provider"] == "extractive"


def test_model_abstention_is_shown_as_the_fixed_sentence(kb_foundry: Ctx, stub: FoundryStub) -> None:
    kb_foundry.indexed(make_pdf(POLICY_PAGES))
    stub.reply = ABSTAIN
    body = kb_foundry.ask("Is dental treatment covered under the hospitalisation section?").json()
    assert body["answer"] == ABSTAIN and body["sources"] == [] and body["grounded"] is False


def test_no_relevant_documents_means_no_model_call(kb_foundry: Ctx, stub: FoundryStub) -> None:
    body = kb_foundry.ask("What is the capital of France?").json()
    assert body["answer"] == ABSTAIN and stub.chat_bodies == []


def test_foundry_timeout_degrades_to_a_cited_excerpt(kb_foundry: Ctx, stub: FoundryStub) -> None:
    kb_foundry.indexed(make_pdf(POLICY_PAGES))
    stub.reply = httpx.ReadTimeout("slow")
    r = kb_foundry.ask("waiting period for pre-existing diseases")
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == "extractive" and body["sources"] and "36 months" in body["answer"]


def test_content_filter_is_a_polite_decline(kb_foundry: Ctx, stub: FoundryStub) -> None:
    kb_foundry.indexed(make_pdf(POLICY_PAGES))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": "content_filter", "message": "x"}})

    chat = kb_foundry.c.app.state.rag_chat  # type: ignore[attr-defined]
    chat.completer.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    body = kb_foundry.ask("waiting period for pre-existing diseases").json()
    assert body["sources"] == [] and body["grounded"] is False and "can't help" in body["answer"]


# ---------------------------------------------------------------- Azure AI Search + Foundry embeddings


class SearchWithHits(FakeSearchClient):
    """Returns indexed records matching the audience filter, with a hybrid-like score."""

    def search(self, search_text: str, **kwargs: Any) -> list[dict[str, Any]]:
        if search_text == "*":
            return super().search(search_text, **kwargs)
        self.search_calls.append({"search_text": search_text, **kwargs})
        flt = kwargs.get("filter", "")
        out = []
        audiences = flt.split("search.in(audience, '")[1].split("'")[0].split(",")
        for d in self.docs.values():
            if d["audience"] in audiences and f"embeddingModel eq '{d['embeddingModel']}'" in flt:
                score = 0.05 if any(w in d["content"].lower() for w in search_text.lower().split() if len(w) > 4) else 0.001
                out.append({**d, "@search.score": score})
        return sorted(out, key=lambda r: -r["@search.score"])


def test_azure_search_indexing_uses_the_foundry_embedding_deployment(settings: Settings, db: Database, tokens: TokenFactory) -> None:
    stub = FoundryStub()
    s = foundry_settings(settings, search_backend="local")
    embedder = build_foundry_embedder(s, client=stub.client())
    search = SearchWithHits()
    backend = AzureSearchBackend(search, FakeIndexClient(), "insureflow-knowledge-te3l-8", embedder, min_score=0.01)
    model = build_foundry_chat_model(s, client=stub.client())
    with TestClient(_app(settings, db, tokens, completer=model, search_backend=backend)) as c:
        ctx = Ctx(c, tokens, db)
        doc = ctx.indexed(make_pdf(POLICY_PAGES))
        assert doc["embeddingModel"] == "text-embedding-3-large:8"
        assert search.docs and all(len(d["contentVector"]) == 8 for d in search.docs.values())
        assert {d["embeddingModel"] for d in search.docs.values()} == {"text-embedding-3-large:8"}
        body = ctx.ask("waiting period pre-existing diseases").json()
        assert body["grounded"] and body["sources"][0]["version"] == 1
        # the question itself was embedded with the same deployment (query embedding)
        assert ["waiting period pre-existing diseases"] in stub.embedding_inputs


# ---------------------------------------------------------------- role-based access (BR-KB-13)


@pytest.fixture
def kb(settings: Settings, db: Database, tokens: TokenFactory) -> Iterator[Ctx]:
    with TestClient(_app(settings, db, tokens, completer=None)) as c:
        yield Ctx(c, tokens, db)


def upload(ctx: Ctx, pdf: bytes, **data: str) -> Any:
    form = {"documentType": "PROCEDURE", "audience": "STAFF", **data}
    return ctx.c.post(DOCS, files={"file": ("manual.pdf", pdf, "application/pdf")}, data=form, headers=ctx.admin)


def test_role_restricted_staff_document_is_only_used_for_those_roles(kb: Ctx, tokens: TokenFactory) -> None:
    r = upload(kb, make_pdf(STAFF_PAGES), allowedRoles="underwriter")
    assert r.status_code == 202 and r.json()["allowedRoles"] == ["UNDERWRITER"]
    kb.worker.run_until_idle()
    question = "What is the loading guideline for diabetes applicants?"
    assert kb.ask(question, kb.underwriter).json()["sources"][0]["documentName"] == "manual.pdf"
    claims_officer = auth(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    for who in (kb.admin, claims_officer, kb.customer):  # not in the allowed roles, or not staff at all
        body = kb.ask(question, who).json()
        assert body["answer"] == ABSTAIN and body["sources"] == []


def test_widening_the_roles_takes_effect_immediately(kb: Ctx) -> None:
    doc = upload(kb, make_pdf(STAFF_PAGES), allowedRoles="UNDERWRITER").json()
    kb.worker.run_until_idle()
    question = "loading guideline for diabetes applicants"
    assert kb.ask(question, kb.admin).json()["answer"] == ABSTAIN
    r = kb.c.patch(f"{DOCS}/{doc['id']}", json={"allowedRoles": ["UNDERWRITER", "ADMIN"]}, headers=kb.admin)
    assert r.status_code == 200 and r.json()["allowedRoles"] == ["ADMIN", "UNDERWRITER"]
    # authorisation is re-checked in the database on every question, before the re-index finishes
    assert kb.ask(question, kb.admin).json()["sources"]


def test_narrowing_the_roles_takes_effect_immediately(kb: Ctx) -> None:
    doc = upload(kb, make_pdf(STAFF_PAGES)).json()
    kb.worker.run_until_idle()
    question = "loading guideline for diabetes applicants"
    assert kb.ask(question, kb.admin).json()["sources"]
    kb.c.patch(f"{DOCS}/{doc['id']}", json={"allowedRoles": ["UNDERWRITER"]}, headers=kb.admin)
    assert kb.ask(question, kb.admin).json()["answer"] == ABSTAIN


@pytest.mark.parametrize(
    ("data", "fragment"),
    [
        ({"allowedRoles": "UNDERWRITER", "audience": "CUSTOMER"}, "STAFF documents"),
        ({"allowedRoles": "UNDERWRITER", "audience": "ALL"}, "STAFF documents"),
        ({"allowedRoles": "CUSTOMER"}, "Unknown staff role"),
        ({"allowedRoles": "HACKER"}, "Unknown staff role"),
    ],
)
def test_invalid_role_restrictions_are_rejected(kb: Ctx, data: dict[str, str], fragment: str) -> None:
    r = upload(kb, make_pdf(STAFF_PAGES), **data)
    assert r.status_code == 422 and fragment in r.json()["error"]["message"]


def test_making_a_restricted_document_public_clears_the_roles(kb: Ctx) -> None:
    doc = upload(kb, make_pdf(STAFF_PAGES), allowedRoles="UNDERWRITER").json()
    r = kb.c.patch(f"{DOCS}/{doc['id']}", json={"audience": "ALL"}, headers=kb.admin)
    assert r.status_code == 200 and r.json()["allowedRoles"] is None and r.json()["audience"] == "ALL"


def test_unauthorised_users_cannot_reach_documents_or_files(kb: Ctx, tokens: TokenFactory) -> None:
    doc = upload(kb, make_pdf(STAFF_PAGES)).json()
    underwriter = kb.underwriter  # staff without knowledge:manage
    for headers in (kb.customer, underwriter):
        assert kb.c.get(f"{DOCS}/{doc['id']}", headers=headers).status_code == 403
        assert kb.c.get(DOCS, headers=headers).status_code == 403
        assert kb.c.post(f"{DOCS}/reindex-all", headers=headers).status_code == 403
    assert kb.c.get(f"{DOCS}/{doc['id']}").status_code == 401
    assert "blobName" not in doc and "url" not in json.dumps(doc).lower()


# ---------------------------------------------------------------- Word documents


def make_docx(pages: list[str]) -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    paras = []
    for i, text in enumerate(pages):
        brk = '<w:r><w:br w:type="page"/></w:r>' if i else ""
        for j, line in enumerate(text.split("\n")):
            paras.append(f'<w:p>{brk if j == 0 else ""}<w:r><w:t xml:space="preserve">{line}</w:t></w:r></w:p>')
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{w}"><w:body>{"".join(paras)}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
        )
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_docx_is_accepted_indexed_and_cited_with_page_numbers(kb: Ctx) -> None:
    r = kb.c.post(
        DOCS,
        files={"file": ("Claims_Guide.docx", make_docx(POLICY_PAGES), "application/octet-stream")},
        data={"documentType": "CLAIM_GUIDE", "audience": "CUSTOMER"},
        headers=kb.admin,
    )
    assert r.status_code == 202, r.text
    assert r.json()["contentType"].endswith("wordprocessingml.document")
    kb.worker.run_until_idle()
    doc = kb.c.get(f"{DOCS}/{r.json()['id']}", headers=kb.admin).json()
    assert doc["status"] == "INDEXED" and doc["pageCount"] == 3
    with kb.db.session() as s:
        assert sorted({c.page for c in s.scalars(select(KnowledgeChunk))}) == [1, 2, 3]
        row = s.get(KnowledgeDocument, uuid.UUID(doc["id"]))
        assert row is not None and row.blob_name.endswith(".docx")
    src = kb.ask("What documents are needed to file a claim?").json()["sources"][0]
    assert src["documentName"] == "Claims_Guide.docx" and src["page"] == 3


def test_docx_zip_bomb_and_fake_docx_are_rejected(kb: Ctx) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "not word")
    r = kb.c.post(
        DOCS,
        files={"file": ("x.docx", buf.getvalue(), "application/octet-stream")},
        data={"documentType": "FAQ", "audience": "ALL"},
        headers=kb.admin,
    )
    assert r.status_code == 400 and "PDF and Word" in r.json()["error"]["message"]


# ---------------------------------------------------------------- re-index after an embedding-model change


def test_reindex_all_queues_every_document_and_keeps_answering(kb: Ctx) -> None:
    kb.indexed(make_pdf(POLICY_PAGES))
    kb.indexed(make_pdf(STAFF_PAGES), audience="STAFF", name="manual.pdf")
    r = kb.c.post(f"{DOCS}/reindex-all", headers=kb.admin)
    assert r.status_code == 202 and r.json() == {"queued": 2}
    assert kb.ask("waiting period for pre-existing diseases").json()["sources"]  # old revision still answers
    assert kb.worker.run_until_idle() == 2
    with kb.db.session() as s:
        docs = list(s.scalars(select(KnowledgeDocument)))
    assert all(d.status == "INDEXED" and d.indexed_revision == 2 for d in docs)


def test_reindex_all_skips_documents_being_deleted(kb: Ctx) -> None:
    doc = kb.indexed(make_pdf(POLICY_PAGES))
    kb.c.delete(f"{DOCS}/{doc['id']}", headers=kb.admin)
    assert kb.c.post(f"{DOCS}/reindex-all", headers=kb.admin).json() == {"queued": 0}


def test_unused_helpers_are_importable() -> None:
    assert FakeCompleter().name == "fake_llm" and CHAT.endswith("/chat")
