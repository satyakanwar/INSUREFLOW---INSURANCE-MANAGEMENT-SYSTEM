import uuid

import pytest

from insureflow_common.errors import ForbiddenError, NotFoundError, UnauthorizedError
from insureflow_common.security import ensure_owner_or_perm
from insureflow_common.testing import TokenFactory, assert_test_database


def test_token_roles_map_to_permissions() -> None:
    tf = TokenFactory()
    p = tf.verifier().verify(tf.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert p.is_staff and p.has("claims:decide") and not p.has("applications:decide") and not p.has("users:manage")
    root = tf.verifier().verify(tf.staff(uuid.uuid4(), "SUPER_ADMIN"))
    assert root.has("users:manage", "audit:read")


def test_rejects_tampered_expired_and_foreign_tokens() -> None:
    tf, other = TokenFactory(), TokenFactory()
    v = tf.verifier()
    token = tf.customer(uuid.uuid4())
    with pytest.raises(UnauthorizedError):
        v.verify(token[:-4] + "AAAA")
    with pytest.raises(UnauthorizedError) as e:
        v.verify(tf.token(uuid.uuid4(), ["CUSTOMER"], "customer", ttl=-10))
    assert e.value.code == "TOKEN_EXPIRED"
    with pytest.raises(UnauthorizedError):
        v.verify(other.customer(uuid.uuid4()))  # signed by a different key
    with pytest.raises(UnauthorizedError):
        v.verify(tf.token(uuid.uuid4(), ["CUSTOMER"], "customer", token_use="refresh"))


def test_ownership_rule() -> None:
    tf = TokenFactory()
    owner = uuid.uuid4()
    cust = tf.verifier().verify(tf.customer(owner))
    ensure_owner_or_perm(cust, owner, "policies:read")
    with pytest.raises(NotFoundError):
        ensure_owner_or_perm(tf.verifier().verify(tf.customer(uuid.uuid4())), owner, "policies:read")
    with pytest.raises(ForbiddenError):
        ensure_owner_or_perm(tf.verifier().verify(tf.staff(uuid.uuid4(), "CLAIMS_OFFICER")), owner, "applications:read")


def test_refuses_to_reset_real_databases() -> None:
    with pytest.raises(RuntimeError):
        assert_test_database("postgresql+psycopg://u:p@localhost/policy_db")
    assert_test_database("postgresql+psycopg://u:p@localhost/policy_db_test")
