import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from assistant_service import models  # noqa: F401  (register tables)
from assistant_service.config import Settings
from assistant_service.db import Base
from assistant_service.main import create_application
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory, reset_database, truncate_all

PLANS: list[dict[str, Any]] = [
    {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "FAM-SHIELD",
        "name": "Family Shield Floater",
        "categoryName": "Health",
        "planType": "FAMILY_FLOATER",
        "tagline": "One sum insured for the whole family",
        "description": "Floater cover for self, spouse and children.",
        "minEntryAge": 18,
        "maxEntryAge": 65,
        "maxMembers": 6,
        "policyTermYears": 1,
        "sumInsuredOptions": [500000, 1000000],
        "coverage": [{"name": "Maternity", "description": "Delivery expenses", "limit": "Rs 50,000"}],
        "exclusions": ["Cosmetic surgery"],
        "waitingPeriods": [{"condition": "Pre-existing diseases", "months": 36}],
        "keyFeatures": ["No room rent capping"],
        "isActive": True,
        "startingPremiumHint": "8500.00",
    },
    {"id": "22222222-2222-2222-2222-222222222222", "code": "OLD", "name": "Retired Plan", "isActive": False},
]


class FakeGenerator:
    name = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[Any], list[Any]]] = []
        self.contexts: list[Any] = []

    def generate(self, question: str, hits: list[Any], history: list[Any], ctx: Any = None) -> Any:
        from assistant_service.generator import Generated

        self.calls.append((question, hits, history))
        self.contexts.append(ctx)
        return Generated(f"answer to: {question}", self.name)


def _test_database_url() -> str:
    url = os.environ.get("ASSISTANT_TEST_DATABASE_URL") or Settings().test_database_url
    if not url:
        raise RuntimeError(
            "No assistant test database. Run: python scripts/devtool.py setup-db, then "
            "python scripts/devtool.py init-env --service assistant-service --force (or set ASSISTANT_TEST_DATABASE_URL)."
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
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        cors_origins="",
        anthropic_api_key="",
        log_json=False,
        app_env="test",
        event_bus="memory",
        ingestion_enabled=False,  # tests drive the worker with run_until_idle()
        knowledge_storage_dir=str(tmp_path / "kb"),
        chunk_size_chars=400,
        chunk_overlap_chars=80,
    )


@pytest.fixture
def generator() -> FakeGenerator:
    return FakeGenerator()


# What the policy/claims/payment APIs return for one customer, including fields that must never reach the model.
ACCOUNT_RAW: dict[str, list[dict[str, Any]]] = {
    "policies": [
        {
            "policyNo": "POL-2026-000123",
            "planName": "Family Shield Floater",
            "status": "ACTIVE",
            "startDate": "2026-04-01",
            "endDate": "2027-03-31",
            "sumInsured": 500000,
            "remainingSumInsured": "455000.00",
            "renewalOpen": False,
            "members": [{"fullName": "Asha", "preExistingDiseases": True, "smoker": False}],
            "proposer": {"fullName": "Asha", "dateOfBirth": "1985-01-01"},
            "nominee": {"fullName": "Ravi"},
        }
    ],
    "applications": [],
    "claims": [
        {
            "claimNo": "CLM-2026-000045",
            "policyNo": "POL-2026-000123",
            "incidentDate": "2026-10-02",
            "claimedAmount": "45000.00",
            "approvedAmount": None,
            "status": "UNDER_REVIEW",
            "claimType": "CRITICAL_ILLNESS",
            "memberName": "Asha",
        }
    ],
    "payments": [],
}


class FakeAccountFetcher:
    def __init__(self) -> None:
        self.tokens: list[str] = []

    def __call__(self, token: str) -> Any:
        from assistant_service.account import SECTIONS, AccountSnapshot, allow

        self.tokens.append(token)
        return AccountSnapshot(records={k: [allow(r, f) for r in ACCOUNT_RAW[k]] for k, _t, f, _p in SECTIONS})


@pytest.fixture
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture
def account() -> FakeAccountFetcher:
    return FakeAccountFetcher()


@pytest.fixture
def client(
    settings: Settings, db: Database, generator: FakeGenerator, tokens: TokenFactory, account: FakeAccountFetcher
) -> Iterator[TestClient]:
    app = create_application(
        settings,
        db=db,
        bus=InMemoryBroker(),
        generator=generator,
        fetch_plans=lambda: PLANS,
        verifier=tokens.verifier(),
        account_fetcher=account,
    )
    with TestClient(app) as c:
        yield c


@pytest.fixture
def plans() -> list[dict[str, Any]]:
    return PLANS
