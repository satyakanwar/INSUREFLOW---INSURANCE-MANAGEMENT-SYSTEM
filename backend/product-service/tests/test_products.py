import uuid

from fastapi.testclient import TestClient

from insureflow_common.db import Database
from insureflow_common.testing import TokenFactory
from product_service.seed import seed


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_seeded_catalogue_public_listing(client: TestClient, db: Database) -> None:
    seed(db)
    seed(db)  # idempotent
    r = client.get("/api/v1/plans")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 4
    names = {p["name"] for p in body["items"]}
    assert "FamilyShield Floater" in names
    assert all(p["isIllustrative"] for p in body["items"])
    assert client.get("/api/v1/plans?planType=SENIOR_CITIZEN").json()["total"] == 1
    assert client.get("/api/v1/plans?q=critical").json()["total"] == 1


def test_compare_and_detail(client: TestClient, db: Database) -> None:
    seed(db)
    ids = [p["id"] for p in client.get("/api/v1/plans").json()["items"]][:3]
    cmp = client.get(f"/api/v1/plans/compare?ids={','.join(ids)}")
    assert cmp.status_code == 200 and len(cmp.json()) == 3
    assert client.get(f"/api/v1/plans/compare?ids={ids[0]}").status_code == 422
    detail = client.get(f"/api/v1/plans/{ids[0]}").json()
    assert detail["coverage"] and detail["waitingPeriods"]
    assert client.get(f"/api/v1/plans/{uuid.uuid4()}").status_code == 404


def test_admin_creates_plan_requires_rating_before_activation(client: TestClient, db: Database, tokens: TokenFactory) -> None:
    seed(db)
    admin = h(tokens.staff(uuid.uuid4(), "ADMIN"))
    cat = client.get("/api/v1/categories").json()[0]["id"]
    plan = {
        "code": "TOPUP-01",
        "name": "Super Top-up",
        "categoryId": cat,
        "planType": "INDIVIDUAL",
        "description": "Top-up cover above a deductible.",
        "minEntryAge": 18,
        "maxEntryAge": 65,
        "minMemberAge": 18,
        "maxMembers": 1,
        "sumInsuredOptions": [500000, 1000000],
    }
    cust = h(tokens.customer(uuid.uuid4()))
    assert client.post("/api/v1/plans", json=plan, headers=cust).status_code == 403
    r = client.post("/api/v1/plans", json=plan, headers=admin)
    assert r.status_code == 201 and r.json()["isActive"] is False
    pid = r.json()["id"]
    act = client.post(f"/api/v1/plans/{pid}/activate", headers=admin)
    assert act.status_code == 422 and act.json()["error"]["code"] == "NO_RATING_TABLE"
    bad = {
        "effectiveFrom": "2026-12-01",
        "ageBands": [{"minAge": 18, "maxAge": 30, "ratePerLakh": 100}, {"minAge": 35, "maxAge": 65, "ratePerLakh": 200}],
        "memberFactors": {"1": 1},
        "minPremium": 1000,
    }
    assert client.post(f"/api/v1/plans/{pid}/rating-tables", json=bad, headers=admin).status_code == 422
    good = {**bad, "ageBands": [{"minAge": 18, "maxAge": 40, "ratePerLakh": 100}, {"minAge": 41, "maxAge": 65, "ratePerLakh": 200}]}
    r1 = client.post(f"/api/v1/plans/{pid}/rating-tables", json=good, headers=admin)
    assert r1.status_code == 201 and r1.json()["version"] == 1
    r2 = client.post(f"/api/v1/plans/{pid}/rating-tables", json={**good, "minPremium": 1200}, headers=admin)
    assert r2.json()["version"] == 2
    versions = client.get(f"/api/v1/plans/{pid}/rating-tables", headers=admin).json()
    assert [v["isActive"] for v in versions] == [True, False]
    assert client.post(f"/api/v1/plans/{pid}/activate", headers=admin).json()["isActive"] is True


def test_internal_pricing_uses_dated_tax(client: TestClient, db: Database, tokens: TokenFactory) -> None:
    seed(db)
    pid = client.get("/api/v1/plans?q=CareFirst").json()["items"][0]["id"]
    assert client.get(f"/internal/plans/{pid}/pricing", headers=h(tokens.customer(uuid.uuid4()))).status_code == 403
    r = client.get(f"/internal/plans/{pid}/pricing", headers=h(tokens.service()))
    assert r.status_code == 200
    assert r.json()["taxRatePercent"] == "0.00"  # GST exemption in force since 2025-09-22
    assert r.json()["rating"]["version"] == 1
