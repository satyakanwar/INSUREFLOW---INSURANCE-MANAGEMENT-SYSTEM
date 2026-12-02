import uuid
from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory
from policy_service.db import OutboxEvent
from policy_service.models import Policy

from .conftest import years_ago


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def members() -> list[dict[str, Any]]:
    return [
        {"fullName": "Priya Sharma", "relationship": "SELF", "dateOfBirth": years_ago(38), "gender": "FEMALE"},
        {"fullName": "Rohan Sharma", "relationship": "SPOUSE", "dateOfBirth": years_ago(40), "gender": "MALE", "smoker": True},
    ]


def quoted() -> list[dict[str, Any]]:
    return [
        {"relationship": "SELF", "age": 38, "smoker": False, "preExisting": False},
        {"relationship": "SPOUSE", "age": 40, "smoker": True, "preExisting": False},
    ]


def events(db: Database) -> list[str]:
    with db.session() as s:
        return [e.event_type for e in s.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at))]


def approved_application(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any]) -> tuple[uuid.UUID, str, dict[str, str]]:
    cust = uuid.uuid4()
    ch = h(tokens.customer(cust))
    qid = fakes["quotation"].add(cust, quoted())
    r = client.post(
        "/api/v1/applications",
        json={"quoteId": qid, "members": members(), "nominee": {"fullName": "Asha Sharma", "relationship": "MOTHER"}},
        headers=ch,
    )
    assert r.status_code == 201, r.text
    app_id = r.json()["id"]
    assert (
        client.post(f"/api/v1/applications/{app_id}/submit", json={"declarationsAccepted": True}, headers=ch).json()["status"]
        == "SUBMITTED"
    )
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    assert client.post(f"/api/v1/applications/{app_id}/assign", json={}, headers=uw).json()["status"] == "UNDER_REVIEW"
    assert client.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "APPROVE"}, headers=uw).json()["status"] == "APPROVED"
    return cust, app_id, ch


def test_member_details_must_match_quote(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any]) -> None:
    cust = uuid.uuid4()
    qid = fakes["quotation"].add(cust, quoted())
    wrong = members()
    wrong[1]["smoker"] = False
    r = client.post("/api/v1/applications", json={"quoteId": qid, "members": wrong}, headers=h(tokens.customer(cust)))
    assert r.status_code == 422 and r.json()["error"]["code"] == "QUOTE_DECLARATION_MISMATCH"
    other = client.post("/api/v1/applications", json={"quoteId": qid, "members": members()}, headers=h(tokens.customer(uuid.uuid4())))
    assert other.status_code == 404


def test_submit_requires_declarations(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any]) -> None:
    cust = uuid.uuid4()
    qid = fakes["quotation"].add(cust, quoted())
    app_id = client.post("/api/v1/applications", json={"quoteId": qid, "members": members()}, headers=h(tokens.customer(cust))).json()["id"]
    r = client.post(f"/api/v1/applications/{app_id}/submit", json={"declarationsAccepted": False}, headers=h(tokens.customer(cust)))
    assert r.status_code == 422


def test_underwriting_permissions_and_info_loop(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], db: Database) -> None:
    cust = uuid.uuid4()
    ch = h(tokens.customer(cust))
    qid = fakes["quotation"].add(cust, quoted())
    app_id = client.post("/api/v1/applications", json={"quoteId": qid, "members": members()}, headers=ch).json()["id"]
    client.post(f"/api/v1/applications/{app_id}/submit", json={"declarationsAccepted": True}, headers=ch)
    assert client.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "APPROVE"}, headers=ch).status_code == 403
    claims = h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER"))
    assert client.post(f"/api/v1/applications/{app_id}/assign", json={}, headers=claims).status_code == 403
    uw1, uw2 = h(tokens.staff(uuid.uuid4(), "UNDERWRITER")), h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    client.post(f"/api/v1/applications/{app_id}/assign", json={}, headers=uw1)
    other = client.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "APPROVE"}, headers=uw2)
    assert other.status_code == 403 and other.json()["error"]["code"] == "NOT_ASSIGNED"
    r = client.post(
        f"/api/v1/applications/{app_id}/request-info", json={"message": "Please upload your latest lipid profile report"}, headers=uw1
    )
    assert r.json()["status"] == "INFO_REQUESTED"
    r = client.post(f"/api/v1/applications/{app_id}/respond", json={"response": "Uploaded", "documentIds": [str(uuid.uuid4())]}, headers=ch)
    assert r.json()["status"] == "UNDER_REVIEW" and len(r.json()["documentIds"]) == 1
    r = client.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "REJECT"}, headers=uw1)
    assert r.status_code == 422 and r.json()["error"]["code"] == "REASON_REQUIRED"
    r = client.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "REJECT", "reason": "Risk outside appetite"}, headers=uw1)
    assert r.json()["status"] == "REJECTED"
    assert "AdditionalInformationRequested" in events(db) and "ApplicationRejected" in events(db)


def test_payment_creates_policy_blocked_until_kyc_then_activates(
    client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver, db: Database
) -> None:  # type: ignore[no-untyped-def]
    cust, app_id, ch = approved_application(client, tokens, fakes)
    svc = h(tokens.service())
    payable = client.get(f"/internal/payables?purpose=NEW_POLICY&referenceId={app_id}", headers=svc)
    assert payable.status_code == 200 and payable.json()["amount"] == "12000.00"
    pay = {"payment_id": str(uuid.uuid4()), "purpose": "NEW_POLICY", "reference_id": app_id, "customer_id": str(cust), "amount": "12000.00"}
    eid = uuid.uuid4()
    assert deliver("PaymentSucceeded", pay, eid) is True
    assert deliver("PaymentSucceeded", pay, eid) is False  # redelivery is a no-op
    pols = client.get("/api/v1/policies", headers=ch).json()
    assert pols["total"] == 1
    pol = pols["items"][0]
    assert pol["status"] == "PENDING_ACTIVATION" and pol["policyNo"].startswith("POL-HEA-")
    assert "medicalHistory" not in pol["members"][0]
    assert "PolicyActivationBlocked" in events(db)
    deliver("KycVerified", {"customer_id": str(cust)})
    pol = client.get(f"/api/v1/policies/{pol['id']}", headers=ch).json()
    assert pol["status"] == "ACTIVE" and pol["startDate"] == str(date.today())
    assert client.get(f"/api/v1/applications/{app_id}", headers=ch).json()["status"] == "CONVERTED"
    assert client.get(f"/api/v1/policies/{pol['id']}", headers=h(tokens.customer(uuid.uuid4()))).status_code == 404


def test_wrong_amount_triggers_creation_failed(
    client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver, db: Database
) -> None:  # type: ignore[no-untyped-def]
    cust, app_id, ch = approved_application(client, tokens, fakes)
    deliver(
        "PaymentSucceeded",
        {"payment_id": str(uuid.uuid4()), "purpose": "NEW_POLICY", "reference_id": app_id, "customer_id": str(cust), "amount": "1.00"},
    )
    assert "PolicyCreationFailed" in events(db)
    assert client.get("/api/v1/policies", headers=ch).json()["total"] == 0


def test_cannot_pay_unapproved_application(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any]) -> None:
    cust = uuid.uuid4()
    qid = fakes["quotation"].add(cust, quoted())
    app_id = client.post("/api/v1/applications", json={"quoteId": qid, "members": members()}, headers=h(tokens.customer(cust))).json()["id"]
    r = client.get(f"/internal/payables?purpose=NEW_POLICY&referenceId={app_id}", headers=h(tokens.service()))
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_PAYABLE"


def _active_policy(
    client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver
) -> tuple[uuid.UUID, dict[str, Any], dict[str, str]]:  # type: ignore[no-untyped-def]
    fakes["customer"].kyc = "VERIFIED"
    cust, app_id, ch = approved_application(client, tokens, fakes)
    deliver(
        "PaymentSucceeded",
        {"payment_id": str(uuid.uuid4()), "purpose": "NEW_POLICY", "reference_id": app_id, "customer_id": str(cust), "amount": "12000.00"},
    )
    pol = client.get("/api/v1/policies", headers=ch).json()["items"][0]
    assert pol["status"] == "ACTIVE"
    return cust, pol, ch


def test_cancellation_in_free_look_gives_full_refund(
    client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver, db: Database
) -> None:  # type: ignore[no-untyped-def]
    _, pol, ch = _active_policy(client, tokens, fakes, deliver)
    r = client.post(f"/api/v1/policies/{pol['id']}/cancellation", json={"reason": "Bought a different plan"}, headers=ch)
    assert r.json()["status"] == "CANCELLATION_REQUESTED"
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert client.post(f"/api/v1/policies/{pol['id']}/cancellation/decision", json={"approve": True}, headers=ch).status_code == 403
    r = client.post(f"/api/v1/policies/{pol['id']}/cancellation/decision", json={"approve": True, "note": "Free look"}, headers=admin)
    assert r.json()["status"] == "CANCELLED" and r.json()["cancellation"]["refundAmount"] == "12000.00"
    with db.session() as s:
        ev = s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "PolicyCancelled")).one()
        assert ev.envelope["payload"]["refund_amount"] == "12000.00"


def test_claims_eligibility_and_claim_approval_reduces_cover(
    client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver
) -> None:  # type: ignore[no-untyped-def]
    _, pol, _ = _active_policy(client, tokens, fakes, deliver)
    svc = h(tokens.service())
    member = pol["members"][1]["memberId"]
    ok = client.get(f"/internal/policies/{pol['id']}/eligibility?memberId={member}&incidentDate={date.today()}", headers=svc).json()
    assert ok["eligible"] is True and ok["remainingSumInsured"] == "1000000.00"
    bad = client.get(
        f"/internal/policies/{pol['id']}/eligibility?memberId=nobody&incidentDate={date.today() - timedelta(days=400)}", headers=svc
    ).json()
    assert bad["eligible"] is False and len(bad["reasons"]) == 2
    deliver("ClaimApproved", {"claim_id": str(uuid.uuid4()), "policy_id": pol["id"], "approved_amount": "250000.00"})
    after = client.get(f"/internal/policies/{pol['id']}/eligibility", headers=svc).json()
    assert after["remainingSumInsured"] == "750000.00"


def test_renewal_reminder_and_renewal(client: TestClient, tokens: TokenFactory, fakes: dict[str, Any], deliver, db: Database) -> None:  # type: ignore[no-untyped-def]
    cust, pol, ch = _active_policy(client, tokens, fakes, deliver)
    assert (
        client.post(f"/api/v1/policies/{pol['id']}/renew", json={"quoteId": str(uuid.uuid4())}, headers=ch).json()["error"]["code"]
        == "RENEWAL_NOT_OPEN"
    )
    with db.session() as s:  # move the policy close to expiry
        p = s.get(Policy, uuid.UUID(pol["id"]))
        assert p is not None
        p.end_date = date.today() + timedelta(days=10)
        p.terms[0].end_date = p.end_date
        s.commit()
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    assert client.post("/api/v1/policies/jobs/run-daily", headers=admin).json()["renewalReminders"] == 1
    assert client.post("/api/v1/policies/jobs/run-daily", headers=admin).json()["renewalReminders"] == 0  # once per milestone
    qid = fakes["quotation"].add(cust, quoted(), purpose="RENEWAL", policy_id=pol["id"], total="12600.00")
    ren = client.post(f"/api/v1/policies/{pol['id']}/renew", json={"quoteId": qid}, headers=ch)
    assert ren.status_code == 201
    svc = h(tokens.service())
    assert client.get(f"/internal/payables?purpose=RENEWAL&referenceId={ren.json()['id']}", headers=svc).json()["amount"] == "12600.00"
    deliver(
        "PaymentSucceeded",
        {
            "payment_id": str(uuid.uuid4()),
            "purpose": "RENEWAL",
            "reference_id": ren.json()["id"],
            "customer_id": str(cust),
            "amount": "12600.00",
        },
    )
    p2 = client.get(f"/api/v1/policies/{pol['id']}", headers=ch).json()
    assert p2["currentTermNo"] == 2 and p2["endDate"] == str(date.today() + timedelta(days=10) + timedelta(days=365))
    assert "PolicyRenewed" in events(db) and "PolicyRenewalDue" in events(db)
