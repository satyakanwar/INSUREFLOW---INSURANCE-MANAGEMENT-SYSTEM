"""AI KYC validation (ADR-020): read ID -> checks -> recommendation; an underwriter decides. Fake IDs, model and services."""

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from customer_service.config import Settings
from customer_service.db import OutboxEvent
from customer_service.kyc_ai.checks import KycDoc, Profile, id_format_problem, name_score, run_checks
from customer_service.kyc_ai.extract import KycExtracted, heuristic_extract
from customer_service.kyc_ai.recommend import guard
from customer_service.main import create_application
from customer_service.models import Customer, KycCheck
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database, utcnow
from insureflow_common.docread import AzureDocumentIntelligenceOcr, edited_hint
from insureflow_common.errors import DependencyUnavailableError, NotFoundError
from insureflow_common.llm.base import Completion
from insureflow_common.testing import TokenFactory

from .conftest import settings as base_settings
from .pdfgen import make_pdf

PROFILE = {"fullName": "Ravi Kumar", "phone": "+919876543210", "dateOfBirth": "1988-04-15", "gender": "MALE"}
ADDRESS = {"line1": "12 MG Road", "city": "Bengaluru", "state": "Karnataka", "pincode": "560001"}
SAMPLE = "SAMPLE - NOT A REAL ID"
PAN = [SAMPLE, "INCOME TAX DEPARTMENT", "Permanent Account Number Card", "Name: RAVI KUMAR", "Father's Name: SURESH KUMAR",
       "Date of Birth: 15/04/1988", "ABCPK1234X"]  # fmt: skip
AADHAAR_MASKED = [SAMPLE, "Unique Identification Authority of India", "Aadhaar", "Name: Ravi Kumar", "DOB: 15/04/1988",
                  "Male", "XXXX XXXX 6246", "Address: 12 MG Road, Bengaluru 560001"]  # fmt: skip
AADHAAR_FULL = [line.replace("XXXX XXXX 6246", "4991 1866 5246") for line in AADHAAR_MASKED]
PASSPORT_EXPIRED = [SAMPLE, "REPUBLIC OF INDIA", "PASSPORT", "Name: RAVI KUMAR", "Date of Birth: 15/04/1988", "K1234567",
                    "Date of Expiry: 10/01/2025"]  # fmt: skip
BILL = ["City Care Hospital", "FINAL BILL", "Bill No: CCH/2026/1189", "Patient Name: Ravi Kumar", "Grand Total: 85000.00"]
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


class FakeDocuments:
    def __init__(self) -> None:
        self.docs: dict[str, tuple[dict[str, Any], bytes]] = {}
        self.down = False

    def add(self, owner: uuid.UUID, data: bytes, name: str = "id.pdf", category: str = "KYC") -> str:
        doc_id = str(uuid.uuid4())
        self.docs[doc_id] = ({"id": doc_id, "ownerCustomerId": str(owner), "category": category, "originalFilename": name,
                              "contentType": "application/pdf", "sizeBytes": len(data),
                              "sha256": hashlib.sha256(data).hexdigest(), "status": "PENDING"}, data)  # fmt: skip
        return doc_id

    def get(self, path: str, params: Any = None) -> Any:
        if self.down:
            raise DependencyUnavailableError("document-service is unavailable")
        doc_id = path.rstrip("/").split("/")[-1]
        if doc_id not in self.docs:
            raise NotFoundError("Document not found")
        return self.docs[doc_id][0]

    def get_bytes(self, path: str, max_bytes: int | None = None) -> bytes:
        return self.docs[path.split("/")[-2]][1]


class FakeModel:
    """Extraction: rule-based fields plus HIGH confidence. Recommendation: whatever `proposal` says."""

    name = "fake-model"

    def __init__(self, **extra: Any) -> None:
        self.extra = extra
        self.proposal: dict[str, Any] = {"recommendation": "VERIFY", "confidence": "HIGH", "summary": "The PAN matches the profile.",
                                         "underwriterChecks": ["Compare the photo with any other ID on file"]}  # fmt: skip

    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        text = messages[-1]["content"]
        if "<document>" not in text:
            return Completion(json.dumps(self.proposal), self.name)
        e = heuristic_extract(text).model_dump(mode="json")
        e.update(type_confidence="HIGH", **self.extra)
        return Completion(json.dumps(e), self.name)


@pytest.fixture
def docs() -> FakeDocuments:
    return FakeDocuments()


@pytest.fixture
def make_client(db: Database, tokens: TokenFactory, docs: FakeDocuments) -> Iterator[Callable[..., TestClient]]:
    opened: list[TestClient] = []

    def make(model: Any = None, ocr: Any = None, **overrides: Any) -> TestClient:
        app = create_application(base_settings().model_copy(update=overrides), db=db, verifier=tokens.verifier(),
                                 bus=InMemoryBroker(), document_client=docs, chat_model=model, ocr=ocr)  # fmt: skip
        c = TestClient(app)
        c.__enter__()
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


def customer(client: TestClient, tokens: TokenFactory, profile: dict[str, Any] | None = None) -> tuple[uuid.UUID, dict[str, str]]:
    uid = uuid.uuid4()
    t = h(tokens.customer(uid))
    assert client.put("/api/v1/customers/me", json=profile or PROFILE, headers=t).status_code == 200
    client.post("/api/v1/customers/me/addresses", json=ADDRESS, headers=t)
    return uid, t


def submit(client: TestClient, t: dict[str, str], id_type: str, last4: str, doc_ids: list[str]) -> dict[str, Any]:
    r = client.post("/api/v1/customers/me/kyc", json={"idType": id_type, "idNumberLast4": last4, "documentIds": doc_ids}, headers=t)
    assert r.status_code == 200, r.text
    return r.json()


def run(client: TestClient) -> int:
    return int(client.app.state.kyc_checker.run_until_idle())  # type: ignore[attr-defined]


def uw() -> dict[str, str]:
    return h(TokenFactory_INSTANCE.staff(uuid.uuid4(), "UNDERWRITER"))


TokenFactory_INSTANCE: TokenFactory


@pytest.fixture(autouse=True)
def _tokens(tokens: TokenFactory) -> None:
    global TokenFactory_INSTANCE
    TokenFactory_INSTANCE = tokens


def view(client: TestClient, uid: uuid.UUID) -> dict[str, Any]:
    r = client.get(f"/api/v1/customers/{uid}/kyc/check", headers=uw())
    assert r.status_code == 200, r.text
    return r.json()


def checks_of(k: dict[str, Any]) -> dict[str, str]:
    return {c["code"]: c["status"] for c in k["checks"]}


# ------------------------------------------------------------------ end to end
def test_clean_pan_with_ai_is_fast_tracked_and_underwriter_agrees(make_client: Callable[..., TestClient], tokens: TokenFactory,
                                                                  docs: FakeDocuments, db: Database) -> None:  # fmt: skip
    client = make_client(model=FakeModel())
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(PAN), "pan.pdf")])
    assert run(client) == 1
    v = view(client, uid)
    k = v["latestCompleted"]
    assert k["recommendation"] == "VERIFY" and k["confidence"] == "HIGH" and k["fastTrack"] is True and k["mode"] == "AI"
    assert checks_of(k) == {"READABLE": "PASS", "DOCUMENT_TYPE": "PASS", "ID_FORMAT": "PASS", "LAST4_MATCH": "PASS",
                            "NAME_MATCH": "PASS", "DOB_MATCH": "PASS", "AGE": "PASS"}  # fmt: skip
    stored = json.dumps(k)
    assert "ABCPK1234X" not in stored and "****234X" in stored  # never the full ID number
    assert k["reasons"][0]["code"] == "SUMMARY"
    # the AI changed nothing: KYC still waits for the underwriter, and the queue shows it first
    other, t2 = customer(client, tokens, {**PROFILE, "fullName": "Anita Kumar"})
    submit(client, t2, "PAN", "999Z", [docs.add(other, make_pdf(BILL), "bill.pdf")])
    assert client.get("/api/v1/customers/me", headers=t).json()["kycStatus"] == "PENDING"
    queue = client.get("/api/v1/customers?kycStatus=PENDING", headers=uw()).json()["items"]
    assert queue[0]["id"] == str(uid) and queue[0]["kycAiFastTrack"] is True and queue[0]["kycAiRecommendation"] == "VERIFY"
    # customers never see the check
    assert client.get(f"/api/v1/customers/{uid}/kyc/check", headers=t).status_code == 403
    r = client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=uw())
    assert r.status_code == 200 and r.json()["kycStatus"] == "VERIFIED"
    assert view(client, uid)["aiOutcome"] == "AGREED"
    with db.session() as s:
        types = [e.event_type for e in s.scalars(select(OutboxEvent))]
    assert "KycCheckCompleted" in types and "KycVerified" in types


def test_wrong_document_is_sent_back_then_fixed(make_client: Callable[..., TestClient], tokens: TokenFactory,
                                                docs: FakeDocuments, db: Database) -> None:  # fmt: skip
    client = make_client()
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(BILL), "bill.pdf")])
    run(client)
    me = client.get("/api/v1/customers/me", headers=t).json()
    assert me["kycStatus"] == "RESUBMISSION_REQUIRED" and "looks like a document that is not an ID" in me["kycResubmitMessage"]
    k = view(client, uid)["latestCompleted"]
    assert k["recommendation"] == "RESUBMIT" and checks_of(k)["DOCUMENT_TYPE"] == "FAIL" and k["customerMessage"]
    with db.session() as s:
        ev = [e for e in s.scalars(select(OutboxEvent)) if e.event_type == "KycResubmissionRequested"]
    assert len(ev) == 1 and "message" in ev[0].envelope["payload"]
    # the customer fixes it
    me = submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(PAN), "pan.pdf")])
    assert me["kycStatus"] == "PENDING" and me["kycResubmitMessage"] is None
    run(client)
    v = view(client, uid)
    assert v["latestCompleted"]["runNo"] == 2 and v["latestCompleted"]["recommendation"] == "VERIFY"
    assert v["latestCompleted"]["confidence"] == "LOW" and v["latestCompleted"]["fastTrack"] is False  # rules only: never HIGH


def test_auto_resubmit_stops_after_two_and_underwriter_can_still_decide(make_client: Callable[..., TestClient], tokens: TokenFactory,
                                                                        docs: FakeDocuments) -> None:  # fmt: skip
    client = make_client()
    uid, t = customer(client, tokens)
    for i in range(3):
        submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf([*BILL, f"copy {i}"]), f"bill{i}.pdf")])
        run(client)
    me = client.get("/api/v1/customers/me", headers=t).json()
    assert me["kycStatus"] == "PENDING"  # third time: left for the underwriter
    assert view(client, uid)["latestCompleted"]["recommendation"] == "RESUBMIT"
    r = client.post(f"/api/v1/customers/{uid}/kyc/reject", json={"reason": "Please upload your PAN card"}, headers=uw())
    assert r.status_code == 200 and view(client, uid)["aiOutcome"] == "AGREED"


def test_aadhaar_masking_and_last4_mismatch(make_client: Callable[..., TestClient], tokens: TokenFactory, docs: FakeDocuments) -> None:
    client = make_client()
    uid, t = customer(client, tokens)
    submit(client, t, "AADHAAR", "5246", [docs.add(uid, make_pdf(AADHAAR_FULL), "aadhaar.pdf")])
    run(client)
    me = client.get("/api/v1/customers/me", headers=t).json()
    assert me["kycStatus"] == "RESUBMISSION_REQUIRED" and "masked Aadhaar" in me["kycResubmitMessage"]
    assert "4991" not in json.dumps(view(client, uid))

    submit(client, t, "AADHAAR", "1111", [docs.add(uid, make_pdf(AADHAAR_MASKED), "aadhaar-masked.pdf")])
    run(client)
    k = view(client, uid)["latestCompleted"]
    assert checks_of(k)["AADHAAR_MASKED"] == "PASS" and checks_of(k)["LAST4_MATCH"] == "FAIL"
    assert k["recommendation"] == "REJECT" and client.get("/api/v1/customers/me", headers=t).json()["kycStatus"] == "PENDING"
    # the underwriter may overrule the AI, but must say why
    r = client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=uw())
    assert r.status_code == 422 and r.json()["error"]["code"] == "REASON_REQUIRED"
    r = client.post(f"/api/v1/customers/{uid}/kyc/verify", json={"reason": "Customer typed the wrong digits; checked by phone"},
                    headers=uw())  # fmt: skip
    assert r.status_code == 200 and view(client, uid)["aiOutcome"] == "OVERRIDDEN"


def test_expired_passport_and_mismatched_person(make_client: Callable[..., TestClient], tokens: TokenFactory, docs: FakeDocuments) -> None:
    client = make_client()
    uid, t = customer(client, tokens)
    submit(client, t, "PASSPORT", "4567", [docs.add(uid, make_pdf(PASSPORT_EXPIRED), "passport.pdf")])
    run(client)
    k = view(client, uid)["latestCompleted"]
    assert checks_of(k)["NOT_EXPIRED"] == "FAIL" and k["recommendation"] == "RESUBMIT"
    assert "expired" in client.get("/api/v1/customers/me", headers=t).json()["kycResubmitMessage"]

    other, t2 = customer(client, tokens, {**PROFILE, "fullName": "Meera Iyer", "dateOfBirth": "1990-01-01"})
    submit(client, t2, "PAN", "234X", [docs.add(other, make_pdf(PAN), "pan.pdf")])
    run(client)
    k = view(client, other)["latestCompleted"]
    assert checks_of(k)["NAME_MATCH"] == "FAIL" and checks_of(k)["DOB_MATCH"] == "FAIL" and k["recommendation"] == "REJECT"
    assert client.get("/api/v1/customers/me", headers=t2).json()["kycStatus"] == "PENDING"  # mismatches are not sent to the customer


def test_fraud_signals_same_id_and_edited_pdf(make_client: Callable[..., TestClient], tokens: TokenFactory, docs: FakeDocuments) -> None:
    client = make_client(model=FakeModel())
    first, t1 = customer(client, tokens)
    submit(client, t1, "PAN", "234X", [docs.add(first, make_pdf(PAN), "pan.pdf")])
    second, t2 = customer(client, tokens)
    submit(client, t2, "PAN", "234X", [docs.add(second, make_pdf(PAN, producer="Adobe Photoshop 25.0"), "pan2.pdf")])
    run(client)
    k = view(client, second)["latestCompleted"]
    flags = {f["code"] for f in k["riskFlags"]}
    assert {"SAME_ID_OTHER_ACCOUNT", "EDITED_PDF"} <= flags
    assert k["recommendation"] == "NEEDS_REVIEW" and k["fastTrack"] is False and k["confidence"] == "MEDIUM"
    assert any(r["code"] == "GUARD" for r in k["reasons"])  # the fake model said VERIFY
    assert str(first) not in json.dumps(k)  # only a count, not the other customer
    r = client.post(f"/api/v1/customers/{second}/kyc/reject", json={"reason": "Same PAN as another account"}, headers=uw())
    assert r.status_code == 200 and view(client, second)["aiOutcome"] == "REVIEWED"


def test_scans_without_ocr_stay_with_the_underwriter(make_client: Callable[..., TestClient], tokens: TokenFactory,
                                                     docs: FakeDocuments) -> None:  # fmt: skip
    client = make_client()
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, PNG, "pan-photo.png")])
    run(client)
    k = view(client, uid)["latestCompleted"]
    assert k["recommendation"] == "NEEDS_REVIEW" and k["documents"][0]["issue"] == "NOT_MACHINE_READABLE"
    assert client.get("/api/v1/customers/me", headers=t).json()["kycStatus"] == "PENDING"


class FakeOcr:
    name = "fake-ocr"

    def __init__(self, lines: list[str], confidence: float) -> None:
        self.lines, self.last_mean_confidence = lines, confidence

    def read(self, data: bytes, content_type: str) -> list[tuple[int, str]]:
        return [(1, "\n".join(self.lines))]


def test_blurred_photo_is_sent_back(make_client: Callable[..., TestClient], tokens: TokenFactory, docs: FakeDocuments) -> None:
    client = make_client(ocr=FakeOcr(PAN, 0.41))
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, PNG, "pan-photo.png")])
    run(client)
    me = client.get("/api/v1/customers/me", headers=t).json()
    assert me["kycStatus"] == "RESUBMISSION_REQUIRED" and "blurred" in me["kycResubmitMessage"]


def test_resubmission_supersedes_and_dependency_retries(make_client: Callable[..., TestClient], tokens: TokenFactory,
                                                        docs: FakeDocuments, db: Database) -> None:  # fmt: skip
    client = make_client()
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(BILL), "bill.pdf")])
    submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(PAN), "pan.pdf")])
    docs.down = True
    run(client)
    with db.session() as s:
        rows = list(s.scalars(select(KycCheck).order_by(KycCheck.run_no)))
        assert [r.status for r in rows] == ["SUPERSEDED", "PENDING"] and rows[1].attempts == 1
        rows[1].next_attempt_at = utcnow() - timedelta(seconds=1)
        s.commit()
    docs.down = False
    run(client)
    assert view(client, uid)["latestCompleted"]["recommendation"] == "VERIFY"


def test_ai_off_and_permissions(make_client: Callable[..., TestClient], tokens: TokenFactory, docs: FakeDocuments, db: Database) -> None:
    client = make_client(kyc_ai_enabled=False)
    uid, t = customer(client, tokens)
    submit(client, t, "PAN", "234X", [docs.add(uid, make_pdf(PAN), "pan.pdf")])
    with db.session() as s:
        assert s.scalar(select(KycCheck)) is None
    assert view(client, uid)["aiEnabled"] is False
    assert client.post(f"/api/v1/customers/{uid}/kyc/check/rerun", headers=uw()).json()["error"]["code"] == "AI_DISABLED"
    assert client.post(f"/api/v1/customers/{uid}/kyc/check/rerun", headers=t).status_code == 403
    client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=uw())
    assert view(client, uid)["aiOutcome"] == "NO_AI"
    on = make_client()
    other, t2 = customer(on, tokens)
    submit(on, t2, "PAN", "234X", [docs.add(other, make_pdf(PAN), "pan.pdf")])
    r = on.post(f"/api/v1/customers/{other}/kyc/check/rerun", headers=uw())
    assert r.status_code == 202 and r.json()["trigger"] == "RERUN" and r.json()["runNo"] == 2


# ------------------------------------------------------------------ units
def test_id_formats_names_and_guards() -> None:
    assert heuristic_extract("DOB: 15/04/1988\n4991 1866 5246").id_number is None  # not an Aadhaar document
    assert heuristic_extract("Aadhaar\nDOB: 15/04/1988\n4991 1866 5246").id_number == "4991 1866 5246"  # not across lines
    assert id_format_problem("PAN", "ABCPK1234X") is None
    assert "individual" in (id_format_problem("PAN", "ABCCK1234X") or "")
    assert id_format_problem("AADHAAR", "4991 1866 5246") is None
    assert "check digit" in (id_format_problem("AADHAAR", "4991 1866 5245") or "")
    assert id_format_problem("AADHAAR", "XXXX XXXX 5246") is None
    assert id_format_problem("PASSPORT", "K1234567") is None and id_format_problem("PASSPORT", "1234") is not None
    assert name_score("Ravi Kumar", "KUMAR RAVI") == 1.0
    assert name_score("Ravi Kumar", "R. Kumar") == 0.75
    assert name_score("Ravi Kumar", "Meera Iyer") == 0.0
    doc = KycDoc("d1", "pan.pdf", extracted=KycExtracted(doc_type="PAN", name="Ravi Kumar", date_of_birth=date(1988, 4, 15),
                                                         id_number="ABCPK1234X"), extract_method="AI")  # fmt: skip
    out = run_checks(Profile("Ravi Kumar", date(1988, 4, 15), "PAN", "234X"), [doc], {}, min_ocr_confidence=0.6)
    assert out.recommendation == "VERIFY" and out.fast_track
    assert guard(out, "REJECT", "HIGH") == ("REJECT", "HIGH")  # stricter is allowed
    young = run_checks(Profile("Ravi Kumar", date(2012, 1, 1), "PAN", "234X"),
                       [KycDoc("d", "p.pdf", extracted=KycExtracted(doc_type="PAN", name="Ravi Kumar", id_number="ABCPK1234X"),
                               extract_method="AI")], {}, min_ocr_confidence=0.6)  # fmt: skip
    assert young.status_of("AGE") == "FAIL" and young.recommendation == "REJECT"
    assert guard(young, "VERIFY", "HIGH") == ("REJECT", "LOW")  # never more lenient than the rules
    assert edited_hint({"producer": "iLovePDF"}) and edited_hint({"created": "D:20260101", "modified": "D:20260301"})
    assert edited_hint({"producer": "Microsoft Print to PDF"}) is None


def test_ocr_confidence_is_reported() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return httpx.Response(202, headers={"operation-location": "https://di.example/op/1"})
        return httpx.Response(200, json={"status": "succeeded", "analyzeResult": {"pages": [
            {"pageNumber": 1, "lines": [{"content": "INCOME TAX DEPARTMENT"}],
             "words": [{"content": "INCOME", "confidence": 0.5}, {"content": "TAX", "confidence": 0.7}]}]}})  # fmt: skip

    ocr = AzureDocumentIntelligenceOcr("https://di.example", "k", transport=httpx.MockTransport(handler), sleep=lambda _: None)
    assert ocr.read(PNG, "image/png") == [(1, "INCOME TAX DEPARTMENT")] and ocr.last_mean_confidence == pytest.approx(0.6)


def test_profile_fields_unchanged_by_check(db: Database) -> None:
    assert "kyc_ai_fast_track" in Customer.__table__.c and isinstance(Settings().kyc_ai_max_auto_resubmits, int)
