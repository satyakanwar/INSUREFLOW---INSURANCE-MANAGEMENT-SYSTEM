"""End-to-end acceptance scenarios (spec section 19), executed in order through the API Gateway."""

import uuid
from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient

from .conftest import System

S: dict[str, Any] = {}
PDF = b"%PDF-1.4\n% synthetic test document\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def H(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


def dob(years: int) -> str:
    t = date.today() - timedelta(days=10)
    return str(t.replace(year=t.year - years))


def login(gw: TestClient, email: str, password: str, staff: bool = False) -> str:
    r = gw.post(f"/api/v1/auth/{'staff' if staff else 'customer'}/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["accessToken"]


def upload(gw: TestClient, token: str, category: str, name: str = "doc.pdf", **form: str) -> str:
    r = gw.post("/api/v1/documents", files={"file": (name, PDF, "application/pdf")}, data={"category": category, **form}, headers=H(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]  # type: ignore[no-any-return]


def pay(gw: TestClient, system: System, token: str, purpose: str, reference: str, key: str) -> dict[str, Any]:
    r = gw.post("/api/v1/payments", json={"purpose": purpose, "referenceId": reference}, headers=H(token, **{"Idempotency-Key": key}))
    assert r.status_code == 201, r.text
    p = r.json()
    again = gw.post("/api/v1/payments", json={"purpose": purpose, "referenceId": reference}, headers=H(token, **{"Idempotency-Key": key}))
    assert again.status_code == 200 and again.json()["id"] == p["id"], "duplicate request must not create a second payment"
    done = gw.post(f"/api/v1/payments/mock-gateway/{p['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=H(token)).json()
    v = gw.post(
        f"/api/v1/payments/{p['id']}/verify",
        json={"providerPaymentId": done["providerPaymentId"], "signature": done["signature"]},
        headers=H(token),
    )
    assert v.json()["status"] == "SUCCEEDED", v.text
    system.pump()
    return v.json()  # type: ignore[no-any-return]


def test_01_registration_login_and_staff(gw: TestClient, system: System) -> None:
    r = gw.post(
        "/api/v1/auth/register",
        json={"email": "priya.e2e@example.com", "password": "Secure12345", "fullName": "Priya Sharma", "phone": "+919812345678"},
    )
    assert r.status_code == 201, r.text
    S["customer_id"] = r.json()["id"]
    from auth_service.cli import _create

    for email, roles in (
        ("root.e2e@insureflow.example", ["SUPER_ADMIN"]),
        ("admin.e2e@insureflow.example", ["ADMIN"]),
        ("uw.e2e@insureflow.example", ["UNDERWRITER"]),
        ("claims.e2e@insureflow.example", ["CLAIMS_OFFICER"]),
    ):
        _create(system.dbs["auth"], email, "Staff " + roles[0].title(), "staff", roles, "Staffpass1234")
    system.pump()
    S["cust"] = login(gw, "priya.e2e@example.com", "Secure12345")
    for k, e in (("root", "root.e2e"), ("admin", "admin.e2e"), ("uw", "uw.e2e"), ("officer", "claims.e2e")):
        S[k] = login(gw, f"{e}@insureflow.example", "Staffpass1234", staff=True)
    me = gw.get("/api/v1/customers/me", headers=H(S["cust"])).json()
    assert me["fullName"] == "Priya Sharma" and me["kycStatus"] == "NOT_SUBMITTED"
    titles = [n["title"] for n in gw.get("/api/v1/notifications/me", headers=H(S["cust"])).json()["items"]]
    assert "Welcome to InsureFlow" in titles
    assert gw.post("/api/v1/auth/staff/login", json={"email": "priya.e2e@example.com", "password": "Secure12345"}).status_code == 401


def test_02_browse_plans_and_quote(gw: TestClient, system: System) -> None:
    from product_service.seed import seed

    seed(system.dbs["product"])
    plans = gw.get("/api/v1/plans").json()
    assert plans["total"] == 4
    floater = next(p for p in plans["items"] if p["planType"] == "FAMILY_FLOATER")
    S["plan_id"] = floater["id"]
    members = [
        {"relationship": "SELF", "age": 36},
        {"relationship": "SPOUSE", "age": 38, "smoker": True},
        {"relationship": "SON", "age": 8},
    ]
    est = gw.post("/api/v1/quotes/estimate", json={"planId": floater["id"], "sumInsured": 1000000, "members": members})
    assert est.status_code == 200, est.text
    q = gw.post("/api/v1/quotes", json={"planId": floater["id"], "sumInsured": 1000000, "members": members}, headers=H(S["cust"]))
    assert q.status_code == 201, q.text
    assert q.json()["totalPremium"] == est.json()["totalPremium"]
    S["quote"] = q.json()


def test_03_profile_kyc_and_application(gw: TestClient, system: System) -> None:
    c = H(S["cust"])
    assert (
        gw.put(
            "/api/v1/customers/me",
            json={"fullName": "Priya Sharma", "phone": "+919812345678", "dateOfBirth": dob(36), "gender": "FEMALE"},
            headers=c,
        ).status_code
        == 200
    )
    assert (
        gw.post(
            "/api/v1/customers/me/addresses",
            json={"line1": "21 Residency Road", "city": "Bengaluru", "state": "Karnataka", "pincode": "560025"},
            headers=c,
        ).status_code
        == 201
    )
    kyc_doc = upload(gw, S["cust"], "KYC", "pan.pdf")
    r = gw.post("/api/v1/customers/me/kyc", json={"idType": "PAN", "idNumberLast4": "4321", "documentIds": [kyc_doc]}, headers=c)
    assert r.json()["kycStatus"] == "PENDING"
    members = [
        {"fullName": "Priya Sharma", "relationship": "SELF", "dateOfBirth": dob(36), "gender": "FEMALE"},
        {"fullName": "Rohan Sharma", "relationship": "SPOUSE", "dateOfBirth": dob(38), "gender": "MALE", "smoker": True},
        {"fullName": "Aarav Sharma", "relationship": "SON", "dateOfBirth": dob(8), "gender": "MALE"},
    ]
    r = gw.post(
        "/api/v1/applications",
        json={"quoteId": S["quote"]["id"], "members": members, "nominee": {"fullName": "Rohan Sharma", "relationship": "SPOUSE"}},
        headers=c,
    )
    assert r.status_code == 201, r.text
    app_id = r.json()["id"]
    assert gw.post(f"/api/v1/applications/{app_id}/submit", json={"declarationsAccepted": True}, headers=c).json()["status"] == "SUBMITTED"
    assert gw.post(f"/api/v1/applications/{app_id}/decision", json={"decision": "APPROVE"}, headers=c).status_code == 403
    S["app_id"] = app_id
    system.pump()


def test_04_underwriting_review(gw: TestClient, system: System) -> None:
    uw = H(S["uw"])
    queue = gw.get("/api/v1/applications?status=SUBMITTED", headers=uw).json()
    assert any(a["id"] == S["app_id"] for a in queue["items"])
    gw.post(f"/api/v1/applications/{S['app_id']}/assign", json={}, headers=uw)
    gw.post(
        f"/api/v1/applications/{S['app_id']}/request-info", json={"message": "Please share Rohan's smoking history details"}, headers=uw
    )
    system.pump()
    assert any("More information needed" in n["title"] for n in gw.get("/api/v1/notifications/me", headers=H(S["cust"])).json()["items"])
    r = gw.post(
        f"/api/v1/applications/{S['app_id']}/respond",
        json={"response": "Smokes about 5 cigarettes a day for 10 years"},
        headers=H(S["cust"]),
    )
    assert r.json()["status"] == "UNDER_REVIEW"
    r = gw.post(
        f"/api/v1/applications/{S['app_id']}/decision",
        json={"decision": "APPROVE", "reason": "Standard terms with smoker loading"},
        headers=uw,
    )
    assert r.json()["status"] == "APPROVED"
    system.pump()


def test_05_payment_policy_activation_and_pdf(gw: TestClient, system: System) -> None:
    c = H(S["cust"])
    pay(gw, system, S["cust"], "NEW_POLICY", S["app_id"], "e2e-first-premium-0001")
    pols = gw.get("/api/v1/policies", headers=c).json()["items"]
    assert len(pols) == 1 and pols[0]["status"] == "PENDING_ACTIVATION", "policy must wait for KYC"
    S["policy_id"] = pols[0]["id"]
    r = gw.post(f"/api/v1/customers/{S['customer_id']}/kyc/verify", headers=H(S["uw"]))
    assert r.json()["kycStatus"] == "VERIFIED"
    system.pump()
    pol = gw.get(f"/api/v1/policies/{S['policy_id']}", headers=c).json()
    assert pol["status"] == "ACTIVE" and pol["startDate"] == str(date.today())
    S["policy"] = pol
    docs = gw.get(f"/api/v1/documents?category=POLICY&relatedEntityId={S['policy_id']}", headers=c).json()["items"]
    assert len(docs) == 1
    link = gw.get(f"/api/v1/documents/{docs[0]['id']}/download-link", headers=c).json()["url"]
    pdf = gw.get(link.replace("http://localhost:8000", ""))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert gw.get(f"/api/v1/applications/{S['app_id']}", headers=c).json()["status"] == "CONVERTED"
    titles = [n["title"] for n in gw.get("/api/v1/notifications/me", headers=c).json()["items"]]
    assert any(t.startswith("Policy POL-") and t.endswith("is active") for t in titles) and "Payment received" in titles


def test_06_claim_lifecycle(gw: TestClient, system: System) -> None:
    c = H(S["cust"])
    son = next(m for m in S["policy"]["members"] if m["relationship"] == "SON")
    bill = upload(gw, S["cust"], "CLAIM", "hospital-bill.pdf")
    r = gw.post(
        "/api/v1/claims",
        json={
            "policyId": S["policy_id"],
            "memberId": son["memberId"],
            "claimType": "HOSPITALISATION",
            "incidentDate": str(date.today()),
            "hospitalName": "Sunrise Children's Hospital, Bengaluru",
            "diagnosisSummary": "Viral fever with dehydration, 3-day admission",
            "claimedAmount": "85000.00",
            "documentIds": [bill],
        },
        headers=c,
    )
    assert r.status_code == 201, r.text
    claim_id = r.json()["id"]
    o = H(S["officer"])
    assert gw.post(f"/api/v1/claims/{claim_id}/assign", json={}, headers=o).json()["status"] == "UNDER_REVIEW"
    # AI assessment (ADR-019): claims-service reads the file through document-service with its service token. The synthetic
    # PDF cannot be opened -> NEED_INFO. An officer is already assigned, so nothing is sent to the customer automatically.
    assert system.apps["claims"].state.assessor.run_until_idle() == 1
    ai = gw.get(f"/api/v1/claims/{claim_id}/assessment", headers=o).json()
    assert ai["latestCompleted"]["recommendation"] == "NEED_INFO" and ai["latestCompleted"]["customerRequest"] is None
    assert ai["latestCompleted"]["documents"][0]["issue"] == "UNREADABLE"
    assert gw.get(f"/api/v1/claims/{claim_id}/assessment", headers=c).status_code == 403
    assert (
        gw.post(
            f"/api/v1/claims/{claim_id}/decision",
            json={"decision": "APPROVE", "approvedAmount": "80000.00", "reason": "Consumables excluded"},
            headers=o,
        ).json()["status"]
        == "APPROVED"
    )
    assert gw.get(f"/api/v1/claims/{claim_id}/assessment", headers=o).json()["aiOutcome"] == "OVERRIDDEN"
    gw.post(f"/api/v1/claims/{claim_id}/settlement/initiate", headers=o)
    r = gw.post(
        f"/api/v1/claims/{claim_id}/settlement/complete",
        json={"referenceNo": "UTR2026120100042", "settledOn": str(date.today()), "amount": "80000.00"},
        headers=o,
    )
    assert r.json()["status"] == "SETTLED"
    system.pump()
    assert gw.get(f"/api/v1/policies/{S['policy_id']}", headers=c).json()["remainingSumInsured"] == "920000.00"
    assert any("settled" in n["title"] for n in gw.get("/api/v1/notifications/me", headers=c).json()["items"])


def test_07_renewal(gw: TestClient, system: System) -> None:
    from policy_service.models import Policy

    with system.dbs["policy"].session() as s:  # fast-forward: policy now ends in 10 days
        p = s.get(Policy, uuid.UUID(S["policy_id"]))
        assert p is not None
        p.end_date = date.today() + timedelta(days=10)
        p.terms[0].end_date = p.end_date
        s.commit()
    assert gw.post("/api/v1/policies/jobs/run-daily", headers=H(S["admin"])).json()["renewalReminders"] == 1
    system.pump()
    c = H(S["cust"])
    assert any(n["title"].startswith("Renew ") for n in gw.get("/api/v1/notifications/me", headers=c).json()["items"])
    q = gw.post("/api/v1/quotes/renewal", json={"policyId": S["policy_id"]}, headers=c)
    assert q.status_code == 201, q.text
    ren = gw.post(f"/api/v1/policies/{S['policy_id']}/renew", json={"quoteId": q.json()["id"]}, headers=c)
    assert ren.status_code == 201, ren.text
    S["renewal_payment"] = pay(gw, system, S["cust"], "RENEWAL", ren.json()["id"], "e2e-renewal-0001")
    pol = gw.get(f"/api/v1/policies/{S['policy_id']}", headers=c).json()
    assert pol["currentTermNo"] == 2 and len(pol["terms"]) == 2
    assert pol["remainingSumInsured"] == "1000000.00", "claims counter resets for the new term"
    docs = gw.get(f"/api/v1/documents?category=POLICY&relatedEntityId={S['policy_id']}", headers=c).json()
    assert docs["total"] == 2


def test_08_cancellation_refund(gw: TestClient, system: System) -> None:
    c = H(S["cust"])
    r = gw.post(f"/api/v1/policies/{S['policy_id']}/cancellation", json={"reason": "Moving to employer group cover"}, headers=c)
    assert r.json()["status"] == "CANCELLATION_REQUESTED"
    r = gw.post(
        f"/api/v1/policies/{S['policy_id']}/cancellation/decision",
        json={"approve": True, "note": "Approved per policy terms"},
        headers=H(S["admin"]),
    )
    assert r.json()["status"] == "CANCELLED", r.text
    refund = r.json()["cancellation"]["refundAmount"]
    system.pump()
    payment = gw.get(f"/api/v1/payments/{S['renewal_payment']['id']}", headers=c).json()
    assert payment["refundedAmount"] == refund and payment["status"] in {"REFUNDED", "PARTIALLY_REFUNDED"}


def test_09_authorization_boundaries(gw: TestClient, system: System) -> None:
    gw.post("/api/v1/auth/register", json={"email": "vikram.e2e@example.com", "password": "Secure12345", "fullName": "Vikram Singh"})
    system.pump()
    other = H(login(gw, "vikram.e2e@example.com", "Secure12345"))
    assert gw.get(f"/api/v1/policies/{S['policy_id']}", headers=other).status_code == 404
    assert gw.get(f"/api/v1/applications/{S['app_id']}", headers=other).status_code == 404
    assert gw.get("/api/v1/claims", headers=other).json()["total"] == 0
    assert gw.get(f"/api/v1/customers/{S['customer_id']}", headers=other).status_code == 403
    assert gw.get("/api/v1/audit-records", headers=other).status_code == 403
    assert gw.get("/api/v1/admin/dashboard", headers=other).status_code == 403
    assert gw.get("/api/v1/users", headers=other).status_code == 403
    assert gw.get("/api/v1/policies").status_code == 401
    assert gw.get("/internal/stats", headers=H(S["root"])).status_code == 404
    bogus = gw.post(
        f"/api/v1/payments/{S['renewal_payment']['id']}/verify", json={"providerPaymentId": "pay_x", "signature": "f" * 64}, headers=other
    )
    assert bogus.status_code == 404


def test_10_audit_trail_and_dashboard(gw: TestClient, system: System) -> None:
    admin = H(S["admin"])
    types = set(gw.get("/api/v1/audit-records/event-types", headers=admin).json())
    for required in (
        "CustomerRegistered",
        "UserLoggedIn",
        "ApplicationSubmitted",
        "ApplicationApproved",
        "PaymentSucceeded",
        "PolicyCreated",
        "PolicyActivated",
        "ClaimSubmitted",
        "ClaimApproved",
        "ClaimSettled",
        "PolicyRenewed",
        "PolicyCancelled",
        "RefundProcessed",
        "KycVerified",
        "DocumentUploaded",
        "PolicyDocumentGenerated",
    ):
        assert required in types, f"{required} missing from audit trail"
    trail = gw.get(f"/api/v1/audit-records?entityId={S['app_id']}", headers=admin).json()
    assert trail["total"] >= 4
    dash = gw.get("/api/v1/admin/dashboard", headers=admin).json()
    assert dash["auth"]["customers"] == 2
    assert dash["policy"]["totalPolicies"] == 1 and dash["claims"]["approvedClaims"] == 1
    assert dash["payment"]["byStatus"]["SUCCEEDED"] == 1 and dash["audit"]["records"] > 20
