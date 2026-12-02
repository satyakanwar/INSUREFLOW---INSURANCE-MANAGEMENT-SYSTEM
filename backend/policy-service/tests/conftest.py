import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database, utcnow
from insureflow_common.errors import ConflictError
from insureflow_common.events import EventEnvelope, process_event
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all
from policy_service.config import Settings
from policy_service.db import INFRA, Base
from policy_service.handlers import build_handlers
from policy_service.main import create_application


class FakeQuotation:
    def __init__(self) -> None:
        self.quotes: dict[str, dict[str, Any]] = {}

    def add(
        self,
        customer_id: uuid.UUID,
        members: list[dict[str, Any]],
        purpose: str = "NEW",
        policy_id: str | None = None,
        total: str = "12000.00",
    ) -> str:
        qid = str(uuid.uuid4())
        self.quotes[qid] = {
            "id": qid,
            "customerId": str(customer_id),
            "planId": str(uuid.uuid4()),
            "planCode": "FAM-FLT-01",
            "planName": "FamilyShield Floater",
            "planType": "FAMILY_FLOATER",
            "line": "HEALTH",
            "sumInsured": 1000000,
            "totalPremium": total,
            "purpose": purpose,
            "status": "ACTIVE",
            "policyId": policy_id,
            "quoteNo": "QTE-2026-000001",
            "ratingVersion": 1,
            "breakdown": [],
            "netPremium": total,
            "taxCode": "GST",
            "taxRate": "0.00",
            "taxAmount": "0.00",
            "validUntil": "2099-01-01T00:00:00Z",
            "createdAt": utcnow().isoformat(),
            "members": members,
        }
        return qid

    def get(self, path: str, params: Any = None) -> Any:
        return self.quotes[path.rsplit("/", 1)[-1]]

    def post(self, path: str, json: Any = None) -> Any:
        q = self.quotes[path.split("/")[-2]]
        if q["status"] == "USED" and q.get("ref") != json["referenceId"]:
            raise ConflictError("used", code="QUOTE_ALREADY_USED")
        q["status"], q["ref"] = "USED", json["referenceId"]
        return q


class FakeCustomer:
    kyc = "NOT_SUBMITTED"

    def get(self, path: str, params: Any = None) -> Any:
        return {
            "fullName": "Priya Sharma",
            "email": "priya@example.com",
            "phone": "+919812345678",
            "dateOfBirth": "1988-04-02",
            "kycStatus": self.kyc,
        }


def years_ago(n: int) -> str:
    t = date.today()
    return str(t.replace(year=t.year - n))


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def settings() -> Settings:
    return test_settings(Settings, "POLICY_TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def db(settings: Settings) -> Database:
    d = Database(settings.database_url)
    reset_database(d.engine, Base.metadata)
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def fakes() -> dict[str, Any]:
    return {"quotation": FakeQuotation(), "customer": FakeCustomer()}


@pytest.fixture
def client(settings: Settings, db: Database, tokens: TokenFactory, fakes: dict[str, Any]) -> Iterator[TestClient]:
    app = create_application(settings, db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), clients=fakes, run_scheduler=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def deliver(db: Database, settings: Settings, fakes: dict[str, Any]):  # type: ignore[no-untyped-def]
    handlers = build_handlers(settings, fakes)

    def _deliver(event_type: str, payload: dict[str, Any], event_id: uuid.UUID | None = None) -> bool:
        env = EventEnvelope(event_type=event_type, producer="test", payload=payload)
        if event_id:
            env.event_id = event_id
        return process_event(db, INFRA[1], handlers, env.model_dump(mode="json"))

    return _deliver
