import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_records_every_event_without_secrets(client: TestClient, tokens: TokenFactory, deliver) -> None:  # type: ignore[no-untyped-def]
    uid, eid = uuid.uuid4(), uuid.uuid4()
    deliver("PasswordResetRequested", {"user_id": str(uid), "email": "x@example.com", "reset_url": "http://x/reset?token=secret"}, eid)
    deliver("PasswordResetRequested", {"user_id": str(uid)}, eid)  # duplicate delivery
    deliver("ClaimSubmitted", {"claim_id": str(uuid.uuid4()), "customer_id": str(uid), "diagnosis_summary": "private"})
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    res = client.get("/api/v1/audit-records", headers=admin).json()
    assert res["total"] == 2
    assert all("reset_url" not in r["summary"] and "diagnosis_summary" not in r["summary"] for r in res["items"])
    by_type = client.get("/api/v1/audit-records?eventType=ClaimSubmitted", headers=admin).json()
    assert by_type["total"] == 1 and by_type["items"][0]["entityType"] == "claim"
    csv = client.get("/api/v1/audit-records/export", headers=admin)
    assert csv.status_code == 200 and csv.text.startswith("occurred_at,event_type")


def test_only_admins_read_audit(client: TestClient, tokens: TokenFactory) -> None:
    assert client.get("/api/v1/audit-records", headers=h(tokens.customer(uuid.uuid4()))).status_code == 403
    assert client.get("/api/v1/audit-records", headers=h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))).status_code == 403
    assert client.get("/api/v1/audit-records", headers=h(tokens.staff(uuid.uuid4(), "SUPER_ADMIN"))).status_code == 200


def test_no_write_endpoints_exist(client: TestClient, tokens: TokenFactory) -> None:
    admin = h(tokens.staff(uuid.uuid4(), "SUPER_ADMIN"))
    assert client.post("/api/v1/audit-records", json={}, headers=admin).status_code == 405
    assert client.delete(f"/api/v1/audit-records/{uuid.uuid4()}", headers=admin).status_code in (404, 405)
