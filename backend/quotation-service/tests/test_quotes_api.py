import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory

from .conftest import PLAN_ID, FakePolicy

REQ = {"planId": str(PLAN_ID), "sumInsured": 1000000, "members": [{"relationship": "SELF", "age": 40, "smoker": True}]}


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_public_estimate_is_not_saved(client: TestClient, tokens: TokenFactory) -> None:
    r = client.post("/api/v1/quotes/estimate", json=REQ)
    assert r.status_code == 200, r.text
    assert r.json()["totalPremium"] == "5134.75"
    assert r.json()["illustrative"] is True
    staff = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert client.get("/api/v1/quotes", headers=staff).json()["total"] == 0


def test_customer_saves_quote_and_others_cannot_see_it(client: TestClient, tokens: TokenFactory) -> None:
    owner, other = uuid.uuid4(), uuid.uuid4()
    r = client.post("/api/v1/quotes", json=REQ, headers=h(tokens.customer(owner)))
    assert r.status_code == 201
    q = r.json()
    assert q["quoteNo"].startswith("QTE-") and q["status"] == "ACTIVE" and q["ratingVersion"] == 3
    assert client.get(f"/api/v1/quotes/{q['id']}", headers=h(tokens.customer(other))).status_code == 404
    assert client.get("/api/v1/quotes", headers=h(tokens.customer(other))).json()["total"] == 0
    assert client.get(f"/api/v1/quotes/{q['id']}", headers=h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))).status_code == 200


def test_ineligible_quote_returns_reasons(client: TestClient, tokens: TokenFactory) -> None:
    bad = {**REQ, "members": [{"relationship": "SELF", "age": 70}]}
    r = client.post("/api/v1/quotes", json=bad, headers=h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_ELIGIBLE"
    assert r.json()["error"]["details"]


def test_unknown_plan(client: TestClient) -> None:
    r = client.post("/api/v1/quotes/estimate", json={**REQ, "planId": str(uuid.uuid4())})
    assert r.status_code == 404


def test_use_quote_once(client: TestClient, tokens: TokenFactory) -> None:
    q = client.post("/api/v1/quotes", json=REQ, headers=h(tokens.customer(uuid.uuid4()))).json()
    svc = h(tokens.service())
    ref = str(uuid.uuid4())
    assert client.post(f"/internal/quotes/{q['id']}/use", json={"referenceId": ref}, headers=svc).json()["status"] == "USED"
    assert client.post(f"/internal/quotes/{q['id']}/use", json={"referenceId": ref}, headers=svc).status_code == 200  # idempotent
    r = client.post(f"/internal/quotes/{q['id']}/use", json={"referenceId": str(uuid.uuid4())}, headers=svc)
    assert r.status_code == 409


def test_renewal_quote_uses_age_at_next_term(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    r = client.post("/api/v1/quotes/renewal", json={"policyId": str(uuid.uuid4())}, headers=h(tokens.customer(policy.owner)))
    assert r.status_code == 201, r.text
    assert r.json()["purpose"] == "RENEWAL" and r.json()["members"][0]["age"] == 36
    other = client.post("/api/v1/quotes/renewal", json={"policyId": str(uuid.uuid4())}, headers=h(tokens.customer(uuid.uuid4())))
    assert other.status_code == 404
