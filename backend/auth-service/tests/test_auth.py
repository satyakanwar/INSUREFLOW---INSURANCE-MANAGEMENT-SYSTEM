import pyotp
from fastapi.testclient import TestClient

from insureflow_common.db import Database

from .conftest import make_staff, outbox_types

CUST = {"email": "Priya@Example.com", "password": "Secure12345", "fullName": "Priya Sharma", "phone": "+919812345678"}


def register(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/register", json=CUST)
    assert r.status_code == 201, r.text
    return r.json()


def login(client: TestClient, email: str = "priya@example.com", password: str = "Secure12345", path: str = "customer") -> dict:
    return client.post(f"/api/v1/auth/{path}/login", json={"email": email, "password": password})  # type: ignore[return-value]


def test_register_creates_customer_and_events(client: TestClient, db: Database) -> None:
    user = register(client)
    assert user["email"] == "priya@example.com"
    assert user["roles"] == ["CUSTOMER"]
    assert "passwordHash" not in user
    assert outbox_types(db) == ["CustomerRegistered", "EmailVerificationRequested"]


def test_duplicate_email_rejected(client: TestClient) -> None:
    register(client)
    r = client.post("/api/v1/auth/register", json=CUST)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EMAIL_TAKEN"


def test_weak_password_rejected(client: TestClient) -> None:
    r = client.post("/api/v1/auth/register", json={**CUST, "password": "short"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "WEAK_PASSWORD"


def test_register_cannot_choose_role(client: TestClient) -> None:
    r = client.post("/api/v1/auth/register", json={**CUST, "roles": ["SUPER_ADMIN"]})
    assert r.status_code == 201
    assert r.json()["roles"] == ["CUSTOMER"]


def test_login_returns_token_and_cookie(client: TestClient) -> None:
    register(client)
    r = login(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accessToken"] and body["user"]["userType"] == "customer"
    assert "if_client_rt" in r.cookies
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['accessToken']}"})
    assert me.status_code == 200 and me.json()["email"] == "priya@example.com"


def test_wrong_password_and_lockout(client: TestClient) -> None:
    register(client)
    for _ in range(3):
        r = login(client, password="Wrongpass999")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    r = login(client)  # correct password but locked
    assert r.status_code == 423
    assert r.json()["error"]["code"] == "ACCOUNT_LOCKED"


def test_customer_cannot_use_staff_login(client: TestClient) -> None:
    register(client)
    assert login(client, path="staff").status_code == 401


def test_refresh_rotation_and_reuse_detection(client: TestClient) -> None:
    register(client)
    first = login(client).cookies["if_client_rt"]
    r = client.post("/api/v1/auth/refresh?portal=client")
    assert r.status_code == 200
    second = r.cookies["if_client_rt"]
    assert second != first
    # replay the old (rotated) token -> whole family revoked. Clear the jar first: setting a cookie without the
    # server's domain adds a second "if_client_rt" next to the current one instead of replacing it.
    client.cookies.clear()
    client.cookies.set("if_client_rt", first, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh?portal=client").json()["error"]["code"] == "REFRESH_TOKEN_REUSED"
    client.cookies.clear()
    client.cookies.set("if_client_rt", second, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh?portal=client").status_code == 401


def test_password_reset_flow(client: TestClient, db: Database) -> None:
    register(client)
    assert client.post("/api/v1/auth/password/forgot", json={"email": "priya@example.com"}).status_code == 202
    assert client.post("/api/v1/auth/password/forgot", json={"email": "nobody@example.com"}).status_code == 202
    from sqlalchemy import select

    from auth_service.db import OutboxEvent

    with db.session() as s:
        ev = s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "PasswordResetRequested")).one()
        token = ev.envelope["payload"]["reset_url"].split("token=")[1]
    r = client.post("/api/v1/auth/password/reset", json={"token": token, "newPassword": "Brandnew12345"})
    assert r.status_code == 200
    assert login(client, password="Brandnew12345").status_code == 200
    assert client.post("/api/v1/auth/password/reset", json={"token": token, "newPassword": "Another12345"}).status_code == 400


def test_jwks_and_service_token(client: TestClient) -> None:
    jwks = client.get("/.well-known/jwks.json").json()
    assert jwks["keys"][0]["alg"] == "RS256"
    bad = client.post("/api/v1/auth/service-token", json={"clientId": "policy-service", "clientSecret": "nope"})
    assert bad.status_code == 401
    ok = client.post("/api/v1/auth/service-token", json={"clientId": "policy-service", "clientSecret": "s3cret-policy-client"})
    assert ok.status_code == 200
    stats = client.get("/internal/stats", headers={"Authorization": f"Bearer {ok.json()['accessToken']}"})
    assert stats.status_code == 200


def test_internal_endpoint_rejects_user_tokens(client: TestClient) -> None:
    register(client)
    token = login(client).json()["accessToken"]
    assert client.get("/internal/stats", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_staff_management_permissions(client: TestClient, db: Database) -> None:
    make_staff(db, "root@insureflow.example", ["SUPER_ADMIN"])
    make_staff(db, "admin@insureflow.example", ["ADMIN"])
    root = login(client, "root@insureflow.example", "Staffpass123", "staff").json()["accessToken"]
    admin = login(client, "admin@insureflow.example", "Staffpass123", "staff").json()["accessToken"]
    new = {"email": "uw@insureflow.example", "fullName": "New Underwriter", "roles": ["UNDERWRITER"], "temporaryPassword": "Temp12345678"}
    assert client.post("/api/v1/users", json=new, headers={"Authorization": f"Bearer {admin}"}).status_code == 403
    r = client.post("/api/v1/users", json=new, headers={"Authorization": f"Bearer {root}"})
    assert r.status_code == 201 and r.json()["roles"] == ["UNDERWRITER"]
    bad = client.post(
        "/api/v1/users", json={**new, "email": "x@insureflow.example", "roles": ["CUSTOMER"]}, headers={"Authorization": f"Bearer {root}"}
    )
    assert bad.status_code == 422
    uid = r.json()["id"]
    r = client.put(f"/api/v1/users/{uid}/roles", json={"roles": ["CLAIMS_OFFICER"]}, headers={"Authorization": f"Bearer {root}"})
    assert r.json()["roles"] == ["CLAIMS_OFFICER"]
    lst = client.get("/api/v1/users?userType=staff", headers={"Authorization": f"Bearer {admin}"})
    assert lst.status_code == 200 and lst.json()["total"] == 3


def test_admin_deactivates_customer_and_login_blocked(client: TestClient, db: Database) -> None:
    uid = register(client)["id"]
    make_staff(db, "admin@insureflow.example", ["ADMIN"])
    admin = login(client, "admin@insureflow.example", "Staffpass123", "staff").json()["accessToken"]
    r = client.post(f"/api/v1/users/{uid}/deactivate", headers={"Authorization": f"Bearer {admin}"})
    assert r.status_code == 200 and r.json()["isActive"] is False
    assert login(client).json()["error"]["code"] == "ACCOUNT_INACTIVE"
    assert "UserDeactivated" in outbox_types(db)


def test_customer_cannot_list_users(client: TestClient) -> None:
    register(client)
    token = login(client).json()["accessToken"]
    assert client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_staff_mfa_enrolment_and_login(client: TestClient, db: Database) -> None:
    make_staff(db, "uw@insureflow.example", ["UNDERWRITER"])
    token = login(client, "uw@insureflow.example", "Staffpass123", "staff").json()["accessToken"]
    h = {"Authorization": f"Bearer {token}"}
    secret = client.post("/api/v1/auth/mfa/setup", headers=h).json()["secret"]
    assert client.post("/api/v1/auth/mfa/enable", json={"otp": pyotp.TOTP(secret).now()}, headers=h).status_code == 200
    assert login(client, "uw@insureflow.example", "Staffpass123", "staff").json()["error"]["code"] == "MFA_REQUIRED"
    r = client.post(
        "/api/v1/auth/staff/login", json={"email": "uw@insureflow.example", "password": "Staffpass123", "otp": pyotp.TOTP(secret).now()}
    )
    assert r.status_code == 200


def test_invalid_and_expired_tokens(client: TestClient) -> None:
    assert client.get("/api/v1/auth/me").status_code == 401
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer abc.def.ghi"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_TOKEN"
