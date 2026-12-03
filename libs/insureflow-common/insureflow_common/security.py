"""JWT verification (RS256 via JWKS) and role/permission checks used by every service."""

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, Request

from .context import user_id_var
from .errors import ForbiddenError, UnauthorizedError

log = logging.getLogger("insureflow.security")

CUSTOMER = "CUSTOMER"
ADMIN = "ADMIN"
UNDERWRITER = "UNDERWRITER"
CLAIMS_OFFICER = "CLAIMS_OFFICER"
SUPER_ADMIN = "SUPER_ADMIN"
SERVICE = "SERVICE"
STAFF_ROLES = frozenset({ADMIN, UNDERWRITER, CLAIMS_OFFICER, SUPER_ADMIN})
ALL_ROLES = STAFF_ROLES | {CUSTOMER}

_ADMIN_PERMS = {
    "customers:read",
    "customers:manage",
    "kyc:verify",
    "products:write",
    "applications:read",
    "applications:assign",
    "applications:decide",
    "policies:read",
    "policies:manage",
    "payments:read",
    "payments:refund",
    "claims:read",
    "claims:assign",
    "claims:decide",
    "claims:settle",
    "claims:approve_high",
    "documents:read",
    "documents:verify",
    "audit:read",
    "reports:read",
    "users:read",
    "notifications:read",
    "knowledge:manage",  # assistant knowledge base: upload, edit, re-index and delete documents (BR-KB-01)
}

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    CUSTOMER: frozenset({"self:read", "self:write"}),
    UNDERWRITER: frozenset(
        {
            "customers:read",
            "kyc:verify",
            "applications:read",
            "applications:decide",
            "policies:read",
            "documents:read",
            "documents:verify",
            "users:read",
        }
    ),
    CLAIMS_OFFICER: frozenset(
        {
            "customers:read",
            "policies:read",
            "claims:read",
            "claims:decide",
            "claims:settle",
            "documents:read",
            "documents:verify",
            "users:read",
        }
    ),
    ADMIN: frozenset(_ADMIN_PERMS),
    SUPER_ADMIN: frozenset(_ADMIN_PERMS | {"users:manage", "roles:manage"}),
    SERVICE: frozenset({"internal"}),
}


def permissions_for(roles: frozenset[str] | set[str] | list[str]) -> frozenset[str]:
    perms: set[str] = set()
    for r in roles:
        perms |= ROLE_PERMISSIONS.get(r, frozenset())
    return frozenset(perms)


@dataclass(frozen=True)
class Principal:
    sub: uuid.UUID | str
    roles: frozenset[str]
    typ: str  # customer | staff | service
    email: str | None = None
    name: str | None = None
    perms: frozenset[str] = field(default_factory=frozenset)

    @property
    def user_id(self) -> uuid.UUID:
        return self.sub if isinstance(self.sub, uuid.UUID) else uuid.UUID(str(self.sub))

    @property
    def is_customer(self) -> bool:
        return self.typ == "customer" and CUSTOMER in self.roles

    @property
    def is_staff(self) -> bool:
        return self.typ == "staff" and bool(self.roles & STAFF_ROLES)

    @property
    def is_service(self) -> bool:
        return self.typ == "service" and SERVICE in self.roles

    @property
    def primary_role(self) -> str:
        for r in (SUPER_ADMIN, ADMIN, UNDERWRITER, CLAIMS_OFFICER, CUSTOMER, SERVICE):
            if r in self.roles:
                return r
        return "UNKNOWN"

    def has(self, *perms: str) -> bool:
        return all(p in self.perms for p in perms)


class TokenVerifier:
    """Verifies RS256 access tokens. Keys come from a PEM file (tests) or the Auth JWKS endpoint (cached)."""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        jwks_url: str = "",
        public_key_pem: str | bytes | None = None,
        public_key_path: str = "",
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.jwks_url = jwks_url
        self._static_key: Any = None
        if public_key_path and Path(public_key_path).exists():
            public_key_pem = Path(public_key_path).read_bytes()
        if public_key_pem:
            from cryptography.hazmat.primitives.serialization import load_pem_public_key

            pem = public_key_pem.encode() if isinstance(public_key_pem, str) else public_key_pem
            self._static_key = load_pem_public_key(pem)
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def _refresh_jwks(self) -> None:
        with self._lock:
            if time.monotonic() - self._fetched_at < 30 and self._keys:
                return
            try:
                resp = httpx.get(self.jwks_url, timeout=3.0)
                resp.raise_for_status()
                jwks = jwt.PyJWKSet.from_dict(resp.json())
                self._keys = {k.key_id: k.key for k in jwks.keys if k.key_id}
                self._fetched_at = time.monotonic()
            except Exception as exc:
                log.warning("Could not fetch JWKS from %s: %s", self.jwks_url, exc)
                raise UnauthorizedError("Authentication service unavailable", code="AUTH_UNAVAILABLE") from exc

    def _key_for(self, kid: str | None) -> Any:
        if self._static_key is not None:
            return self._static_key
        if not kid:
            raise UnauthorizedError("Token has no key id", code="INVALID_TOKEN")
        if kid not in self._keys:
            self._refresh_jwks()
        key = self._keys.get(kid)
        if key is None:
            raise UnauthorizedError("Unknown signing key", code="INVALID_TOKEN")
        return key

    def verify(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Malformed token", code="INVALID_TOKEN") from exc
        if header.get("alg") != "RS256":
            raise UnauthorizedError("Unsupported token algorithm", code="INVALID_TOKEN")
        key = self._key_for(header.get("kid"))
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("Token expired", code="TOKEN_EXPIRED") from exc
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Invalid token", code="INVALID_TOKEN") from exc
        if claims.get("token_use") != "access":
            raise UnauthorizedError("Not an access token", code="INVALID_TOKEN")
        roles = frozenset(claims.get("roles", []))
        typ = claims.get("typ", "")
        if typ == "service":
            sub: uuid.UUID | str = str(claims["sub"])
        else:
            try:
                sub = uuid.UUID(claims["sub"])
            except ValueError as exc:
                raise UnauthorizedError("Invalid subject", code="INVALID_TOKEN") from exc
        return Principal(
            sub=sub,
            roles=roles,
            typ=typ,
            email=claims.get("email"),
            name=claims.get("name"),
            perms=permissions_for(roles),
        )


def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def get_principal(request: Request) -> Principal:
    token = _bearer(request)
    if not token:
        raise UnauthorizedError("Authentication required")
    verifier: TokenVerifier = request.app.state.verifier
    principal = verifier.verify(token)
    user_id_var.set(str(principal.sub))
    request.state.principal = principal
    return principal


def get_optional_principal(request: Request) -> Principal | None:
    return get_principal(request) if _bearer(request) else None


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
OptionalPrincipal = Annotated[Principal | None, Depends(get_optional_principal)]


def require_permissions(*perms: str) -> Callable[[Principal], Principal]:
    def dep(principal: CurrentPrincipal) -> Principal:
        if not principal.has(*perms):
            raise ForbiddenError("You do not have permission for this action")
        return principal

    return dep


def require_customer(principal: CurrentPrincipal) -> Principal:
    if not principal.is_customer:
        raise ForbiddenError("Customer account required")
    return principal


def require_staff(principal: CurrentPrincipal) -> Principal:
    if not principal.is_staff:
        raise ForbiddenError("Staff account required")
    return principal


def require_service(principal: CurrentPrincipal) -> Principal:
    if not principal.is_service:
        raise ForbiddenError("Internal endpoint")
    return principal


CustomerPrincipal = Annotated[Principal, Depends(require_customer)]
StaffPrincipal = Annotated[Principal, Depends(require_staff)]
ServicePrincipal = Annotated[Principal, Depends(require_service)]


def ensure_owner_or_perm(principal: Principal, owner_id: uuid.UUID | None, perm: str) -> None:
    """Customers may only touch their own records; staff need the permission. Foreign records look like 404."""
    from .errors import NotFoundError

    if principal.is_service:
        return
    if principal.is_customer:
        if owner_id is None or principal.user_id != owner_id:
            raise NotFoundError("Resource not found")
        return
    if not principal.has(perm):
        raise ForbiddenError("You do not have permission for this action")
