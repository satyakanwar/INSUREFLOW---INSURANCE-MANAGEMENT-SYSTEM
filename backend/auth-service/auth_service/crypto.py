"""Password hashing (Argon2id), password policy, opaque token helpers and RS256 key management."""

import base64
import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from insureflow_common.errors import AppError

_hasher = PasswordHasher()  # argon2id with library defaults (OWASP-aligned)
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")


def validate_password_policy(password: str) -> None:
    problems = []
    if len(password) < 10:
        problems.append("at least 10 characters")
    if len(password) > 128:
        problems.append("at most 128 characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        problems.append("both letters and digits")
    if problems:
        raise AppError("Password must contain " + ", ".join(problems), code="WEAK_PASSWORD", status_code=422)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_opaque_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, sha256_hex(raw)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def generate_rsa_keypair(private_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    public_path = private_path.with_name(private_path.stem.replace("private", "public") + ".pem")
    public_path.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))


class KeyManager:
    def __init__(self, private_key_pem: bytes, issuer: str, audience: str) -> None:
        key = serialization.load_pem_private_key(private_key_pem, password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise RuntimeError("JWT signing key must be an RSA private key")
        self.private_key: rsa.RSAPrivateKey = key
        self.public_key: rsa.RSAPublicKey = key.public_key()
        der = self.public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.kid = hashlib.sha256(der).hexdigest()[:16]
        self.issuer, self.audience = issuer, audience

    @classmethod
    def from_path(cls, path: str, issuer: str, audience: str) -> "KeyManager":
        p = Path(path)
        if not p.exists():
            raise RuntimeError(f"JWT private key not found at {p}. Run: python scripts/devtool.py init-env")
        return cls(p.read_bytes(), issuer, audience)

    def jwks(self) -> dict[str, Any]:
        numbers = self.public_key.public_numbers()

        def b64(n: int) -> str:
            raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        return {"keys": [{"kty": "RSA", "use": "sig", "alg": "RS256", "kid": self.kid, "n": b64(numbers.n), "e": b64(numbers.e)}]}

    def issue(self, sub: str, roles: list[str], typ: str, ttl_seconds: int, email: str | None = None, name: str | None = None) -> str:
        now = datetime.now(UTC)
        claims = {
            "sub": sub,
            "roles": roles,
            "typ": typ,
            "email": email,
            "name": name,
            "iss": self.issuer,
            "aud": self.audience,
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(seconds=ttl_seconds),
            "jti": str(uuid.uuid4()),
            "token_use": "access",
        }
        return jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": self.kid})
