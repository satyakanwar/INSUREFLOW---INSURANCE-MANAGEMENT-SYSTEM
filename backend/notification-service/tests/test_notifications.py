import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_registration_then_approval_notifications(client: TestClient, tokens: TokenFactory, deliver, providers) -> None:  # type: ignore[no-untyped-def]
    uid = uuid.uuid4()
    deliver(
        "CustomerRegistered", {"user_id": str(uid), "email": "priya@example.com", "full_name": "Priya Sharma", "phone": "+919812345678"}
    )
    deliver(
        "ApplicationApproved",
        {
            "application_id": str(uuid.uuid4()),
            "application_no": "APP-2026-000001",
            "customer_id": str(uid),
            "premium_total": "12000.00",
            "approval_expires_at": "2026-12-16",
        },
    )
    t = h(tokens.customer(uid))
    assert client.get("/api/v1/notifications/me/unread-count", headers=t).json()["count"] == 2
    items = client.get("/api/v1/notifications/me", headers=t).json()["items"]
    assert items[0]["title"] == "Application APP-2026-000001 approved" and "Rs 12,000.00" in items[0]["body"]
    assert [s[0] for s in providers["email"].sent] == ["priya@example.com", "priya@example.com"]
    # SMS provider is down: in-app + email still succeed, failure is logged
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    logs = client.get("/api/v1/delivery-logs?channel=SMS", headers=admin).json()["items"]
    assert logs[0]["status"] == "FAILED" and logs[0]["destination"].startswith("+91")
    assert "*" in logs[0]["destination"]


def test_mark_read_and_isolation(client: TestClient, tokens: TokenFactory, deliver) -> None:  # type: ignore[no-untyped-def]
    a, b = uuid.uuid4(), uuid.uuid4()
    deliver("KycVerified", {"customer_id": str(a)})
    n = client.get("/api/v1/notifications/me", headers=h(tokens.customer(a))).json()["items"][0]
    assert client.post(f"/api/v1/notifications/{n['id']}/read", headers=h(tokens.customer(b))).status_code == 404
    assert client.post(f"/api/v1/notifications/{n['id']}/read", headers=h(tokens.customer(a))).json()["isRead"] is True
    assert client.get("/api/v1/notifications/me?unread=true", headers=h(tokens.customer(a))).json()["total"] == 0


def test_staff_work_notifications_and_reset_email(client: TestClient, tokens: TokenFactory, deliver, providers) -> None:  # type: ignore[no-untyped-def]
    officer = uuid.uuid4()
    deliver(
        "ClaimAssigned", {"claim_id": str(uuid.uuid4()), "claim_no": "CLM-1", "customer_id": str(uuid.uuid4()), "officer_id": str(officer)}
    )
    assert client.get("/api/v1/notifications/me/unread-count", headers=h(tokens.staff(officer, "CLAIMS_OFFICER"))).json()["count"] == 1
    uid = uuid.uuid4()
    deliver(
        "PasswordResetRequested",
        {"user_id": str(uid), "email": "x@example.com", "full_name": "X", "reset_url": "http://localhost:5173/reset-password?token=abc"},
    )
    assert providers["email"].sent[-1][0] == "x@example.com" and "token=abc" in providers["email"].sent[-1][2]
    assert client.get("/api/v1/delivery-logs", headers=h(tokens.customer(uid))).status_code == 403
