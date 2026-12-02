import json
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory
from payment_service.db import OutboxEvent
from payment_service.gateways import hmac_hex

from .conftest import FakePolicy


def h(t: str, key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {t}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def events(db: Database) -> list[str]:
    with db.session() as s:
        return [e.event_type for e in s.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at))]


def start(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> tuple[uuid.UUID, str, dict[str, Any]]:
    cust = uuid.uuid4()
    ref = policy.add(cust)
    r = client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(tokens.customer(cust), "key-0000001"))
    assert r.status_code == 201, r.text
    return cust, ref, r.json()


def test_full_mock_payment_verified_server_side(client: TestClient, tokens: TokenFactory, policy: FakePolicy, db: Database) -> None:
    cust, _, pay = start(client, tokens, policy)
    t = tokens.customer(cust)
    assert pay["status"] == "PENDING" and pay["checkout"]["orderId"] == pay["providerOrderId"]
    done = client.post(f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=h(t)).json()
    forged = client.post(
        f"/api/v1/payments/{pay['id']}/verify", json={"providerPaymentId": done["providerPaymentId"], "signature": "0" * 64}, headers=h(t)
    )
    assert forged.status_code == 400 and forged.json()["error"]["code"] == "INVALID_SIGNATURE"
    ok = client.post(
        f"/api/v1/payments/{pay['id']}/verify",
        json={"providerPaymentId": done["providerPaymentId"], "signature": done["signature"]},
        headers=h(t),
    )
    assert ok.json()["status"] == "SUCCEEDED"
    again = client.post(
        f"/api/v1/payments/{pay['id']}/verify",
        json={"providerPaymentId": done["providerPaymentId"], "signature": done["signature"]},
        headers=h(t),
    )
    assert again.json()["status"] == "SUCCEEDED"
    assert events(db).count("PaymentSucceeded") == 1
    rc = client.get(f"/api/v1/payments/{pay['id']}/receipt", headers=h(t))
    assert rc.status_code == 200 and rc.content.startswith(b"%PDF")


def test_idempotency_and_duplicate_protection(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    cust, ref, pay = start(client, tokens, policy)
    t = tokens.customer(cust)
    same = client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(t, "key-0000001"))
    assert same.status_code == 200 and same.json()["id"] == pay["id"]
    other_key = client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(t, "key-0000002"))
    assert other_key.json()["id"] == pay["id"]  # open checkout reused, not a second charge
    misuse = client.post("/api/v1/payments", json={"purpose": "RENEWAL", "referenceId": ref}, headers=h(t, "key-0000001"))
    assert misuse.status_code == 409 and misuse.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(t)).status_code == 422
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert client.get("/api/v1/payments", headers=admin).json()["total"] == 1


def test_failed_payment_then_retry(client: TestClient, tokens: TokenFactory, policy: FakePolicy, db: Database) -> None:
    cust, ref, pay = start(client, tokens, policy)
    t = tokens.customer(cust)
    client.post(f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "FAILURE"}, headers=h(t))
    assert client.post(f"/api/v1/payments/{pay['id']}/refresh", headers=h(t)).json()["status"] == "FAILED"
    retry = client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(t, "key-retry-01"))
    assert retry.status_code == 201 and retry.json()["id"] != pay["id"]
    assert "PaymentFailed" in events(db)


def test_cannot_pay_someone_elses_reference_or_view_payment(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    cust, ref, pay = start(client, tokens, policy)
    intruder = tokens.customer(uuid.uuid4())
    assert (
        client.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": ref}, headers=h(intruder, "key-intrude")).status_code
        == 404
    )
    assert client.get(f"/api/v1/payments/{pay['id']}", headers=h(intruder)).status_code == 404
    r = client.post(f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=h(intruder))
    assert r.status_code == 404


def test_webhook_signature_and_dedup(client: TestClient, tokens: TokenFactory, policy: FakePolicy, settings) -> None:  # type: ignore[no-untyped-def]
    cust, _, pay = start(client, tokens, policy)
    client.post(
        f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=h(tokens.customer(cust))
    )
    body = json.dumps({"eventId": "evt_1", "orderId": pay["providerOrderId"], "status": "paid"}).encode()
    bad = client.post("/api/v1/payments/webhooks/mock", content=body, headers={"X-Webhook-Signature": "nope"})
    assert bad.status_code == 401
    body2 = json.dumps({"eventId": "evt_2", "orderId": pay["providerOrderId"], "status": "paid"}).encode()
    sig = hmac_hex(settings.mock_payment_secret, body2)
    assert (
        client.post("/api/v1/payments/webhooks/mock", content=body2, headers={"X-Webhook-Signature": sig}).json()["result"] == "SUCCEEDED"
    )
    assert (
        client.post("/api/v1/payments/webhooks/mock", content=body2, headers={"X-Webhook-Signature": sig}).json()["result"] == "duplicate"
    )


def _paid(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> dict[str, Any]:
    cust, _, pay = start(client, tokens, policy)
    t = tokens.customer(cust)
    done = client.post(f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=h(t)).json()
    return client.post(
        f"/api/v1/payments/{pay['id']}/verify",
        json={"providerPaymentId": done["providerPaymentId"], "signature": done["signature"]},
        headers=h(t),
    ).json()


def test_manual_refund_rules(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    pay = _paid(client, tokens, policy)
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert (
        client.post("/api/v1/refunds", json={"paymentId": pay["id"], "amount": "100", "reason": "Goodwill refund"}, headers=uw).status_code
        == 403
    )
    r = client.post("/api/v1/refunds", json={"paymentId": pay["id"], "amount": "2000", "reason": "Goodwill refund"}, headers=admin)
    assert r.status_code == 201
    too_much = client.post("/api/v1/refunds", json={"paymentId": pay["id"], "amount": "10001", "reason": "Too much"}, headers=admin)
    assert too_much.status_code == 422
    assert client.get(f"/api/v1/payments/{pay['id']}", headers=admin).json()["status"] == "PARTIALLY_REFUNDED"


def test_cancellation_and_compensation_refunds_from_events(client: TestClient, tokens: TokenFactory, policy: FakePolicy, deliver) -> None:  # type: ignore[no-untyped-def]
    pay = _paid(client, tokens, policy)
    deliver(
        "PolicyCancelled",
        {
            "policy_id": str(uuid.uuid4()),
            "policy_no": "POL-1",
            "payment_id": pay["id"],
            "refund_amount": "5000.00",
            "refund_basis": "Pro-rata",
        },
    )
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert client.get(f"/api/v1/payments/{pay['id']}", headers=admin).json()["refundedAmount"] == "5000.00"
    deliver("PolicyCreationFailed", {"application_id": str(uuid.uuid4()), "payment_id": pay["id"], "reason": "test"})
    got = client.get(f"/api/v1/payments/{pay['id']}", headers=admin).json()
    assert got["status"] == "REFUNDED" and got["refundedAmount"] == "12000.00"
    stats = client.get("/internal/stats", headers=h(tokens.service())).json()
    assert stats["totalCollected"] == "0.00"
