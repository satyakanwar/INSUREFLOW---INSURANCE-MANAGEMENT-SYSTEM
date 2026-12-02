"""Test helpers: RSA keys, token factory, database reset guarded against non-test databases."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import MetaData
from sqlalchemy.engine import Engine, make_url

from .security import TokenVerifier


class TokenFactory:
    def __init__(self, issuer: str = "insureflow-auth", audience: str = "insureflow") -> None:
        self.issuer, self.audience = issuer, audience
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_pem = self.private_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    def verifier(self) -> TokenVerifier:
        return TokenVerifier(issuer=self.issuer, audience=self.audience, public_key_pem=self.public_pem)

    def token(self, sub: Any, roles: list[str], typ: str, email: str | None = None, ttl: int = 900, **extra: Any) -> str:
        now = datetime.now(UTC)
        claims = {
            "sub": str(sub),
            "roles": roles,
            "typ": typ,
            "email": email,
            "name": extra.pop("name", None),
            "iss": self.issuer,
            "aud": self.audience,
            "iat": now,
            "exp": now + timedelta(seconds=ttl),
            "jti": str(uuid.uuid4()),
            "token_use": "access",
            **extra,
        }
        return jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": "test"})

    def customer(self, user_id: uuid.UUID, email: str = "customer@example.com") -> str:
        return self.token(user_id, ["CUSTOMER"], "customer", email)

    def staff(self, user_id: uuid.UUID, *roles: str) -> str:
        return self.token(user_id, list(roles), "staff", "staff@example.com")

    def service(self, name: str = "test-service") -> str:
        return self.token(name, ["SERVICE"], "service")


def assert_test_database(url: str) -> None:
    db_name = make_url(url).database or ""
    if not (db_name.endswith("_test") or (db_name.endswith(".db") and "test" in db_name) or db_name == ":memory:"):
        raise RuntimeError(f"Refusing to reset non-test database {db_name!r}. Test DB names must end with _test.")


def reset_database(engine: Engine, metadata: MetaData) -> None:
    assert_test_database(str(engine.url))
    metadata.drop_all(engine)
    metadata.create_all(engine)


def truncate_all(engine: Engine, metadata: MetaData) -> None:
    assert_test_database(str(engine.url))
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            names = ", ".join(f'"{t.name}"' for t in metadata.sorted_tables)
            if names:
                conn.exec_driver_sql(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
        else:
            for table in reversed(metadata.sorted_tables):
                conn.execute(table.delete())
