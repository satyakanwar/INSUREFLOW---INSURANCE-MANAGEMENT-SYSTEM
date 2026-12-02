#!/usr/bin/env python
"""Live smoke test against running services (through the API Gateway).

  python scripts/smoke_test.py                 # after start-all + seed
  python scripts/smoke_test.py --gateway http://localhost:8000

Uses the demo staff accounts from var/demo-credentials.txt and registers a fresh synthetic customer.
Step 1-9 need only HTTP; steps 10-12 need RabbitMQ (events) and report WARN if events do not arrive.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OK, WARN, FAIL = "\033[32mPASS\033[0m", "\033[33mWARN\033[0m", "\033[31mFAIL\033[0m"
results: list[tuple[str, str]] = []


def step(name: str, status: str, detail: str = "") -> None:
    results.append((name, status))
    print(f"[{status}] {name}{' - ' + detail if detail else ''}")


def creds() -> dict[str, tuple[str, str]]:
    f = ROOT / "var" / "demo-credentials.txt"
    out: dict[str, tuple[str, str]] = {}
    if f.exists():
        for line in f.read_text().splitlines():
            parts = line.split()
            if len(parts) == 3 and not line.startswith("#"):
                out[parts[0]] = (parts[1], parts[2])
    return out


def dob(years: int) -> str:
    t = date.today() - timedelta(days=10)
    return str(t.replace(year=t.year - years))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://localhost:8000")
    ap.add_argument("--wait", type=int, default=20, help="seconds to wait for event-driven steps")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.gateway, timeout=20)
    staff = creds()

    def need(r: httpx.Response, code: int, name: str) -> dict:  # type: ignore[type-arg]
        if r.status_code != code:
            step(name, FAIL, f"HTTP {r.status_code}: {r.text[:300]}")
            raise SystemExit(summary())
        return r.json() if r.content else {}

    need(c.get("/health/services"), 200, "all services healthy")
    step("all services healthy", OK)
    email = f"smoke.{uuid.uuid4().hex[:8]}@example.com"
    need(
        c.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Smoketest12345", "fullName": "Smoke Tester", "phone": "+919800000099"},
        ),
        201,
        "register",
    )
    tok = need(c.post("/api/v1/auth/customer/login", json={"email": email, "password": "Smoketest12345"}), 200, "login")["accessToken"]
    H = {"Authorization": f"Bearer {tok}"}
    step("1. register + login customer", OK, email)

    plans = need(c.get("/api/v1/plans"), 200, "plans")["items"]
    plan = next((p for p in plans if p["planType"] == "INDIVIDUAL"), None)
    if not plan:
        step("2. browse plans", FAIL, "no INDIVIDUAL plan - run seed")
        return summary()
    step("2. browse plans", OK, f"{len(plans)} plans")

    q = need(
        c.post(
            "/api/v1/quotes",
            json={"planId": plan["id"], "sumInsured": plan["sumInsuredOptions"][1], "members": [{"relationship": "SELF", "age": 34}]},
            headers=H,
        ),
        201,
        "quote",
    )
    step("3. quotation (Quotation -> Product via service token)", OK, f"{q['quoteNo']} total {q['totalPremium']}")

    need(
        c.put(
            "/api/v1/customers/me",
            json={"fullName": "Smoke Tester", "phone": "+919800000099", "dateOfBirth": dob(34), "gender": "FEMALE"},
            headers=H,
        ),
        200,
        "profile",
    )
    need(
        c.post(
            "/api/v1/customers/me/addresses",
            json={"line1": "1 Test Street", "city": "Pune", "state": "Maharashtra", "pincode": "411001"},
            headers=H,
        ),
        201,
        "address",
    )
    pdf = b"%PDF-1.4\n% smoke test\n%%EOF"
    doc = need(
        c.post("/api/v1/documents", files={"file": ("id.pdf", pdf, "application/pdf")}, data={"category": "KYC"}, headers=H), 201, "upload"
    )
    bad = c.post(
        "/api/v1/documents", files={"file": ("evil.pdf", b"MZ\x90 not a pdf", "application/pdf")}, data={"category": "KYC"}, headers=H
    )
    need(
        c.post("/api/v1/customers/me/kyc", json={"idType": "PAN", "idNumberLast4": "1234", "documentIds": [doc["id"]]}, headers=H),
        200,
        "kyc",
    )
    step(
        "4. profile, KYC upload + submit",
        OK if bad.status_code == 415 else FAIL,
        "fake PDF rejected with 415" if bad.status_code == 415 else f"fake file got {bad.status_code}",
    )

    app = need(
        c.post(
            "/api/v1/applications",
            json={
                "quoteId": q["id"],
                "members": [{"fullName": "Smoke Tester", "relationship": "SELF", "dateOfBirth": dob(34), "gender": "FEMALE"}],
            },
            headers=H,
        ),
        201,
        "application",
    )
    need(c.post(f"/api/v1/applications/{app['id']}/submit", json={"declarationsAccepted": True}, headers=H), 200, "submit")
    step("5. application (Policy -> Quotation + Customer)", OK, app["applicationNo"])

    if "UNDERWRITER" not in staff:
        step("6. underwriting", FAIL, "var/demo-credentials.txt missing - run scripts/devtool.py seed")
        return summary()
    uw = need(
        c.post("/api/v1/auth/staff/login", json={"email": staff["UNDERWRITER"][0], "password": staff["UNDERWRITER"][1]}), 200, "staff login"
    )["accessToken"]
    U = {"Authorization": f"Bearer {uw}"}
    need(c.post(f"/api/v1/applications/{app['id']}/assign", json={}, headers=U), 200, "assign")
    need(
        c.post(f"/api/v1/applications/{app['id']}/decision", json={"decision": "APPROVE", "reason": "Smoke test"}, headers=U),
        200,
        "approve",
    )
    need(c.post(f"/api/v1/customers/{app['customerId']}/kyc/verify", headers=U), 200, "verify kyc")
    step("6. underwriter approves + verifies KYC", OK)

    key = str(uuid.uuid4())
    pay = need(
        c.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": app["id"]}, headers={**H, "Idempotency-Key": key}),
        201,
        "pay",
    )
    again = c.post("/api/v1/payments", json={"purpose": "NEW_POLICY", "referenceId": app["id"]}, headers={**H, "Idempotency-Key": key})
    step("7. payment initiated; duplicate request reused", OK if again.json().get("id") == pay["id"] else FAIL)
    done = need(
        c.post(f"/api/v1/payments/mock-gateway/{pay['providerOrderId']}/complete", json={"outcome": "SUCCESS"}, headers=H), 200, "checkout"
    )
    forged = c.post(
        f"/api/v1/payments/{pay['id']}/verify", json={"providerPaymentId": done["providerPaymentId"], "signature": "0" * 64}, headers=H
    )
    v = need(
        c.post(
            f"/api/v1/payments/{pay['id']}/verify",
            json={"providerPaymentId": done["providerPaymentId"], "signature": done["signature"]},
            headers=H,
        ),
        200,
        "verify",
    )
    step(
        "8. server-side payment verification",
        OK if v["status"] == "SUCCEEDED" and forged.status_code == 400 else FAIL,
        "forged signature rejected",
    )

    other = httpx.post(
        f"{a.gateway}/api/v1/auth/register",
        json={"email": f"x.{uuid.uuid4().hex[:6]}@example.com", "password": "Smoketest12345", "fullName": "Other User"},
    )
    ot = c.post("/api/v1/auth/customer/login", json={"email": other.json()["email"], "password": "Smoketest12345"}).json()["accessToken"]
    iso = c.get(f"/api/v1/applications/{app['id']}", headers={"Authorization": f"Bearer {ot}"}).status_code
    blocked = c.get("/internal/stats", headers=U).status_code
    adm = c.get("/api/v1/audit-records", headers=H).status_code
    step(
        "9. authorization boundaries",
        OK if (iso, blocked, adm) == (404, 404, 403) else FAIL,
        f"other customer {iso}, /internal {blocked}, customer->audit {adm}",
    )

    deadline = time.time() + a.wait
    policy = None
    while time.time() < deadline:
        items = c.get("/api/v1/policies", headers=H).json()["items"]
        if items and items[0]["status"] == "ACTIVE":
            policy = items[0]
            break
        time.sleep(1)
    if policy:
        step("10. policy created + activated via events", OK, policy["policyNo"])
        docs = c.get(f"/api/v1/documents?category=POLICY&relatedEntityId={policy['id']}", headers=H).json()
        step("11. policy PDF generated", OK if docs["total"] else WARN)
        notes = c.get("/api/v1/notifications/me", headers=H).json()["total"]
        step("12. notifications delivered", OK if notes else WARN, f"{notes} notifications")
    else:
        step(
            "10-12. event-driven steps",
            WARN,
            "no ACTIVE policy yet - is RabbitMQ running and the insureflow_app user created? (see DEVELOPMENT_GUIDE section 6)",
        )
    return summary()


def summary() -> int:
    fails = sum(1 for _, s in results if s == FAIL)
    warns = sum(1 for _, s in results if s == WARN)
    print(f"\n{len(results) - fails - warns} passed, {warns} warnings, {fails} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
