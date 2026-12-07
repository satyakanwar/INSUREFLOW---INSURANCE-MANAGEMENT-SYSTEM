from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from customer_service.config import Settings
from customer_service.db import INFRA, Base
from customer_service.main import create_application
from customer_service.service import handlers
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.events import EventEnvelope, process_event
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


def settings() -> Settings:
    return test_settings(
        Settings,
        "CUSTOMER_TEST_DATABASE_URL",
        kyc_ai_worker_enabled=False,  # tests drive the KYC worker directly
        foundry_endpoint="",
        ocr_provider="none",
    )


@pytest.fixture(scope="session")
def db() -> Database:
    d = Database(settings().database_url)
    reset_database(d.engine, Base.metadata)
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def client(db: Database, tokens: TokenFactory) -> Iterator[TestClient]:
    app = create_application(
        settings(), db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), document_client=None, chat_model=None, ocr=None
    )
    with TestClient(app) as c:
        yield c


@pytest.fixture
def deliver(db: Database):  # type: ignore[no-untyped-def]
    def _deliver(event_type: str, payload: dict, event_id=None) -> bool:  # type: ignore[no-untyped-def]
        env = EventEnvelope(event_type=event_type, producer="test", payload=payload)
        if event_id:
            env.event_id = event_id
        return process_event(db, INFRA[1], handlers, env.model_dump(mode="json"))

    return _deliver
