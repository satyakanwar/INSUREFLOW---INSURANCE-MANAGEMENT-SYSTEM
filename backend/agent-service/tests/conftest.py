"""agent-service tests: a real test database, signed test JWTs, and fake assistant/product services (no Azure, no network)."""

import json
import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from agent_service import models  # noqa: F401  (register tables)
from agent_service.config import Settings
from agent_service.db import Base
from agent_service.main import create_application
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory, reset_database, truncate_all

PLANS: list[dict[str, Any]] = [
    {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "FAM-SHIELD",
        "name": "Family Shield Floater",
        "planType": "FAMILY_FLOATER",
        "categoryName": "Health",
        "sumInsuredOptions": [500000, 1000000],
        "minEntryAge": 18,
        "maxEntryAge": 65,
        "maxMembers": 6,
        "policyTermYears": 1,
        "startingPremiumHint": "8500.00",
        "coverage": [{"name": "Maternity", "description": "Delivery", "limit": "Rs 50,000"}],
        "exclusions": ["Cosmetic surgery"],
        "waitingPeriods": [{"condition": "Pre-existing diseases", "months": 36}],
        "internalNotes": "must never be forwarded",
        "isActive": True,
    },
    {
        "id": "22222222-2222-2222-2222-222222222222",
        "code": "IND-HLT-01",
        "name": "Individual Health Secure",
        "planType": "INDIVIDUAL",
        "categoryName": "Health",
        "sumInsuredOptions": [300000],
        "minEntryAge": 18,
        "maxEntryAge": 60,
        "maxMembers": 1,
        "policyTermYears": 1,
        "startingPremiumHint": "5200.00",
        "coverage": [{"name": "Hospitalisation"}],
        "exclusions": [],
        "waitingPeriods": [],
        "isActive": True,
    },
]


def caller_of(request: httpx.Request) -> tuple[str, str]:
    """(subject, typ) of the bearer token. The fakes trust it like the real services do after verifying it."""
    token = request.headers.get("authorization", "")[7:]
    claims = jwt.decode(token, options={"verify_signature": False})
    return str(claims["sub"]), str(claims["typ"])


class FakeServices:
    """Stands in for the other services. Records every request; tests switch failure modes on.

    Ownership rules are the real ones: a customer sees only their own documents, claims and profile (others are 404);
    staff and service tokens see everything.
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.assistant_mode = "grounded"  # grounded | abstain | down | timeout | bad_json | rate_limited | forbidden
        self.product_down = False
        self.document_down = False
        self.unreadable_content: set[str] = set()  # document ids whose file storage fails (503)
        self.next_assistant_conversation = uuid.uuid4()
        self.documents: dict[str, dict[str, Any]] = {}  # id -> metadata (camelCase, as document-service returns it)
        self.contents: dict[str, bytes] = {}
        self.claims: dict[str, dict[str, Any]] = {}
        self.customers: dict[str, dict[str, Any]] = {}
        self.assessments: dict[str, dict[str, Any]] = {}  # claim id -> AssessmentView (claims-service, ADR-019)
        self.policies: dict[str, dict[str, Any]] = {}
        self.policy_down = False

    # ---- test data helpers
    def add_customer(self, customer_id: uuid.UUID, full_name: str, dob: str = "1985-04-12", family: list[str] | None = None) -> None:
        self.customers[str(customer_id)] = {
            "id": str(customer_id),
            "fullName": full_name,
            "dateOfBirth": dob,
            "familyMembers": [{"fullName": n, "relationship": "SPOUSE", "dateOfBirth": "1987-01-01"} for n in family or []],
        }

    def add_claim(self, owner: uuid.UUID, **overrides: Any) -> str:
        claim_id = str(uuid.uuid4())
        self.claims[claim_id] = {
            "id": claim_id,
            "claimNo": "CLM-2026-000042",
            "customerId": str(owner),
            "memberName": "Ravi Kumar",
            "claimType": "HOSPITALISATION",
            "incidentDate": "2026-11-02",
            "admissionDate": "2026-11-02",
            "dischargeDate": "2026-11-05",
            "hospitalName": "Sunrise Hospital, Bengaluru",
            "claimedAmount": "84500.00",
            "status": "SUBMITTED",
            "policyId": None,
            "memberId": "m-son",
            "memberRelationship": "SON",
            "diagnosisSummary": "Acute appendicitis, laparoscopic appendectomy",
            **overrides,
        }
        return claim_id

    def add_policy(self, owner: uuid.UUID, member_id: str = "m-son", **overrides: Any) -> str:
        policy_id = str(uuid.uuid4())
        self.policies[policy_id] = {
            "id": policy_id,
            "policyNo": "POL-2026-000007",
            "customerId": str(owner),
            "planId": PLANS[0]["id"],
            "planName": PLANS[0]["name"],
            "status": "ACTIVE",
            "startDate": "2026-01-01",
            "endDate": "2026-12-31",
            "sumInsured": 500000,
            "remainingSumInsured": "500000.00",
            "members": [{"memberId": member_id, "fullName": "Ravi Kumar", "relationship": "SON"}],
            **overrides,
        }
        return policy_id

    def add_document(
        self, owner: uuid.UUID, content: bytes, category: str = "CLAIM", claim_id: str | None = None, filename: str = "bill.pdf"
    ) -> str:
        import hashlib

        doc_id = str(uuid.uuid4())
        self.documents[doc_id] = {
            "id": doc_id,
            "ownerCustomerId": str(owner),
            "category": category,
            "relatedEntityType": "CLAIM" if claim_id else None,
            "relatedEntityId": claim_id,
            "originalFilename": filename,
            "contentType": "application/pdf",
            "sizeBytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "status": "PENDING",
        }
        self.contents[doc_id] = content
        return doc_id

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "document.test":
            return self._document(request)
        if request.url.host == "claims.test":
            return self._claims(request)
        if request.url.host == "customer.test":
            return self._customer(request)
        if request.url.host == "policy.test":
            return self._policy(request)
        if request.url.host == "assistant.test":
            if request.url.path == "/health/live":
                return httpx.Response(200 if self.assistant_mode not in ("down", "timeout") else 503, json={"status": "ok"})
            return self._assistant(request)
        if request.url.host == "product.test":
            return self._product(request)
        return httpx.Response(404)

    def _assistant(self, request: httpx.Request) -> httpx.Response:
        mode = self.assistant_mode
        if mode == "down":
            return httpx.Response(503, json={"error": {"code": "DEPENDENCY_UNAVAILABLE", "message": "down"}})
        if mode == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if mode == "bad_json":
            return httpx.Response(200, content=b"<html>proxy error</html>")
        if mode == "rate_limited":
            return httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "Slow down"}})
        if mode == "forbidden":
            return httpx.Response(403, json={"error": {"code": "FORBIDDEN", "message": "Not allowed"}})
        body = json.loads(request.content)
        conv = body.get("conversationId") or str(self.next_assistant_conversation)
        if mode == "abstain":
            return httpx.Response(
                200,
                json={
                    "conversationId": conv,
                    "messageId": str(uuid.uuid4()),
                    "answer": "I could not find sufficient information in the available insurance documents to answer this question.",
                    "sources": [],
                    "grounded": False,
                    "provider": "fake",
                },
            )
        return httpx.Response(
            200,
            json={
                "conversationId": conv,
                "messageId": str(uuid.uuid4()),
                "answer": f"Grounded answer to: {body['message']}",
                "sources": [
                    {
                        "documentId": "d1",
                        "documentName": "Family Shield policy wording.pdf",
                        "documentType": "POLICY_WORDING",
                        "planCode": "FAM-SHIELD",
                        "page": 4,
                        "version": 1,
                        "chunkId": "c1",
                    }
                ],
                "grounded": True,
                "provider": "fake",
            },
        )

    def _product(self, request: httpx.Request) -> httpx.Response:
        if self.product_down:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/api/v1/plans":
            return httpx.Response(200, json={"items": PLANS, "total": len(PLANS), "page": 1, "pageSize": 100})
        if request.url.path == "/api/v1/plans/compare":
            ids = request.url.params["ids"].split(",")
            return httpx.Response(200, json=[p for p in PLANS if p["id"] in ids])
        plan = next((p for p in PLANS if request.url.path == f"/api/v1/plans/{p['id']}"), None)
        if plan is not None:
            return httpx.Response(200, json=plan)
        return httpx.Response(404)

    def _visible(self, request: httpx.Request, owner: str) -> bool:
        sub, typ = caller_of(request)
        return typ in ("staff", "service") or sub == owner

    def _document(self, request: httpx.Request) -> httpx.Response:
        if self.document_down:
            raise httpx.ConnectError("refused", request=request)
        parts = request.url.path.split("/")  # ['', 'api', 'v1', 'documents', id, 'content']
        if request.url.path == "/api/v1/documents":
            rel = request.url.params.get("relatedEntityId")
            items = [
                d
                for d in reversed(list(self.documents.values()))  # newest first, like document-service
                if (rel is None or d["relatedEntityId"] == rel) and self._visible(request, d["ownerCustomerId"])
            ]
            return httpx.Response(200, json={"items": items, "total": len(items), "page": 1, "pageSize": 20})
        doc = self.documents.get(parts[4]) if len(parts) > 4 else None
        if doc is None or not self._visible(request, doc["ownerCustomerId"]):
            return httpx.Response(404, json={"error": {"code": "DOCUMENT_NOT_FOUND", "message": "Document not found"}})
        if len(parts) > 5 and parts[5] == "content":
            if doc["id"] in self.unreadable_content:
                return httpx.Response(
                    503, json={"error": {"code": "DEPENDENCY_UNAVAILABLE", "message": "File storage is temporarily unavailable."}}
                )
            return httpx.Response(200, content=self.contents[doc["id"]], headers={"content-type": "application/pdf"})
        return httpx.Response(200, json=doc)

    def _claims(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/claims/document-checklist":
            return httpx.Response(
                200,
                json={
                    "claimType": request.url.params.get("claimType"),
                    "required": [
                        {"key": "DISCHARGE_SUMMARY", "label": "Hospital discharge summary", "hint": "Signed by the hospital"},
                        {"key": "FINAL_BILL", "label": "Final hospital bill", "hint": "The final bill"},
                        {"key": "PAYMENT_RECEIPT", "label": "Payment receipt", "hint": "Proof of payment"},
                    ],
                    "optional": [],
                },
            )
        if request.method != "GET":  # the agents must never change a claim
            return httpx.Response(405, json={"error": {"code": "NOT_ALLOWED", "message": "read-only fake"}})
        if request.url.path == "/api/v1/claims":  # search by claim number; customers only see their own
            q = (request.url.params.get("q") or "").upper()
            items = [c for c in self.claims.values() if q in c["claimNo"].upper() and self._visible(request, c["customerId"])]
            return httpx.Response(200, json={"items": items, "total": len(items), "page": 1, "pageSize": 20})
        parts = request.url.path.split("/")  # ['', 'api', 'v1', 'claims', id, 'assessment']
        claim = self.claims.get(parts[4])
        if claim is None or not self._visible(request, claim["customerId"]):
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "Claim not found"}})
        if len(parts) > 5 and parts[5] == "assessment":
            if caller_of(request)[1] != "staff":
                return httpx.Response(403, json={"error": {"code": "FORBIDDEN", "message": "Staff only"}})
            view = self.assessments.get(parts[4])
            return httpx.Response(200, json=view or {"claimId": parts[4], "latest": None, "latestCompleted": None, "aiOutcome": None})
        return httpx.Response(200, json=claim)

    def _policy(self, request: httpx.Request) -> httpx.Response:
        if self.policy_down:
            raise httpx.ConnectError("refused", request=request)
        pol = self.policies.get(request.url.path.rsplit("/", 1)[-1])
        if pol is None or not self._visible(request, pol["customerId"]):
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "Policy not found"}})
        return httpx.Response(200, json=pol)

    def _customer(self, request: httpx.Request) -> httpx.Response:
        sub, typ = caller_of(request)
        key = sub if request.url.path.endswith("/me") else request.url.path.rsplit("/", 1)[-1]
        if request.url.path.endswith("/me") and typ != "customer":
            return httpx.Response(403, json={"error": {"code": "FORBIDDEN", "message": "Customers only"}})
        profile = self.customers.get(key)
        if profile is None or not self._visible(request, key):
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "Customer not found"}})
        return httpx.Response(200, json=profile)

    def calls(self, host: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host]


def _test_database_url() -> str:
    url = os.environ.get("AGENT_TEST_DATABASE_URL") or Settings().test_database_url
    if not url:
        raise RuntimeError(
            "No agent test database. Run: python scripts/devtool.py setup-db, then "
            "python scripts/devtool.py init-env --service agent-service --force (or set AGENT_TEST_DATABASE_URL)."
        )
    return url


@pytest.fixture(scope="session")
def db() -> Database:
    d = Database(_test_database_url())
    reset_database(d.engine, Base.metadata)  # refuses any database whose name does not end in _test
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        cors_origins="",
        log_json=False,
        app_env="test",
        event_bus="memory",
        assistant_url="http://assistant.test",
        product_url="http://product.test",
        document_url="http://document.test",
        claims_url="http://claims.test",
        customer_url="http://customer.test",
        policy_url="http://policy.test",
        ocr_provider="none",
        foundry_endpoint="",
        foundry_model_deployment="",
    )


@pytest.fixture
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture
def services() -> FakeServices:
    return FakeServices()


@pytest.fixture
def make_client(settings: Settings, db: Database, tokens: TokenFactory, services: FakeServices) -> Iterator[Callable[..., TestClient]]:
    """make_client(chat_model=..., service_token=...) builds the app with test doubles; closed after the test."""
    opened: list[TestClient] = []

    def make(**hooks: Any) -> TestClient:
        hooks.setdefault("chat_model", None)
        hooks.setdefault("ocr", None)
        hooks.setdefault("service_token", lambda: tokens.token(uuid.uuid4(), ["SERVICE"], "service"))
        app = create_application(
            settings, db=db, bus=InMemoryBroker(), verifier=tokens.verifier(), transport=httpx.MockTransport(services.handler), **hooks
        )
        c = TestClient(app)
        c.__enter__()
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


@pytest.fixture
def as_user(tokens: TokenFactory) -> Callable[..., dict[str, str]]:
    """Headers for a signed-in user: as_user() = a new customer, as_user(uid) = that customer, as_user(role=...) = staff."""

    def make(user_id: uuid.UUID | None = None, role: str = "CUSTOMER") -> dict[str, str]:
        uid = user_id or uuid.uuid4()
        typ = "customer" if role == "CUSTOMER" else ("service" if role == "SERVICE" else "staff")
        return {"authorization": f"Bearer {tokens.token(uid, [role], typ, f'{uid.hex[:8]}@example.com')}"}

    return make
