"""Document Service on Azure Blob Storage (fake SDK) and the local fallback: per-category private containers, downloads
through the API, legacy files, duplicate detection (BR-D-04), storage outages and configuration."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from document_service.config import Settings
from document_service.main import create_application
from document_service.models import Document
from document_service.storage import LocalFileStorage, build_storage
from insureflow_common.bus import InMemoryBroker
from insureflow_common.db import Database
from insureflow_common.storage import AzureBlobStorage
from insureflow_common.testing import FakeBlobContainer as FakeContainer
from insureflow_common.testing import FakeBlobService as FakeService
from insureflow_common.testing import TokenFactory

from .conftest import PDF, PNG, FakeOwners
from .test_documents import h, upload


@pytest.fixture
def blob() -> tuple[AzureBlobStorage, Any]:
    service = FakeService()
    return AzureBlobStorage(service, "customer-documents", sleep=lambda _: None, max_retries=2, overwrite=False), service


@pytest.fixture
def azure_client(
    settings: Settings, db: Database, tokens: TokenFactory, owners: FakeOwners, blob: tuple[AzureBlobStorage, Any]
) -> Iterator[TestClient]:
    s = settings.model_copy(update={"storage_provider": "azure_blob", "azure_storage_account_url": "https://acct.blob.core.windows.net"})
    app = create_application(
        s, db=db, verifier=tokens.verifier(), bus=InMemoryBroker(), clients={"policy": owners, "claims": owners}, storage=blob[0]
    )
    with TestClient(app) as c:
        yield c


def stored(db: Database, doc_id: str) -> Document:
    with db.session() as s:
        d = s.get(Document, uuid.UUID(doc_id))
        assert d is not None
        return d


def test_uploads_go_to_private_category_containers(
    azure_client: TestClient, tokens: TokenFactory, owners: FakeOwners, db: Database, blob: Any
) -> None:
    _, service = blob
    cust, claim = uuid.uuid4(), uuid.uuid4()
    owners.owners[str(claim)] = cust
    kyc = upload(azure_client, tokens.customer(cust)).json()
    medical = upload(azure_client, tokens.customer(cust), PNG, "report.png", "image/png", category="MEDICAL").json()
    clm = upload(azure_client, tokens.customer(cust), category="CLAIM", relatedEntityType="CLAIM", relatedEntityId=str(claim)).json()
    assert stored(db, kyc["id"]).storage_container == "customer-documents"
    assert stored(db, medical["id"]).storage_container == "customer-documents"
    row = stored(db, clm["id"])
    assert row.storage_container == "claim-documents" and row.storage_key in service.containers["claim-documents"].blobs
    meta = service.containers["customer-documents"].blobs[stored(db, kyc["id"]).storage_key]
    assert meta["metadata"] == {"category": "KYC"} and meta["content_type"] == "application/pdf"
    assert str(cust) not in str(meta["metadata"])  # no personal data in blob metadata
    # keys are random, never the customer's file name
    assert "pan-card" not in row.storage_key and "storageKey" not in kyc and "url" not in str(kyc).lower()


def test_download_reads_from_the_blob_through_the_api(azure_client: TestClient, tokens: TokenFactory) -> None:
    cust = uuid.uuid4()
    doc = upload(azure_client, tokens.customer(cust)).json()
    r = azure_client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(cust)))
    assert r.status_code == 200 and r.content == PDF and r.headers["cache-control"] == "no-store"
    link = azure_client.get(f"/api/v1/documents/{doc['id']}/download-link", headers=h(tokens.customer(cust))).json()
    assert azure_client.get(link["url"].split("8000", 1)[1]).content == PDF
    other = uuid.uuid4()  # unauthorised retrieval: another customer gets 404, anonymous gets 401
    assert azure_client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(other))).status_code == 404
    assert azure_client.get(f"/api/v1/documents/{doc['id']}/content").status_code == 401


def test_policy_pdf_generation_uses_the_policy_container(settings: Settings, db: Database, owners: FakeOwners, blob: Any) -> None:
    from document_service.db import INFRA
    from document_service.handlers import build_handlers
    from insureflow_common.events import EventEnvelope, process_event

    store, service = blob
    handlers = build_handlers(settings, store, {"policy": owners, "claims": owners})
    cust, pol = uuid.uuid4(), uuid.uuid4()
    payload = {
        "policy_id": str(pol),
        "policy_no": "POL-HEA-2026-000009",
        "customer_id": str(cust),
        "plan_name": "CareFirst",
        "sum_insured": 500000,
        "premium_total": "4120.00",
        "start_date": "2026-12-01",
        "end_date": "2027-11-30",
        "term_no": 1,
        "proposer_name": "P",
        "members": [],
    }
    assert process_event(
        db, INFRA[1], handlers, EventEnvelope(event_type="PolicyActivated", producer="t", payload=payload).model_dump(mode="json")
    )
    with db.session() as s:
        d = s.scalar(select(Document).where(Document.related_entity_id == pol))
        assert d is not None and d.storage_container == "generated-policy-documents"
    assert service.containers["generated-policy-documents"].blobs


def test_legacy_rows_read_from_the_legacy_container(azure_client: TestClient, tokens: TokenFactory, db: Database, blob: Any) -> None:
    store, service = blob
    cust = uuid.uuid4()
    doc = upload(azure_client, tokens.customer(cust)).json()
    with db.session() as s:  # simulate a file stored before per-category containers existed
        row = s.get(Document, uuid.UUID(doc["id"]))
        assert row is not None
        data = service.containers["customer-documents"].blobs.pop(row.storage_key)
        service.get_container_client("documents").blobs[row.storage_key] = data
        row.storage_container = None
        s.commit()
    r = azure_client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(cust)))
    assert r.status_code == 200 and r.content == PDF


def test_missing_blob_is_410_not_500(azure_client: TestClient, tokens: TokenFactory, db: Database, blob: Any) -> None:
    cust = uuid.uuid4()
    doc = upload(azure_client, tokens.customer(cust)).json()
    blob[1].containers["customer-documents"].blobs.clear()
    r = azure_client.get(f"/api/v1/documents/{doc['id']}/content", headers=h(tokens.customer(cust)))
    assert r.status_code == 410 and r.json()["error"]["code"] == "FILE_MISSING"


def test_storage_outage_returns_503_and_saves_nothing(azure_client: TestClient, tokens: TokenFactory, db: Database, blob: Any) -> None:
    blob[1].containers["customer-documents"] = FakeContainer("customer-documents", fail_times=10)
    r = upload(azure_client, tokens.customer(uuid.uuid4()))
    assert r.status_code == 503 and r.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 0


def test_database_failure_removes_the_stored_file(
    azure_client: TestClient, tokens: TokenFactory, blob: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.orm import Session

    def boom(self: Session) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(Session, "commit", boom)
    with pytest.raises(RuntimeError):
        upload(azure_client, tokens.customer(uuid.uuid4()))
    assert blob[1].containers["customer-documents"].blobs == {}


# ---------------------------------------------------------------- duplicates (BR-D-04)


def test_duplicate_upload_for_the_same_purpose_is_refused(client: TestClient, tokens: TokenFactory, owners: FakeOwners) -> None:
    cust = uuid.uuid4()
    first = upload(client, tokens.customer(cust)).json()
    dup = upload(client, tokens.customer(cust), name="renamed.pdf")
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DUPLICATE_DOCUMENT"
    assert dup.json()["error"]["details"]["documentId"] == first["id"]
    # the same file for another purpose, or by another customer, is fine
    assert upload(client, tokens.customer(cust), category="APPLICATION").status_code == 201
    assert upload(client, tokens.customer(uuid.uuid4())).status_code == 201


def test_reupload_after_rejection_is_allowed(client: TestClient, tokens: TokenFactory) -> None:
    cust = uuid.uuid4()
    doc = upload(client, tokens.customer(cust)).json()
    uw = h(tokens.staff(uuid.uuid4(), "UNDERWRITER"))
    assert client.post(f"/api/v1/documents/{doc['id']}/reject", json={"reason": "blurred"}, headers=uw).status_code == 200
    assert upload(client, tokens.customer(cust)).status_code == 201


# ---------------------------------------------------------------- configuration / local fallback


def test_local_storage_is_the_default(tmp_path: Any) -> None:
    s = Settings(_env_file=None, local_storage_dir=str(tmp_path))  # type: ignore[call-arg]
    assert s.storage_kind == "local" and isinstance(build_storage(s), LocalFileStorage)


@pytest.mark.parametrize(("env", "kind"), [("azure", "azure_blob"), ("azure_blob", "azure_blob"), ("local", "local")])
def test_old_and_new_setting_names(monkeypatch: pytest.MonkeyPatch, env: str, kind: str) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", env)
    assert Settings(_env_file=None).storage_kind == kind  # type: ignore[call-arg]
    monkeypatch.delenv("STORAGE_BACKEND")
    monkeypatch.setenv("STORAGE_PROVIDER", env)
    assert Settings(_env_file=None).storage_kind == kind  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"storage_provider": "azure_blob"}, "AZURE_STORAGE_ACCOUNT_URL"),
        ({"storage_provider": "s3"}, "local or azure_blob"),
        (
            {
                "storage_provider": "azure_blob",
                "app_env": "prod",
                "azure_storage_connection_string": "DefaultEndpointsProtocol=https;AccountKey=x",
            },
            "managed identity",
        ),
    ],
)
def test_bad_storage_configuration_fails_fast(kw: dict[str, Any], message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        Settings(_env_file=None, **kw).assert_storage_config()  # type: ignore[call-arg]


def test_connection_string_is_secret() -> None:
    s = Settings(_env_file=None, azure_storage_connection_string="AccountKey=TOPSECRET")  # type: ignore[call-arg]
    assert "TOPSECRET" not in repr(s)


def test_category_containers_are_configurable() -> None:
    s = Settings(_env_file=None, azure_storage_container_claims="claims-x")  # type: ignore[call-arg]
    assert (s.container_for("CLAIM"), s.container_for("KYC"), s.container_for("POLICY")) == (
        "claims-x",
        "customer-documents",
        "generated-policy-documents",
    )
