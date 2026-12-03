import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from claims_service.config import Settings
from claims_service.db import Base
from claims_service.main import create_application
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all


class FakePolicy:
    def __init__(self) -> None:
        self.owner = uuid.uuid4()
        self.policy_id = uuid.uuid4()
        self.remaining = Decimal("1000000.00")
        self.status = "ACTIVE"
        self.plan_id = uuid.uuid4()
        self.first_start = "2026-01-01"
        self.pre_existing = False
        self.down = False

    def get(self, path: str, params: Any = None) -> Any:
        if self.down:
            from insureflow_common.errors import DependencyUnavailableError

            raise DependencyUnavailableError("policy-service is unavailable")
        params = params or {}
        reasons = [] if self.status == "ACTIVE" else [f"Policy is {self.status}"]
        if params.get("memberId") not in (None, "m-self"):
            reasons.append("Member is not covered by this policy")
        return {
            "eligible": not reasons,
            "reasons": reasons,
            "policyId": str(self.policy_id),
            "policyNo": "POL-HEA-2026-000001",
            "customerId": str(self.owner),
            "planName": "CareFirst Individual",
            "planType": "INDIVIDUAL",
            "status": self.status,
            "sumInsured": 1000000,
            "remainingSumInsured": str(self.remaining),
            "startDate": "2026-01-01",
            "endDate": "2026-12-31",
            "member": {"memberId": "m-self", "fullName": "Priya Sharma", "relationship": "SELF", "preExisting": self.pre_existing},
            "planId": str(self.plan_id),
            "planCode": "IND-HLT-01",
            "firstStartDate": self.first_start,
        }


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def settings() -> Settings:
    return test_settings(
        Settings,
        "CLAIMS_TEST_DATABASE_URL",
        high_value_claim_limit=500000,
        claim_ai_worker_enabled=False,  # tests drive the assessment worker directly
        foundry_endpoint="",
        ocr_provider="none",
    )


@pytest.fixture(scope="session")
def db(settings: Settings) -> Database:
    d = Database(settings.database_url)
    reset_database(d.engine, Base.metadata)
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def policy() -> FakePolicy:
    return FakePolicy()


@pytest.fixture
def client(settings: Settings, db: Database, tokens: TokenFactory, policy: FakePolicy) -> Iterator[TestClient]:
    app = create_application(
        settings, db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), clients={"policy": policy}, chat_model=None, ocr=None
    )
    with TestClient(app) as c:
        yield c


def claim_body(policy: FakePolicy, amount: str = "85000.00", member: str = "m-self") -> dict[str, Any]:
    return {
        "policyId": str(policy.policy_id),
        "memberId": member,
        "claimType": "HOSPITALISATION",
        "incidentDate": str(date.today()),
        "hospitalName": "City Care Hospital, Pune",
        "diagnosisSummary": "Acute appendicitis, laparoscopic appendectomy",
        "claimedAmount": amount,
        "documentIds": [str(uuid.uuid4())],
    }
