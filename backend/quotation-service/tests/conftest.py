import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.errors import NotFoundError
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all
from quotation_service.config import Settings
from quotation_service.db import Base
from quotation_service.main import create_application

PLAN_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
FLOATER_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def pricing(plan_type: str = "INDIVIDUAL", tax: str = "0.00") -> dict[str, Any]:
    floater = plan_type == "FAMILY_FLOATER"
    return {
        "plan": {
            "id": str(FLOATER_ID if floater else PLAN_ID),
            "code": "FAM" if floater else "IND",
            "name": "Test Plan",
            "planType": plan_type,
            "line": "HEALTH",
            "isActive": True,
            "sumInsuredOptions": [300000, 500000, 1000000],
            "maxMembers": 6 if floater else 1,
            "minEntryAge": 18,
            "maxEntryAge": 65,
            "minMemberAge": 0 if floater else 18,
        },
        "rating": {
            "version": 3,
            "ageBands": [{"minAge": 0, "maxAge": 35, "ratePerLakh": "340"}, {"minAge": 36, "maxAge": 65, "ratePerLakh": "470"}],
            "memberFactors": {"1": 1.0, "2": 1.6, "3": 1.9, "4": 2.15},
            "loadings": {"smoker": 15, "preExisting": 20},
            "discounts": {"online": 5},
            "minPremium": "2500",
        },
        "taxRatePercent": tax,
        "taxCode": "GST",
    }


class FakeProduct:
    def get(self, path: str, params: Any = None) -> Any:
        if str(PLAN_ID) in path:
            return pricing()
        if str(FLOATER_ID) in path:
            return pricing("FAMILY_FLOATER")
        raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")


class FakePolicy:
    def __init__(self) -> None:
        self.owner = uuid.uuid4()

    def get(self, path: str, params: Any = None) -> Any:
        return {
            "customerId": str(self.owner),
            "planId": str(PLAN_ID),
            "sumInsured": 500000,
            "nextTermStart": "2027-01-15",
            "members": [{"relationship": "SELF", "dateOfBirth": "1990-01-20", "smoker": False, "preExisting": False}],
        }


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def db() -> Database:
    d = Database(test_settings(Settings, "QUOTATION_TEST_DATABASE_URL").database_url)
    reset_database(d.engine, Base.metadata)
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def policy() -> FakePolicy:
    return FakePolicy()


@pytest.fixture
def client(db: Database, tokens: TokenFactory, policy: FakePolicy) -> Iterator[TestClient]:
    app = create_application(
        test_settings(Settings, "QUOTATION_TEST_DATABASE_URL"),
        db=db,
        verifier=tokens.verifier(),
        bus=InMemoryBroker(),
        clients={"product": FakeProduct(), "policy": policy},
    )
    with TestClient(app) as c:
        yield c
