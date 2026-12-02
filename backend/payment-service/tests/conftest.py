import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.errors import BusinessRuleError
from insureflow_common.events import EventEnvelope, process_event
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all
from payment_service.config import Settings
from payment_service.db import INFRA, Base
from payment_service.handlers import build_handlers
from payment_service.main import create_application


class FakePolicy:
    def __init__(self) -> None:
        self.payables: dict[str, dict[str, Any]] = {}

    def add(self, customer: uuid.UUID, amount: str = "12000.00") -> str:
        ref = str(uuid.uuid4())
        self.payables[ref] = {"amount": amount, "customerId": str(customer), "currency": "INR", "description": "First premium (test)"}
        return ref

    def get(self, path: str, params: Any = None) -> Any:
        ref = params["referenceId"]
        if ref not in self.payables:
            raise BusinessRuleError("not payable", code="NOT_PAYABLE")
        return self.payables[ref]


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def settings() -> Settings:
    return test_settings(Settings, "PAYMENT_TEST_DATABASE_URL", mock_payment_secret="test-mock-secret-0123456789")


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
    app = create_application(settings, db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), clients={"policy": policy})
    with TestClient(app) as c:
        yield c


@pytest.fixture
def deliver(db: Database, settings: Settings):  # type: ignore[no-untyped-def]
    handlers = build_handlers(settings)

    def _deliver(event_type: str, payload: dict[str, Any]) -> bool:
        env = EventEnvelope(event_type=event_type, producer="test", payload=payload)
        return process_event(db, INFRA[1], handlers, env.model_dump(mode="json"))

    return _deliver
