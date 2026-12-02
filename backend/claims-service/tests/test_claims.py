import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select

from claims_service.db import OutboxEvent
from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory

from .conftest import FakePolicy, claim_body


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def submit(client: TestClient, tokens: TokenFactory, policy: FakePolicy, amount: str = "85000.00") -> dict:  # type: ignore[type-arg]
    r = client.post("/api/v1/claims", json=claim_body(policy, amount), headers=h(tokens.customer(policy.owner)))
    assert r.status_code == 201, r.text
    return r.json()


def test_full_claim_lifecycle(client: TestClient, tokens: TokenFactory, policy: FakePolicy, db: Database) -> None:
    c = submit(client, tokens, policy)
    assert c["status"] == "SUBMITTED" and c["claimNo"].startswith("CLM-")
    cust = h(tokens.customer(policy.owner))
    officer_id = uuid.uuid4()
    officer = h(tokens.staff(officer_id, "CLAIMS_OFFICER"))
    assert client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=officer).json()["status"] == "UNDER_REVIEW"
    r = client.post(f"/api/v1/claims/{c['id']}/request-info", json={"message": "Upload the final hospital bill"}, headers=officer)
    assert r.json()["status"] == "ADDITIONAL_INFO_REQUIRED"
    r = client.post(f"/api/v1/claims/{c['id']}/respond", json={"response": "Attached", "documentIds": [str(uuid.uuid4())]}, headers=cust)
    assert r.json()["status"] == "UNDER_REVIEW" and len(r.json()["documentIds"]) == 2
    too_much = client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "90000"}, headers=officer)
    assert too_much.status_code == 422
    r = client.post(
        f"/api/v1/claims/{c['id']}/decision",
        json={"decision": "APPROVE", "approvedAmount": "80000", "reason": "Non-payables deducted"},
        headers=officer,
    )
    assert r.json()["status"] == "APPROVED"
    assert client.post(f"/api/v1/claims/{c['id']}/settlement/initiate", headers=officer).json()["status"] == "SETTLEMENT_PENDING"
    bad = client.post(
        f"/api/v1/claims/{c['id']}/settlement/complete",
        json={"referenceNo": "UTR123456", "settledOn": str(date.today()), "amount": "1"},
        headers=officer,
    )
    assert bad.status_code == 422
    done = client.post(
        f"/api/v1/claims/{c['id']}/settlement/complete",
        json={"referenceNo": "UTR123456", "settledOn": str(date.today()), "amount": "80000.00"},
        headers=officer,
    )
    assert done.json()["status"] == "SETTLED"
    assert [x["toStatus"] for x in done.json()["history"]] == [
        "SUBMITTED",
        "UNDER_REVIEW",
        "ADDITIONAL_INFO_REQUIRED",
        "UNDER_REVIEW",
        "APPROVED",
        "SETTLEMENT_PENDING",
        "SETTLED",
    ]
    with db.session() as s:
        types = [e.event_type for e in s.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at))]
    assert types[0] == "ClaimSubmitted" and "ClaimApproved" in types and types[-1] == "ClaimSettled"


def test_ineligible_and_foreign_policy(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    r = client.post("/api/v1/claims", json=claim_body(policy, member="someone-else"), headers=h(tokens.customer(policy.owner)))
    assert r.status_code == 422 and r.json()["error"]["code"] == "CLAIM_NOT_ELIGIBLE"
    r = client.post("/api/v1/claims", json=claim_body(policy), headers=h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 404
    policy.remaining = Decimal("1000.00")
    r = client.post("/api/v1/claims", json=claim_body(policy), headers=h(tokens.customer(policy.owner)))
    assert r.json()["error"]["code"] == "EXCEEDS_SUM_INSURED"


def test_duplicate_claim_rejected(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    submit(client, tokens, policy)
    r = client.post("/api/v1/claims", json=claim_body(policy), headers=h(tokens.customer(policy.owner)))
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_CLAIM"


def test_only_assigned_officer_decides_and_high_value_needs_admin(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    c = submit(client, tokens, policy, "700000.00")
    a, b = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER")), h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=a)
    assert client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=b).json()["error"]["code"] == "ALREADY_ASSIGNED"
    r = client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "600000"}, headers=b)
    assert r.json()["error"]["code"] == "NOT_ASSIGNED"
    r = client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "600000"}, headers=a)
    assert r.status_code == 403 and r.json()["error"]["code"] == "REQUIRES_ADMIN_APPROVAL"
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert (
        client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "600000"}, headers=admin).json()[
            "status"
        ]
        == "APPROVED"
    )


def test_customer_isolation_and_staff_permissions(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    c = submit(client, tokens, policy)
    assert client.get(f"/api/v1/claims/{c['id']}", headers=h(tokens.customer(uuid.uuid4()))).status_code == 404
    assert client.get("/api/v1/claims", headers=h(tokens.customer(uuid.uuid4()))).json()["total"] == 0
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    assert client.get("/api/v1/claims", headers=uw).status_code == 403
    assert client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=uw).status_code == 403
    cust = h(tokens.customer(policy.owner))
    assert (
        client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "APPROVE", "approvedAmount": "1"}, headers=cust).status_code
        == 403
    )


def test_reject_requires_reason(client: TestClient, tokens: TokenFactory, policy: FakePolicy) -> None:
    c = submit(client, tokens, policy)
    o = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    client.post(f"/api/v1/claims/{c['id']}/assign", json={}, headers=o)
    assert client.post(f"/api/v1/claims/{c['id']}/decision", json={"decision": "REJECT"}, headers=o).status_code == 422
    r = client.post(
        f"/api/v1/claims/{c['id']}/decision", json={"decision": "REJECT", "reason": "Treatment falls under exclusions"}, headers=o
    )
    assert r.json()["status"] == "REJECTED"
