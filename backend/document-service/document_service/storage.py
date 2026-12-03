"""Storage backends for documents (adapters in insureflow_common.storage, shared with assistant-service; ADR-018).

Keys are random and never derived from file names. Files are never served from a public path: downloads go through the
authorised API or a short-lived signed link that this service checks. Containers are private.
"""

import logging

from insureflow_common.storage import AzureBlobStorage, LocalFileStorage, StorageError, StorageNotFoundError
from insureflow_common.storage import ObjectStorage as Storage

from .config import Settings

log = logging.getLogger("document.storage")

__all__ = ["AzureBlobStorage", "LocalFileStorage", "Storage", "StorageError", "StorageNotFoundError", "build_storage"]


def build_storage(settings: Settings) -> Storage:
    settings.assert_storage_config()
    if settings.storage_kind == "azure_blob":  # pragma: no cover - needs Azure
        storage = AzureBlobStorage.connect(
            account_url=settings.azure_storage_account_url,
            connection_string=settings.azure_storage_connection_string.get_secret_value(),
            default_container=settings.azure_storage_container_customer,
            max_retries=settings.storage_max_retries,
            timeout_seconds=settings.storage_timeout_seconds,
            overwrite=False,  # keys are random; never replace an existing customer file
        )
        if settings.azure_storage_create_containers:
            storage.ensure_containers(
                [
                    settings.azure_storage_container_customer,
                    settings.azure_storage_container_claims,
                    settings.azure_storage_container_policies,
                ]
            )
        log.info("document storage: azure_blob (private containers)")
        return storage
    log.info("document storage: local folder")
    return LocalFileStorage(settings.local_storage_dir)
