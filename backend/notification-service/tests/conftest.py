from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.events import EventEnvelope, process_event
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all
from notification_service.config import Settings
from notification_service.db import INFRA, Base
from notification_service.main import create_application
from notification_service.service import build_handlers


class Capture:
    def __init__(self, name: str, fail: bool = False) -> None:
        self.name, self.fail, self.sent = name, fail, []  # type: ignore[var-annotated]

    def send(self, to: str, *args: str) -> None:
        if self.fail:
            raise RuntimeError("provider down")
        self.sent.append((to, *args))


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def db() -> Database:
    d = Database(test_settings(Settings, "NOTIFICATION_TEST_DATABASE_URL").database_url)
    reset_database(d.engine, Base.metadata)
    return d


@pytest.fixture(autouse=True)
def _clean(db: Database) -> None:
    truncate_all(db.engine, Base.metadata)


@pytest.fixture
def providers() -> dict[str, Capture]:
    return {"email": Capture("email"), "sms": Capture("sms", fail=True)}


@pytest.fixture
def client(db: Database, tokens: TokenFactory, providers: dict[str, Capture]) -> Iterator[TestClient]:
    app = create_application(
        test_settings(Settings, "NOTIFICATION_TEST_DATABASE_URL"),
        db=db,
        verifier=tokens.verifier(),
        bus=InMemoryBroker(),
        email=providers["email"],
        sms=providers["sms"],
    )  # type: ignore[arg-type]
    with TestClient(app) as c:
        yield c


@pytest.fixture
def deliver(db: Database, providers: dict[str, Capture]):  # type: ignore[no-untyped-def]
    handlers = build_handlers(providers["email"], providers["sms"])  # type: ignore[arg-type]

    def _deliver(event_type: str, payload: dict[str, Any]) -> bool:
        return process_event(
            db, INFRA[1], handlers, EventEnvelope(event_type=event_type, producer="test", payload=payload).model_dump(mode="json")
        )

    return _deliver
