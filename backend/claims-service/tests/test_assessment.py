"""AI claim assessment (ADR-019): documents -> checks -> proposal; the officer decides. Model, OCR and services are fakes."""

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from claims_service.assessment.checks import ClaimFacts, DocResult, add_months, names_match, run_checks
from claims_service.assessment.extract import Extracted, LineItem, heuristic_extract, parse_json_object
from claims_service.assessment.reading import AzureDocumentIntelligenceOcr, read_document
from claims_service.assessment.recommend import guard
from claims_service.config import Settings
from claims_service.db import OutboxEvent
from claims_service.main import create_application
from claims_service.models import ClaimAssessment
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database, utcnow
from insureflow_common.errors import NotFoundError
from insureflow_common.llm.base import Completion
from insureflow_common.testing import TokenFactory

from .conftest import FakePolicy
from .pdfgen import make_pdf

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200

SUMMARY = [
    "City Care Hospital, Pune",
    "DISCHARGE SUMMARY",
    "Patient Name: Priya Sharma",
    "Date of Admission: 20/11/2026",
    "Date of Discharge: 23/11/2026",
    "Diagnosis: Acute appendicitis",
    "Procedure: laparoscopic appendectomy under general anaesthesia",
]
BILL = [
    "City Care Hospital, Pune",
    "FINAL BILL",
    "Bill No: CCH/2026/1189",
    "Patient Name: Priya Sharma",
    "Room charges 30000.00",
    "Surgeon fees 40000.00",
    "Medicines 14000.00",
    "Registration charges 1000.00",
    "Grand Total: 85000.00",
]
RECEIPT = [
    "City Care Hospital, Pune",
    "PAYMENT RECEIPT",
    "Receipt No: R-5561",
    "Received with thanks from Priya Sharma",
    "Amount Received: 85000.00",
]


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


class FakeDocuments:
    """Mimics ServiceClient against document-service (GET metadata and GET content)."""

    def __init__(self) -> None:
        self.docs: dict[str, tuple[dict[str, Any], bytes]] = {}

    def add(self, owner: uuid.UUID, data: bytes, name: str, category: str = "CLAIM", status: str = "PENDING") -> str:
        doc_id = str(uuid.uuid4())
        meta = {
            "id": doc_id,
            "ownerCustomerId": str(owner),
            "category": category,
            "originalFilename": name,
            "contentType": "application/pdf",
            "sizeBytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "status": status,
        }
        self.docs[doc_id] = (meta, data)
        return doc_id

    def get(self, path: str, params: Any = None) -> Any:
        doc_id = path.rstrip("/").split("/")[-1]
        if doc_id not in self.docs:
            raise NotFoundError("Document not found")
        return self.docs[doc_id][0]

    def get_bytes(self, path: str, max_bytes: int | None = None) -> bytes:
        return self.docs[path.split("/")[-2]][1]


class FakeProduct:
    def get(self, path: str, params: Any = None) -> Any:
        return {
            "coverage": [{"name": "Ambulance", "description": "Road ambulance", "limit": "Rs 2,000 per admission"}],
            "exclusions": ["Cosmetic or aesthetic treatment"],
            "waitingPeriods": [
                {"condition": "Initial waiting period (illness)", "months": 1},
                {"condition": "Specified illnesses (e.g. cataract, hernia)", "months": 24},
                {"condition": "Pre-existing diseases", "months": 36},
            ],
            "keyFeatures": ["Lifelong renewability"],
        }


class FakeModel:
    """Extraction: returns JSON derived from the document text. Proposal: returns `self.proposal`."""

    name = "fake-model"

    def __init__(self) -> None:
        self.proposal: dict[str, Any] = {
            "recommendation": "APPROVE",
            "recommendedAmount": 85000,
            "confidence": "HIGH",
            "summary": "Bills and discharge summary support the claim.",
            "reasons": ["All documents present"],
        }
        self.calls = 0

    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        self.calls += 1
        text = messages[-1]["content"]
        if "<document>" not in text:
            return Completion(json.dumps(self.proposal), self.name)
        e = heuristic_extract(text).model_dump(mode="json")
        e["type_confidence"] = "HIGH"
        return Completion("```json\n" + json.dumps(e) + "\n```", self.name)


class FakeOcr:
    name = "fake-ocr"

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines

    def read(self, data: bytes, content_type: str) -> list[tuple[int, str]]:
        return [(1, "\n".join(self.lines))]


@pytest.fixture
def docs() -> FakeDocuments:
    return FakeDocuments()


@pytest.fixture
def make_client(
    settings: Settings, db: Database, tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> Iterator[Callable[..., TestClient]]:
    opened: list[TestClient] = []

    def make(model: Any = None, ocr: Any = None, **overrides: Any) -> TestClient:
        app = create_application(
            settings.model_copy(update=overrides),
            db=db,
            verifier=tokens.verifier(),
            bus=InMemoryBroker(),
            clients={"policy": policy, "document": docs, "product": FakeProduct()},
            chat_model=model,
            ocr=ocr,
        )
        c = TestClient(app)
        c.__enter__()
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


def submit(client: TestClient, tokens: TokenFactory, policy: FakePolicy, doc_ids: list[str], **extra: Any) -> dict[str, Any]:
    body = {
        "policyId": str(policy.policy_id),
        "memberId": "m-self",
        "claimType": "HOSPITALISATION",
        "incidentDate": "2026-11-20",
        "admissionDate": "2026-11-20",
        "dischargeDate": "2026-11-23",
        "hospitalName": "City Care Hospital, Pune",
        "diagnosisSummary": "Acute appendicitis, laparoscopic appendectomy",
        "claimedAmount": "85000.00",
        "documentIds": doc_ids,
        **extra,
    }
    r = client.post("/api/v1/claims", json=body, headers=h(tokens.customer(policy.owner)))
    assert r.status_code == 201, r.text
    return r.json()


def run(client: TestClient) -> int:
    return int(client.app.state.assessor.run_until_idle())  # type: ignore[attr-defined]


def view(client: TestClient, tokens: TokenFactory, claim_id: str) -> dict[str, Any]:
    r = client.get(f"/api/v1/claims/{claim_id}/assessment", headers=h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER")))
    assert r.status_code == 200, r.text
    return r.json()


def full_set(docs: FakeDocuments, owner: uuid.UUID) -> list[str]:
    return [
        docs.add(owner, make_pdf(SUMMARY), "discharge.pdf", "MEDICAL"),
        docs.add(owner, make_pdf(BILL), "bill.pdf"),
        docs.add(owner, make_pdf(RECEIPT), "receipt.pdf"),
    ]


# ------------------------------------------------------------------ end to end
def test_rules_only_assessment_and_officer_decision(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments, db: Database
) -> None:
    client = make_client()
    c = submit(client, tokens, policy, full_set(docs, policy.owner))
    assert run(client) == 1
    v = view(client, tokens, c["id"])
    a = v["latestCompleted"]
    assert v["modelConfigured"] is False and a["mode"] == "RULES_ONLY"
    assert a["recommendation"] == "PARTIAL" and Decimal(a["recommendedAmount"]) == Decimal("84000.00")
    assert a["confidence"] == "LOW"  # rules-only extraction is never better than LOW
    assert [d["docType"] for d in a["documents"]] == ["DISCHARGE_SUMMARY", "FINAL_BILL", "PAYMENT_RECEIPT"]
    assert {d["label"] for d in a["deductions"]} == {"Registration charges"}
    checks = {x["code"]: x["status"] for x in a["checks"]}
    assert checks["REQUIRED_DOCUMENTS"] == "PASS" and checks["PATIENT_MATCH"] == "PASS" and checks["WAITING_PERIOD"] == "PASS"
    assert checks["BILL_ARITHMETIC"] == "PASS" and checks["DATES_MATCH"] == "PASS"
    assert "Received with thanks" not in json.dumps(a)  # structured fields only, never the raw document text

    # the AI never changed the claim: the officer decides
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert client.get(f"/api/v1/claims/{c['id']}", headers=officer).json()["status"] == "SUBMITTED"
    client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=officer)
    differs = client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "85000"}, headers=officer)
    assert differs.status_code == 422 and differs.json()["error"]["code"] == "REASON_REQUIRED"
    ok = client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "84000"}, headers=officer)
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"
    v = view(client, tokens, c["id"])
    assert v["aiOutcome"] == "AGREED" and v["aiRecommendation"] == "PARTIAL"
    with db.session() as s:
        types = [e.event_type for e in s.scalars(select(OutboxEvent))]
    assert "ClaimAssessmentCompleted" in types


def test_missing_documents_are_requested_from_the_customer(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    client = make_client()
    ids = full_set(docs, policy.owner)
    c = submit(client, tokens, policy, ids[:2])  # no receipt
    run(client)
    a = view(client, tokens, c["id"])["latestCompleted"]
    assert a["recommendation"] == "NEED_INFO" and "Payment receipt" in a["customerRequest"]
    cust = h(tokens.customer(policy.owner))
    claim = client.get(f"/api/v1/claims/{c['id']}", headers=cust).json()
    assert claim["status"] == "ADDITIONAL_INFO_REQUIRED" and "Payment receipt" in claim["infoRequests"][-1]["message"]
    # customers never see the AI assessment itself
    assert client.get(f"/api/v1/claims/{c['id']}/assessment", headers=cust).status_code == 403

    r = client.post(f"/api/v1/claims/{c['id']}/respond", json={"response": "Receipt attached", "documentIds": [ids[2]]}, headers=cust)
    assert r.json()["status"] == "SUBMITTED"  # nobody assigned yet: back to the queue
    run(client)
    v = view(client, tokens, c["id"])
    assert v["latest"]["runNo"] == 2 and v["latest"]["trigger"] == "NEW_DOCUMENTS"
    assert v["latestCompleted"]["recommendation"] == "PARTIAL"
    assert client.get(f"/api/v1/claims/{c['id']}", headers=cust).json()["status"] == "SUBMITTED"


def test_ai_proposal_is_capped_by_the_checks(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    model = FakeModel()
    client = make_client(model=model)
    c = submit(client, tokens, policy, full_set(docs, policy.owner))
    run(client)
    a = view(client, tokens, c["id"])["latestCompleted"]
    assert a["mode"] == "AI" and model.calls == 4  # 3 documents + 1 proposal
    assert a["recommendation"] == "PARTIAL" and Decimal(a["recommendedAmount"]) == Decimal("84000.00")  # model asked for 85,000
    assert a["confidence"] == "MEDIUM"  # deductions are a warning: never HIGH
    assert a["reasons"][0]["code"] == "SUMMARY" and any(r["code"] == "GUARD" for r in a["reasons"])
    assert a["model"] == "fake-model"


def test_waiting_period_failure_forces_reject(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    policy.first_start = "2026-11-01"  # 19 days before the incident: initial 30-day waiting period
    model = FakeModel()  # still says APPROVE
    client = make_client(model=model)
    c = submit(client, tokens, policy, full_set(docs, policy.owner))
    run(client)
    a = view(client, tokens, c["id"])["latestCompleted"]
    assert {x["code"]: x["status"] for x in a["checks"]}["WAITING_PERIOD"] == "FAIL"
    assert a["recommendation"] == "REJECT" and a["recommendedAmount"] is None and a["confidence"] == "LOW"
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=officer)
    r = client.post(
        f"/api/v1/claims/{c['id']}/decision",
        json={"decision": "APPROVE", "approvedAmount": "84000", "reason": "Accident confirmed by hospital"},
        headers=officer,
    )
    assert r.status_code == 200  # the human can overrule the AI, with a reason
    assert view(client, tokens, c["id"])["aiOutcome"] == "OVERRIDDEN"


def test_scans_need_ocr_or_the_officer(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    ids = [*full_set(docs, policy.owner)[:2], docs.add(policy.owner, PNG, "receipt-photo.png")]
    client = make_client()
    c = submit(client, tokens, policy, ids)
    run(client)
    a = view(client, tokens, c["id"])["latestCompleted"]
    assert a["documents"][2]["issue"] == "NOT_MACHINE_READABLE"
    assert {x["code"]: x["status"] for x in a["checks"]}["REQUIRED_DOCUMENTS"] == "WARN"
    assert a["recommendation"] == "NEED_INFO" and a["customerRequest"] is None  # not the customer's fault: officer reads it
    assert client.get(f"/api/v1/claims/{c['id']}", headers=h(tokens.customer(policy.owner))).json()["status"] == "SUBMITTED"

    with_ocr = make_client(ocr=FakeOcr(RECEIPT))
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    r = with_ocr.post(f"/api/v1/claims/{c['id']}/assessment/rerun", headers=officer)
    assert r.status_code == 202 and r.json()["trigger"] == "RERUN"
    run(with_ocr)
    a = view(with_ocr, tokens, c["id"])["latestCompleted"]
    assert a["documents"][2]["readMethod"] == "OCR" and a["documents"][2]["docType"] == "PAYMENT_RECEIPT"
    assert a["recommendation"] == "PARTIAL"


def test_foreign_and_wrong_category_documents_are_ignored(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    ids = full_set(docs, policy.owner)
    ids[2] = docs.add(uuid.uuid4(), make_pdf(RECEIPT), "someone-elses-receipt.pdf")
    ids.append(docs.add(policy.owner, make_pdf(["Aadhaar card"]), "kyc.pdf", "KYC"))
    client = make_client()
    c = submit(client, tokens, policy, ids)
    run(client)
    a = view(client, tokens, c["id"])["latestCompleted"]
    assert [d["docType"] for d in a["documents"]][2:] == ["IGNORED", "IGNORED"]
    assert any(f["code"] == "DOCUMENT_IGNORED" and f["severity"] == "HIGH" for f in a["riskFlags"])
    assert a["recommendation"] == "NEED_INFO"  # the receipt still counts as missing


def test_reused_bill_is_flagged(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments
) -> None:
    client = make_client()
    first = submit(client, tokens, policy, full_set(docs, policy.owner))
    second_bill = docs.add(policy.owner, make_pdf([*BILL, "Copy"]), "bill-copy.pdf")  # different file, same bill number
    ids = [docs.add(policy.owner, make_pdf(SUMMARY), "d2.pdf", "MEDICAL"), second_bill, docs.add(policy.owner, make_pdf(RECEIPT), "r2.pdf")]
    second = submit(client, tokens, policy, ids, incidentDate="2026-11-25", admissionDate="2026-11-25", dischargeDate="2026-11-28")
    run(client)
    a = view(client, tokens, second["id"])["latestCompleted"]
    assert {x["code"]: x["status"] for x in a["checks"]}["DUPLICATE_DOCUMENTS"] == "WARN"
    assert first["claimNo"] in json.dumps(a["riskFlags"])


def test_retries_then_fails_when_a_dependency_is_down(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments, db: Database
) -> None:
    client = make_client()
    c = submit(client, tokens, policy, full_set(docs, policy.owner))
    policy.down = True
    for attempt in (1, 2, 3):
        assert run(client) == 1
        with db.session() as s:
            a = s.scalar(select(ClaimAssessment))
            assert a is not None and a.attempts == attempt and a.error_message == "Policy service unavailable"
            a.next_attempt_at = utcnow() - timedelta(seconds=1)
            s.commit()
    assert view(client, tokens, c["id"])["latest"]["status"] == "FAILED"
    policy.down = False
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert client.post(f"/api/v1/claims/{c['id']}/assessment/rerun", headers=officer).status_code == 202
    run(client)
    assert view(client, tokens, c["id"])["latestCompleted"]["recommendation"] == "PARTIAL"


def test_checklist_and_permissions(make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy) -> None:
    client = make_client()
    cust = h(tokens.customer(policy.owner))
    r = client.get("/api/v1/claims/document-checklist?claimType=CRITICAL_ILLNESS", headers=cust)
    assert r.status_code == 200 and [x["key"] for x in r.json()["required"]] == ["DIAGNOSIS_CERTIFICATE", "INVESTIGATION_REPORT"]
    assert client.get("/api/v1/claims/document-checklist").status_code == 401
    claim_id = uuid.uuid4()
    assert client.post(f"/api/v1/claims/{claim_id}/assessment/rerun", headers=cust).status_code == 403


def test_ai_can_be_turned_off(
    make_client: Callable[..., TestClient], tokens: TokenFactory, policy: FakePolicy, docs: FakeDocuments, db: Database
) -> None:
    client = make_client(claim_ai_enabled=False)
    c = submit(client, tokens, policy, full_set(docs, policy.owner))
    with db.session() as s:
        assert s.scalar(select(ClaimAssessment)) is None
    v = view(client, tokens, c["id"])
    assert v["aiEnabled"] is False and v["latest"] is None
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert client.post(f"/api/v1/claims/{c['id']}/assessment/rerun", headers=officer).json()["error"]["code"] == "AI_DISABLED"
    client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=officer)
    client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "80000"}, headers=officer)
    assert view(client, tokens, c["id"])["aiOutcome"] == "NO_AI"


# ------------------------------------------------------------------ units
def facts(**kw: Any) -> ClaimFacts:
    base = dict(
        claim_type="HOSPITALISATION",
        incident_date=date(2026, 11, 20),
        admission_date=date(2026, 11, 20),
        discharge_date=date(2026, 11, 23),
        claimed_amount=Decimal("50000"),
        member_name="Priya Sharma",
        hospital_name="City Care Hospital",
        diagnosis_summary="Appendicitis",
    )
    return ClaimFacts(**{**base, **kw})  # type: ignore[arg-type]


def doc(doc_type: str, **fields: Any) -> DocResult:
    return DocResult(
        str(uuid.uuid4()),
        f"{doc_type.lower()}.pdf",
        "CLAIM",
        extracted=Extracted(doc_type=doc_type, **fields),
        extract_method="AI",
        read_method="PDF_TEXT",
    )


ELIG = {
    "eligible": True,
    "reasons": [],
    "remainingSumInsured": "40000",
    "startDate": "2026-01-01",
    "endDate": "2026-12-31",
    "firstStartDate": "2024-01-01",
    "member": {"preExisting": False},
}


def test_checks_limits_copay_sum_insured_and_specified_illness() -> None:
    plan = {
        "coverage": [{"name": "Ambulance", "limit": "Rs 2,000 per admission"}],
        "keyFeatures": ["20% co-payment"],
        "waitingPeriods": [{"condition": "Specified illnesses", "months": 24}],
    }
    items = [LineItem(description="Surgery", amount=Decimal("45000")), LineItem(description="Ambulance", amount=Decimal("5000"))]
    out = run_checks(
        facts(),
        ELIG,
        plan,
        [
            doc("DISCHARGE_SUMMARY", patient_name="Ms. Priya Sharma"),
            doc("FINAL_BILL", bill_total=Decimal("50000"), line_items=items),
            doc("PAYMENT_RECEIPT", amount_paid=Decimal("50000")),
        ],
    )
    # 50,000 - 3,000 ambulance excess = 47,000; 20% co-pay = 9,400 -> 37,600 (below the 40,000 remaining)
    assert out.max_payable == Decimal("37600.00") and out.recommendation == "PARTIAL"
    assert {d["label"] for d in out.deductions} == {"Ambulance above plan limit", "20% co-payment"}

    out = run_checks(
        facts(claimed_amount=Decimal("45000")),
        {**ELIG, "remainingSumInsured": "30000"},
        None,
        [doc("DISCHARGE_SUMMARY"), doc("FINAL_BILL", bill_total=Decimal("45000")), doc("PAYMENT_RECEIPT")],
    )
    assert out.max_payable == Decimal("30000.00")

    recent = {**ELIG, "firstStartDate": "2026-06-01"}
    out = run_checks(
        facts(diagnosis_summary="Right inguinal hernia repair"),
        recent,
        None,
        [doc("DISCHARGE_SUMMARY"), doc("FINAL_BILL", bill_total=Decimal("50000")), doc("PAYMENT_RECEIPT")],
    )
    assert out.status_of("WAITING_PERIOD") == "FAIL" and out.recommendation == "REJECT"
    out = run_checks(
        facts(diagnosis_summary="Fracture of radius after road traffic accident"),
        {**ELIG, "firstStartDate": "2026-11-10"},
        None,
        [doc("DISCHARGE_SUMMARY"), doc("FINAL_BILL", bill_total=Decimal("50000")), doc("PAYMENT_RECEIPT")],
    )
    assert out.status_of("WAITING_PERIOD") == "PASS"  # accidents are covered from day one


def test_critical_illness_and_patient_mismatch() -> None:
    out = run_checks(
        facts(claim_type="CRITICAL_ILLNESS", claimed_amount=Decimal("40000")),
        ELIG,
        None,
        [doc("DIAGNOSIS_CERTIFICATE", patient_name="Rahul Verma"), doc("INVESTIGATION_REPORT")],
    )
    assert out.status_of("PATIENT_MATCH") == "WARN" and out.recommendation == "APPROVE" and out.confidence == "MEDIUM"
    assert any(f["code"] == "PATIENT_NAME_MISMATCH" for f in out.risk_flags)


def test_guard_rules() -> None:
    out = run_checks(
        facts(), ELIG, None, [doc("DISCHARGE_SUMMARY"), doc("FINAL_BILL", bill_total=Decimal("50000")), doc("PAYMENT_RECEIPT")]
    )
    assert out.max_payable == Decimal("40000.00")
    assert guard(out, Decimal("50000"), "APPROVE", Decimal("50000"), "HIGH") == ("PARTIAL", Decimal("40000.00"), "MEDIUM")
    assert guard(out, Decimal("50000"), "REJECT", None, "HIGH")[0] == "REJECT"  # the AI may be stricter; the officer decides
    assert guard(out, Decimal("50000"), "MAYBE", None, "SURE") == ("PARTIAL", Decimal("40000.00"), "LOW")


def test_reading_and_parsing() -> None:
    assert read_document(b"hello", None, max_bytes=100, max_pages=5).issue == "UNSUPPORTED_TYPE"
    assert read_document(b"%PDF-" + b"0" * 200, None, max_bytes=100, max_pages=5).issue == "TOO_LARGE"
    assert read_document(b"%PDF-1.4 broken", None, max_bytes=10**6, max_pages=5).issue == "UNREADABLE"
    assert read_document(PNG, None, max_bytes=10**6, max_pages=5).issue == "NOT_MACHINE_READABLE"
    assert parse_json_object('Here you go: {"a": 1} thanks') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json_object("no json")
    e = Extracted.model_validate(
        {
            "doc_type": "final bill",
            "bill_total": "Rs. 1,23,450.50",
            "admission_date": "20/11/2026",
            "line_items": [{"description": "x", "amount": "100"}, {"description": "y"}],
            "patient_name": "N/A",
        }
    )
    assert e.doc_type == "FINAL_BILL" and e.bill_total == Decimal("123450.50") and e.admission_date == date(2026, 11, 20)
    assert len(e.line_items) == 1 and e.patient_name is None
    assert Extracted.model_validate({"doc_type": "LOVE_LETTER"}).doc_type == "UNKNOWN"
    assert names_match("Priya Sharma", "MRS. PRIYA R SHARMA") and not names_match("Priya Sharma", "Rahul Verma")
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


def test_document_intelligence_client() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(f"{req.method} {req.url.path}")
        assert req.headers["Ocp-Apim-Subscription-Key"] == "k"
        if req.method == "POST":
            return httpx.Response(202, headers={"operation-location": "https://di.example/op/1"})
        if len(calls) == 2:
            return httpx.Response(200, json={"status": "running"})
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "analyzeResult": {
                    "pages": [{"pageNumber": 1, "lines": [{"content": "PAYMENT RECEIPT"}, {"content": "Amount Received: 500.00"}]}]
                },
            },
        )

    ocr = AzureDocumentIntelligenceOcr("https://di.example/", "k", transport=httpx.MockTransport(handler), sleep=lambda _: None)
    assert ocr.read(PNG, "image/png") == [(1, "PAYMENT RECEIPT\nAmount Received: 500.00")]
    assert calls[0] == "POST /documentintelligence/documentModels/prebuilt-read:analyze"
