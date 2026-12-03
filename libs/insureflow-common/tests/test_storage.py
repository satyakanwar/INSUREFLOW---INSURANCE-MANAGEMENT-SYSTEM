"""Shared storage adapters: local folder and Azure Blob (fake SDK clients; no network, no credentials)."""

from typing import Any

import pytest

from insureflow_common.storage import (
    AzureBlobStorage,
    LocalFileStorage,
    StorageError,
    StorageNotFoundError,
    check_container,
    check_key,
)
from insureflow_common.testing import FakeBlobContainer as FakeContainer
from insureflow_common.testing import FakeBlobService as FakeService


def azure(**kw: Any) -> tuple[AzureBlobStorage, FakeService]:
    service = FakeService()
    return AzureBlobStorage(service, "customer-documents", sleep=lambda _: None, **kw), service


# ---------------------------------------------------------------- local


def test_local_round_trip_and_idempotent_delete(tmp_path: Any) -> None:
    store = LocalFileStorage(str(tmp_path))
    store.put("cust/2026/12/abc.pdf", b"%PDF-1", "application/pdf", container="ignored-locally")
    assert store.exists("cust/2026/12/abc.pdf") and store.get("cust/2026/12/abc.pdf") == b"%PDF-1"
    assert (tmp_path / "cust/2026/12/abc.pdf").is_file()  # same layout as before containers existed
    store.delete("cust/2026/12/abc.pdf")
    store.delete("cust/2026/12/abc.pdf")
    assert not store.exists("cust/2026/12/abc.pdf")
    with pytest.raises(StorageNotFoundError, match="missing"):
        store.get("cust/2026/12/abc.pdf")


@pytest.mark.parametrize("key", ["../etc/passwd", "/abs/path", "a/../../b", "", "a//b", "a\\b", "x" * 401])
def test_unsafe_keys_are_refused(tmp_path: Any, key: str) -> None:
    with pytest.raises(ValueError):
        LocalFileStorage(str(tmp_path)).put(key, b"x", "text/plain")
    with pytest.raises(ValueError):
        check_key(key)


@pytest.mark.parametrize("name", ["UPPER", "ab", "has_underscore", "-start", "double--hyphen", "x" * 64])
def test_invalid_container_names(name: str) -> None:
    with pytest.raises(ValueError):
        check_container(name)


# ---------------------------------------------------------------- Azure Blob


def test_azure_routes_to_containers_with_content_type_and_metadata() -> None:
    store, service = azure()
    store.put("c1/k.pdf", b"%PDF", "application/pdf", metadata={"category": "KYC"})
    store.put("c1/claim.png", b"png", "image/png", container="claim-documents")
    kyc = service.containers["customer-documents"].blobs["c1/k.pdf"]
    assert kyc == {"data": b"%PDF", "content_type": "application/pdf", "metadata": {"category": "KYC"}}
    assert "c1/claim.png" in service.containers["claim-documents"].blobs
    assert store.get("c1/claim.png", container="claim-documents") == b"png" and store.exists("c1/k.pdf")


def test_azure_containers_are_created_private() -> None:
    store, service = azure()
    store.ensure_containers(["customer-documents", "claim-documents", "customer-documents"])
    store.ensure_containers(["customer-documents"])  # already exists: no error
    assert service.containers["customer-documents"].created_with == {}  # no public_access argument
    assert service.containers["claim-documents"].created_with == {}


def test_azure_transient_errors_are_retried() -> None:
    store, service = azure(max_retries=3)
    service.containers["customer-documents"] = FakeContainer("customer-documents", fail_times=2)
    store.put("k.pdf", b"x", "application/pdf")
    assert service.containers["customer-documents"].upload_calls == 3


def test_azure_outage_becomes_a_safe_storage_error() -> None:
    store, service = azure(max_retries=2)
    service.containers["customer-documents"] = FakeContainer("customer-documents", fail_times=5)
    with pytest.raises(StorageError, match="unavailable") as info:
        store.put("k.pdf", b"x", "application/pdf")
    assert "blob.core.windows.net" not in str(info.value)


def test_azure_missing_blob_and_no_overwrite() -> None:
    store, _ = azure(overwrite=False)
    with pytest.raises(StorageNotFoundError):
        store.get("nope.pdf")
    store.delete("nope.pdf")  # idempotent
    store.put("k.pdf", b"1", "application/pdf")
    with pytest.raises(StorageError, match="already exists"):
        store.put("k.pdf", b"2", "application/pdf")
    assert store.get("k.pdf") == b"1"


def test_azure_needs_a_client() -> None:
    with pytest.raises(ValueError):
        AzureBlobStorage()
