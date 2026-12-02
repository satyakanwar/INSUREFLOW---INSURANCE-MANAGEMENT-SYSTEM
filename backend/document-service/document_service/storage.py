"""Storage backends. Keys are random; files are never served from a public path."""

from pathlib import Path
from typing import Protocol

from insureflow_common.errors import AppError


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes: ...


class LocalFileStorage:
    def __init__(self, base_dir: str) -> None:
        self.base = Path(base_dir).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.base / key).resolve()
        if self.base not in p.parents:
            raise AppError("Invalid storage key", code="INVALID_KEY", status_code=400)
        return p

    def put(self, key: str, data: bytes, content_type: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key: str) -> bytes:
        p = self._path(key)
        if not p.exists():
            raise AppError("Stored file is missing", code="FILE_MISSING", status_code=410)
        return p.read_bytes()


class AzureBlobStorage:  # pragma: no cover - exercised in the Azure environment
    """Uses the VM's managed identity (DefaultAzureCredential); the container must be private."""

    def __init__(self, account_url: str, container: str) -> None:
        try:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise RuntimeError("Install azure-storage-blob and azure-identity to use STORAGE_BACKEND=azure") from exc
        self.container = BlobServiceClient(account_url, credential=DefaultAzureCredential()).get_container_client(container)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        from azure.storage.blob import ContentSettings

        self.container.upload_blob(key, data, overwrite=False, content_settings=ContentSettings(content_type=content_type))

    def get(self, key: str) -> bytes:
        return self.container.download_blob(key).readall()  # type: ignore[no-any-return]


def build_storage(backend: str, local_dir: str, account_url: str, container: str) -> Storage:
    if backend == "azure":
        return AzureBlobStorage(account_url, container)
    return LocalFileStorage(local_dir)
