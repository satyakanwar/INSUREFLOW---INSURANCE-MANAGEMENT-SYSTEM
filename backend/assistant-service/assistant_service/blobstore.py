"""Original-file storage for knowledge documents (ADR-017). Adapters selected by configuration (ADR-012).

The adapters live in insureflow_common.storage (shared with document-service, ADR-018); this module keeps the names the
knowledge-base code and tests use. The container is private: nothing here creates public or SAS URLs. Files are read back
only by the ingestion worker.
"""

import logging
from typing import Any, Protocol

from insureflow_common.storage import AzureBlobStorage, LocalFileStorage, StorageError, check_key

from .config import Settings

log = logging.getLogger("assistant.blobstore")

BlobStoreError = StorageError  # the safe-to-show storage error (StorageNotFoundError is a subclass)

__all__ = ["AzureBlobStore", "BlobStore", "BlobStoreError", "LocalBlobStore", "build_blob_store", "check_key"]


class BlobStore(Protocol):
    name: str

    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None:
        """Idempotent: deleting a missing blob is not an error."""
        ...


class LocalBlobStore(LocalFileStorage):
    """Folder on disk (development and tests)."""


class AzureBlobStore(AzureBlobStorage):
    """One private Azure Blob container (AZURE_STORAGE_CONTAINER_RAG). Auth: connection string, or account URL +
    DefaultAzureCredential (managed identity)."""

    def __init__(self, container_client: Any, max_retries: int = 3) -> None:
        super().__init__(container_client=container_client, max_retries=max_retries)

    @classmethod
    def from_settings(cls, s: Settings) -> "AzureBlobStore":  # pragma: no cover - needs Azure
        shared = AzureBlobStorage.connect(
            account_url=s.azure_storage_account_url,
            connection_string=s.azure_storage_connection_string.get_secret_value(),
            default_container=s.azure_storage_container,
            max_retries=s.azure_max_retries,
            timeout_seconds=s.azure_timeout_seconds,
        )
        shared.ensure_containers([s.azure_storage_container])
        return cls(shared.container(s.azure_storage_container), s.azure_max_retries)


def build_blob_store(s: Settings) -> BlobStore:
    if s.knowledge_storage == "azure_blob":
        return AzureBlobStore.from_settings(s)
    return LocalBlobStore(s.knowledge_storage_dir)
