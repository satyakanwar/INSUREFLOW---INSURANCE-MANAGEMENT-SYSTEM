import uuid

from fastapi.testclient import TestClient

from insureflow_common.testing import TokenFactory

from .conftest import PDF, PNG, FakeOwners


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def upload(
    client: TestClient,
    token: str,
    data: bytes = PDF,
    name: str = "pan-card.pdf",
    ctype: str = "application/pdf",
    category: str = "KYC",
    **form: str,
):  # type: ignore[no-untyped-def]
    return client.post("/api/v1/documents", files={"file": (name, data, ctype)}, data={"category": category, **form}, headers=h(token))


def test_upload_verify_and_download(client: TestClient, tokens: TokenFactory) -> None:
    cust = uuid.uuid4()
    r = upload(client, tokens.customer(cust))
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["status"] == "PENDING" and doc["contentType"] == "application/pdf"
    content = client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(cust)))
    assert content.status_code == 200 and content.content == PDF
    assert content.headers["content-disposition"].startswith("attachment")
    link = client.get(f"/api/v1/documents/{doc['id']}/download-link", headers=h(tokens.customer(cust))).json()
    path = link["url"].split("8000", 1)[1]
    assert client.get(path).content == PDF
    tampered = path[:-3] + "abc"
    assert client.get(tampered).status_code == 403
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    assert client.post(f"/api/v1/documents/{doc['id']}/verify", headers=h(tokens.customer(cust))).status_code == 403
    assert client.post(f"/api/v1/documents/{doc['id']}/verify", headers=uw).json()["status"] == "VERIFIED"


def test_rejects_bad_files(client: TestClient, tokens: TokenFactory) -> None:
    t = tokens.customer(uuid.uuid4())
    exe = upload(client, t, b"MZ\x90\x00 fake exe", "invoice.pdf")
    assert exe.status_code == 415 and exe.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"
    mismatch = upload(client, t, PNG, "x.pdf", "application/pdf")
    assert mismatch.status_code == 415 and mismatch.json()["error"]["code"] == "FILE_TYPE_MISMATCH"
    big = upload(client, t, PDF + b"0" * (1024 * 1024 + 10))
    assert big.status_code == 413
    assert upload(client, t, b"").status_code == 422
    traversal = upload(client, t, PDF, "../../etc/passwd.pdf")
    assert traversal.status_code == 201 and "/" not in traversal.json()["originalFilename"]


def test_customers_cannot_see_each_others_documents(client: TestClient, tokens: TokenFactory) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    doc = upload(client, tokens.customer(a)).json()
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=h(tokens.customer(b))).status_code == 404
    assert client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(b))).status_code == 404
    assert client.get(f"/api/v1/documents/{doc['id']}/download-link", headers=h(tokens.customer(b))).status_code == 404
    assert client.get("/api/v1/documents", headers=h(tokens.customer(b))).json()["total"] == 0


def test_related_entity_must_belong_to_uploader(client: TestClient, tokens: TokenFactory, owners: FakeOwners) -> None:
    cust, claim = uuid.uuid4(), uuid.uuid4()
    owners.owners[str(claim)] = cust
    ok = upload(client, tokens.customer(cust), category="CLAIM", relatedEntityType="CLAIM", relatedEntityId=str(claim))
    assert ok.status_code == 201
    other = upload(client, tokens.customer(uuid.uuid4()), category="CLAIM", relatedEntityType="CLAIM", relatedEntityId=str(claim))
    assert other.status_code == 404


def test_policy_pdf_generated_once_from_event(client: TestClient, tokens: TokenFactory, deliver) -> None:  # type: ignore[no-untyped-def]
    cust, pol = uuid.uuid4(), uuid.uuid4()
    payload = {
        "policy_id": str(pol),
        "policy_no": "POL-HEA-2026-000001",
        "customer_id": str(cust),
        "plan_name": "CareFirst Individual",
        "sum_insured": 500000,
        "premium_total": "4120.00",
        "start_date": "2026-12-01",
        "end_date": "2027-11-30",
        "term_no": 1,
        "proposer_name": "Priya Sharma",
        "members": [{"fullName": "Priya Sharma", "relationship": "SELF", "dateOfBirth": "1990-05-14"}],
    }
    deliver("PolicyActivated", payload)
    deliver("PolicyActivated", payload)  # a second, distinct event for the same term must not duplicate the PDF
    docs = client.get(f"/api/v1/documents?category=POLICY&relatedEntityId={pol}", headers=h(tokens.customer(cust))).json()
    assert docs["total"] == 1 and docs["items"][0]["status"] == "GENERATED"
    pdf = client.get(f"/api/v1/documents/{docs['items'][0]['id']}/content", headers=h(tokens.customer(cust)))
    assert pdf.content.startswith(b"%PDF")
