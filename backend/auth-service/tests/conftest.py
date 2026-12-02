from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from auth_service.config import Settings
from auth_service.crypto import KeyManager
from auth_service.db import Base, OutboxEvent
from auth_service.main import create_application
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.pytest_support import test_settings
from insureflow_common.testing import reset_database, truncate_all


@pytest.fixture(scope="session")
def keys() -> KeyManager:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return KeyManager(pem, "insureflow-auth", "insureflow")


@pytest.fixture(scope="session")
def settings() -> Settings:
    return test_settings(
        Settings, "AUTH_TEST_DATABASE_URL", service_clients='{"policy-service":"s3cret-policy-client"}', max_failed_logins=3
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
def client(settings: Settings, db: Database, keys: KeyManager) -> Iterator[TestClient]:
    app = create_application(settings, db=db, keys=keys, bus=InMemoryBroker())
    with TestClient(app) as c:
        yield c


def outbox_types(db: Database) -> list[str]:
    from sqlalchemy import select

    with db.session() as s:
        return [r.event_type for r in s.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at))]


def make_staff(db: Database, email: str, roles: list[str], password: str = "Staffpass123") -> None:
    from auth_service.crypto import hash_password
    from auth_service.models import User, UserRole

    with db.session() as s:
        u = User(email=email, full_name="Staff Member", user_type="staff", password_hash=hash_password(password), email_verified=True)
        u.roles = [UserRole(role=r) for r in roles]
        s.add(u)
        s.commit()
