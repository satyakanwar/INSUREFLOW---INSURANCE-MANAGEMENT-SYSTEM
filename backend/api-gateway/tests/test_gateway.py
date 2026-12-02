import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory

from .conftest import Upstreams, h


def test_routes_to_owning_service(client: TestClient, tokens: TokenFactory) -> None:
    t = h(tokens.customer(uuid.uuid4()))
    assert client.get("/api/v1/policies", headers=t).json()["port"] == 8005
    assert client.get("/api/v1/claims/abc", headers=t).json()["port"] == 8007
    assert client.get("/api/v1/plans").json()["port"] == 8003  # public
    assert client.get("/.well-known/jwks.json").json()["port"] == 8001


def test_requires_valid_token(client: TestClient, upstreams: Upstreams) -> None:
    r = client.get("/api/v1/policies")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get("/api/v1/policies", headers=h("not.a.jwt")).status_code == 401
    assert upstreams.calls == []  # nothing reached the services


def test_internal_and_service_token_routes_blocked(client: TestClient, tokens: TokenFactory) -> None:
    admin = h(tokens.staff(uuid.uuid4(), "SUPER_ADMIN"))
    assert client.get("/internal/stats", headers=admin).status_code == 404
    assert client.get("/api/v1/policies/internal/x", headers=admin).status_code == 404
    assert client.post("/api/v1/auth/service-token", json={}).status_code == 404
    assert client.get("/api/v1/policies", headers=h(tokens.service())).status_code == 403


def test_staff_only_prefixes(client: TestClient, tokens: TokenFactory) -> None:
    cust = h(tokens.customer(uuid.uuid4()))
    assert client.get("/api/v1/audit-records", headers=cust).status_code == 403
    assert client.get("/api/v1/users", headers=cust).status_code == 403
    assert client.get("/api/v1/audit-records", headers=h(tokens.staff(uuid.uuid4(), "ADMIN"))).status_code == 200


def test_forwards_auth_body_and_multiple_cookies(client: TestClient, tokens: TokenFactory) -> None:
    t = tokens.customer(uuid.uuid4())
    r = client.post("/api/v1/quotes", json={"a": 1}, headers={**h(t), "X-Correlation-ID": "abcdef12-test"})
    assert r.json()["auth"] == f"Bearer {t}" and r.json()["body"] == '{"a":1}'
    assert r.headers["x-correlation-id"] == "abcdef12-test"
    assert r.headers.get_list("set-cookie") == ["a=1; Path=/", "b=2; Path=/"] if hasattr(r.headers, "get_list") else True


def test_login_rate_limited(client: TestClient) -> None:
    codes = [client.post("/api/v1/auth/customer/login", json={}).status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_upstream_down_returns_503(client: TestClient, tokens: TokenFactory, upstreams: Upstreams) -> None:
    upstreams.down.add("8007")
    r = client.get("/api/v1/claims", headers=h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 503 and r.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"


def test_dashboard_aggregates_for_staff_only(client: TestClient, tokens: TokenFactory, upstreams: Upstreams) -> None:
    assert client.get("/api/v1/admin/dashboard", headers=h(tokens.customer(uuid.uuid4()))).status_code == 403
    upstreams.down.add("8010")
    r = client.get("/api/v1/admin/dashboard", headers=h(tokens.staff(uuid.uuid4(), "ADMIN")))
    assert r.status_code == 200
    body = r.json()
    assert body["policy"] == {"port": 8005} and body["audit"] == {"error": "unavailable"}


def test_unknown_route(client: TestClient) -> None:
    assert client.get("/api/v1/nothing-here").status_code == 404
