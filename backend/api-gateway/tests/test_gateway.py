import uuid

import pytest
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


def test_assistant_ask_is_public_and_routed(client: TestClient, upstreams: Upstreams) -> None:
    r = client.post("/api/v1/assistant/ask", json={"question": "How do I claim?"})
    assert r.status_code == 200 and r.json()["port"] == 8011 and r.json()["auth"] is None
    assert client.get("/api/v1/assistant/anything").status_code == 401  # only POST /ask is public


def test_assistant_has_its_own_rate_limit(client: TestClient) -> None:
    codes = [client.post("/api/v1/assistant/ask", json={"question": "hi there"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.get("/api/v1/plans").status_code == 200  # other routes keep the general limit


def test_knowledge_assistant_routes_need_a_token(client: TestClient, tokens: TokenFactory) -> None:
    """ADR-017: chat, conversations and documents are routed to assistant-service and are never public."""
    assert client.post("/api/v1/assistant/chat", json={"message": "hello"}).status_code == 401
    assert client.get("/api/v1/assistant/conversations").status_code == 401
    assert client.get("/api/v1/assistant/documents").status_code == 401
    t = h(tokens.customer(uuid.uuid4()))
    r = client.post("/api/v1/assistant/chat", json={"message": "What is covered?"}, headers=t)
    assert r.status_code == 200 and r.json()["port"] == 8011 and r.json()["path"] == "/api/v1/assistant/chat"
    assert r.json()["auth"] == t["Authorization"]  # the service re-verifies the token itself


def test_chat_shares_the_strict_assistant_limit(client: TestClient, tokens: TokenFactory) -> None:
    t = h(tokens.customer(uuid.uuid4()))
    codes = [client.post("/api/v1/assistant/chat", json={"message": "hi there"}, headers=t).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_knowledge_document_listing_uses_the_general_limit(client: TestClient, tokens: TokenFactory) -> None:
    """The admin page polls the document list; that must not consume the LLM-protecting assistant limit."""
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    codes = [client.get("/api/v1/assistant/documents", headers=admin).status_code for _ in range(5)]
    assert codes == [200] * 5
    assert client.post("/api/v1/assistant/ask", json={"question": "still allowed"}).status_code == 200


# ---------------------------------------------------------------- AI agent service (ADR-021)


def test_ai_agent_routes_need_a_token_and_reach_the_agent_service(client: TestClient, tokens: TokenFactory) -> None:
    assert client.post("/api/v1/ai/chat", json={"message": "hello"}).status_code == 401
    assert client.get("/api/v1/ai/conversations").status_code == 401
    r = client.post("/api/v1/ai/chat", json={"message": "What is covered?"}, headers=h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 200 and r.json()["port"] == 8012 and r.json()["path"] == "/api/v1/ai/chat"


def test_ai_health_is_public(client: TestClient) -> None:
    r = client.get("/api/v1/ai/health")
    assert r.status_code == 200 and r.json()["port"] == 8012


def test_claim_analysis_is_staff_only_at_the_gateway(client: TestClient, tokens: TokenFactory, upstreams: Upstreams) -> None:
    customer = h(tokens.customer(uuid.uuid4()))
    assert client.post("/api/v1/ai/claims/analyze", json={"claimId": str(uuid.uuid4())}, headers=customer).status_code == 403
    assert client.get(f"/api/v1/ai/claims/{uuid.uuid4()}/analysis", headers=customer).status_code == 403
    assert not [c for c in upstreams.calls if c.url.path.startswith("/api/v1/ai/claims")]  # never forwarded
    officer = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert client.post("/api/v1/ai/claims/analyze", json={"claimId": str(uuid.uuid4())}, headers=officer).status_code == 200


def test_ai_requests_share_the_strict_llm_limit(client: TestClient, tokens: TokenFactory) -> None:
    t = h(tokens.customer(uuid.uuid4()))
    codes = [client.post("/api/v1/ai/chat", json={"message": "hi there"}, headers=t).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.get("/api/v1/ai/conversations", headers=t).status_code == 200  # reading history uses the general limit


def test_spec_name_for_the_agent_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from api_gateway.config import Settings

    monkeypatch.setenv("AI_AGENT_SERVICE_URL", "http://agent-service:8012")
    assert Settings(_env_file=None).upstreams()["agent"] == "http://agent-service:8012"  # type: ignore[call-arg]
    monkeypatch.setenv("AGENT_URL", "http://other:9000")
    assert Settings(_env_file=None).upstreams()["agent"] == "http://other:9000"  # type: ignore[call-arg]
