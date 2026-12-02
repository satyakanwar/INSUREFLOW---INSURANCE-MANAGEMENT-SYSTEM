import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory

PROFILE = {"fullName": "Priya Sharma", "phone": "+919812345678", "dateOfBirth": "1990-05-14", "gender": "FEMALE", "occupation": "Engineer"}
ADDRESS = {"line1": "12 MG Road", "city": "Bengaluru", "state": "Karnataka", "pincode": "560001"}


def h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_registered_event_creates_profile_idempotently(client: TestClient, tokens: TokenFactory, deliver) -> None:  # type: ignore[no-untyped-def]
    uid, eid = uuid.uuid4(), uuid.uuid4()
    payload = {"user_id": str(uid), "email": "priya@example.com", "full_name": "Priya Sharma", "phone": "+919812345678"}
    assert deliver("CustomerRegistered", payload, eid) is True
    assert deliver("CustomerRegistered", payload, eid) is False  # duplicate delivery ignored
    r = client.get("/api/v1/customers/me", headers=h(tokens.customer(uid)))
    assert r.status_code == 200 and r.json()["fullName"] == "Priya Sharma"
    assert r.json()["kycStatus"] == "NOT_SUBMITTED"


def test_profile_address_nominee_family(client: TestClient, tokens: TokenFactory) -> None:
    t = h(tokens.customer(uuid.uuid4()))
    assert client.put("/api/v1/customers/me", json=PROFILE, headers=t).status_code == 200
    a = client.post("/api/v1/customers/me/addresses", json=ADDRESS, headers=t)
    assert a.status_code == 201 and a.json()["isPrimary"] is True
    assert client.post("/api/v1/customers/me/addresses", json={**ADDRESS, "pincode": "012345"}, headers=t).status_code == 422
    n1 = client.post(
        "/api/v1/customers/me/nominees", json={"fullName": "Rohan Sharma", "relationship": "SPOUSE", "sharePercent": 60}, headers=t
    )
    assert n1.status_code == 201
    over = client.post(
        "/api/v1/customers/me/nominees", json={"fullName": "Asha Sharma", "relationship": "MOTHER", "sharePercent": 50}, headers=t
    )
    assert over.status_code == 422 and over.json()["error"]["code"] == "NOMINEE_SHARE_EXCEEDED"
    fm = client.post(
        "/api/v1/customers/me/family-members",
        json={"fullName": "Rohan Sharma", "relationship": "SPOUSE", "dateOfBirth": "1988-02-01", "gender": "MALE"},
        headers=t,
    )
    assert fm.status_code == 201
    me = client.get("/api/v1/customers/me", headers=t).json()
    assert me["profileComplete"] is True and len(me["familyMembers"]) == 1


def test_underage_proposer_rejected(client: TestClient, tokens: TokenFactory) -> None:
    r = client.put("/api/v1/customers/me", json={**PROFILE, "dateOfBirth": "2015-01-01"}, headers=h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 422


def test_kyc_requires_complete_profile_then_review(client: TestClient, tokens: TokenFactory) -> None:
    uid = uuid.uuid4()
    t = h(tokens.customer(uid))
    kyc = {"idType": "PAN", "idNumberLast4": "123F", "documentIds": [str(uuid.uuid4())]}
    r = client.post("/api/v1/customers/me/kyc", json=kyc, headers=t)
    assert r.status_code == 422 and r.json()["error"]["code"] == "PROFILE_INCOMPLETE"
    client.put("/api/v1/customers/me", json=PROFILE, headers=t)
    client.post("/api/v1/customers/me/addresses", json=ADDRESS, headers=t)
    r = client.post("/api/v1/customers/me/kyc", json=kyc, headers=t)
    assert r.status_code == 200 and r.json()["kycStatus"] == "PENDING"
    # customer cannot verify own KYC
    assert client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=t).status_code == 403
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    r = client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=uw)
    assert r.status_code == 200 and r.json()["kycStatus"] == "VERIFIED"
    assert client.post(f"/api/v1/customers/{uid}/kyc/verify", headers=uw).status_code == 409


def test_staff_search_and_customer_isolation(client: TestClient, tokens: TokenFactory) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    client.put("/api/v1/customers/me", json=PROFILE, headers=h(tokens.customer(a)))
    client.put("/api/v1/customers/me", json={**PROFILE, "fullName": "Vikram Singh"}, headers=h(tokens.customer(b)))
    # customer B cannot read customer A via staff endpoint
    assert client.get(f"/api/v1/customers/{a}", headers=h(tokens.customer(b))).status_code == 403
    # customer B cannot delete A's address
    addr = client.post("/api/v1/customers/me/addresses", json=ADDRESS, headers=h(tokens.customer(a))).json()
    assert client.delete(f"/api/v1/customers/me/addresses/{addr['id']}", headers=h(tokens.customer(b))).status_code == 404
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    res = client.get("/api/v1/customers?q=vikram", headers=admin).json()
    assert res["total"] == 1 and res["items"][0]["fullName"] == "Vikram Singh"


def test_policy_events_build_history(client: TestClient, tokens: TokenFactory, deliver) -> None:  # type: ignore[no-untyped-def]
    uid, pid = uuid.uuid4(), uuid.uuid4()
    deliver(
        "PolicyActivated",
        {"customer_id": str(uid), "policy_id": str(pid), "policy_no": "POL-HLT-2026-000001", "plan_name": "Individual Health"},
    )
    hist = client.get("/api/v1/customers/me/history", headers=h(tokens.customer(uid))).json()
    assert hist[0]["event"] == "ACTIVATED" and hist[0]["policyNo"] == "POL-HLT-2026-000001"
