import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from document_service.config import Settings
from document_service.db import INFRA, Base
from document_service.handlers import build_handlers
from document_service.main import create_application
from document_service.storage import LocalFileStorage
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.events import EventEnvelope, process_event
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import TokenFactory, reset_database, truncate_all

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class FakeOwners:
    def __init__(self) -> None:
        self.owners: dict[str, uuid.UUID] = {}

    def get(self, path: str, params: Any = None) -> Any:
        from insureflow_common.errors import NotFoundError

        eid = path.split("/")[-2]
        if eid not in self.owners:
            raise NotFoundError("not found")
        return {"customerId": str(self.owners[eid])}


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture(scope="session")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return test_settings(
        Settings,
        "DOCUMENT_TEST_DATABASE_URL",
        download_signing_key="test-signing-key",
        max_upload_mb=1,
        local_storage_dir=str(tmp_path_factory.mktemp("storage")),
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
def owners() -> FakeOwners:
    return FakeOwners()


@pytest.fixture
def storage(settings: Settings) -> LocalFileStorage:
    return LocalFileStorage(settings.local_storage_dir)


@pytest.fixture
def client(settings: Settings, db: Database, tokens: TokenFactory, owners: FakeOwners, storage: LocalFileStorage) -> Iterator[TestClient]:
    app = create_application(
        settings, db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), clients={"policy": owners, "claims": owners}, storage=storage
    )
    with TestClient(app) as c:
        yield c


@pytest.fixture
def deliver(db: Database, settings: Settings, storage: LocalFileStorage, owners: FakeOwners):  # type: ignore[no-untyped-def]
    handlers = build_handlers(settings, storage, {"policy": owners, "claims": owners})

    def _deliver(event_type: str, payload: dict[str, Any]) -> bool:
        return process_event(
            db, INFRA[1], handlers, EventEnvelope(event_type=event_type, producer="test", payload=payload).model_dump(mode="json")
        )

    return _deliver


__all__ = ["PDF", "PNG", "Path"]
