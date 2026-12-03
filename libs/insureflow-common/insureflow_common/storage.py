"""File storage adapters shared by document-service and assistant-service (ADR-007 "plumbing only", ADR-012 adapters).

- LocalFileStorage : a folder on disk (local development without Docker, tests). Keys are paths under the folder.
- AzureBlobStorage : Azure Blob Storage, PRIVATE containers only. Auth: Microsoft Entra ID / managed identity through
                     DefaultAzureCredential (production), or a connection string (local testing only; a secret).

Both keep business rules out: callers choose keys, containers and content types. Nothing here creates public URLs or
SAS links; files are always served through authorised backend endpoints. Errors never include credentials or URLs.
The Azure SDK is imported lazily so services that only use local storage need no Azure packages.
"""

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from .retry import with_retries

log = logging.getLogger("insureflow.storage")

_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,399}$")
_CONTAINER = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){2,62}$")  # Azure container naming rules


class StorageError(Exception):
    """Storage failure. The message is safe to show to staff (no credentials, no URLs)."""


class StorageNotFoundError(StorageError):
    """The stored file does not exist."""


def check_key(key: str) -> str:
    if not _SAFE_KEY.match(key) or ".." in key or "//" in key:
        raise ValueError(f"Unsafe storage key {key!r}")
    return key


def check_container(name: str) -> str:
    if not _CONTAINER.match(name):
        raise ValueError(f"Invalid Azure container name {name!r} (3-63 lowercase letters, digits and single hyphens)")
    return name


class ObjectStorage(Protocol):
    name: str

    def put(
        self, key: str, data: bytes, content_type: str, *, container: str | None = None, metadata: dict[str, str] | None = None
    ) -> None: ...

    def get(self, key: str, *, container: str | None = None) -> bytes: ...

    def delete(self, key: str, *, container: str | None = None) -> None:
        """Idempotent: deleting a missing file is not an error."""
        ...

    def exists(self, key: str, *, container: str | None = None) -> bool: ...


class LocalFileStorage:
    """Files under one folder. `container` is accepted for interface compatibility and ignored: the folder layout stays the
    same as before containers existed, so files stored by earlier versions keep working."""

    name = "local"

    def __init__(self, base_dir: str) -> None:
        self.base = Path(base_dir).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.base / check_key(key)).resolve()
        if not path.is_relative_to(self.base) or path == self.base:
            raise ValueError("Storage key escapes the storage folder")
        return path

    def put(
        self, key: str, data: bytes, content_type: str, *, container: str | None = None, metadata: dict[str, str] | None = None
    ) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)  # atomic: readers never see half a file

    def get(self, key: str, *, container: str | None = None) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise StorageNotFoundError("The stored file is missing") from exc

    def delete(self, key: str, *, container: str | None = None) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str, *, container: str | None = None) -> bool:
        return self._path(key).is_file()


class AzureBlobStorage:
    """Private Azure Blob containers with retries (exponential backoff) on transient errors.

    Pass a BlobServiceClient (several containers; `default_container` when a call names none), or a single
    ContainerClient via `container_client` (fixed container)."""

    name = "azure_blob"

    def __init__(
        self,
        service_client: Any = None,
        default_container: str = "",
        *,
        container_client: Any = None,
        max_retries: int = 3,
        sleep: Callable[[float], None] | None = None,
        overwrite: bool = True,
    ) -> None:
        if service_client is None and container_client is None:
            raise ValueError("AzureBlobStorage needs a service client or a container client")
        self.service = service_client
        self.default_container = default_container
        self._fixed = container_client
        self._containers: dict[str, Any] = {}
        self.max_retries = max(1, max_retries)
        self._sleep = sleep
        self.overwrite = overwrite

    @classmethod
    def connect(
        cls,
        *,
        account_url: str = "",
        connection_string: str = "",
        default_container: str = "",
        max_retries: int = 3,
        timeout_seconds: float = 30.0,
        overwrite: bool = True,
    ) -> "AzureBlobStorage":  # pragma: no cover - needs Azure
        """Managed identity / Entra ID when only `account_url` is set; connection string (local testing) when given."""
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise RuntimeError("Install azure-storage-blob and azure-identity to use Azure Blob Storage") from exc
        opts: dict[str, Any] = {
            "retry_total": 0,
            "connection_timeout": 10,
            "read_timeout": timeout_seconds,
        }  # our retry loop handles retries
        if connection_string:
            service = BlobServiceClient.from_connection_string(connection_string, **opts)
        elif account_url:
            from azure.identity import DefaultAzureCredential

            service = BlobServiceClient(account_url=account_url, credential=DefaultAzureCredential(), **opts)
        else:
            raise RuntimeError("Azure Blob Storage needs AZURE_STORAGE_ACCOUNT_URL (managed identity) or AZURE_STORAGE_CONNECTION_STRING")
        return cls(service, default_container, max_retries=max_retries, overwrite=overwrite)

    # ---- containers ----
    def container(self, name: str | None = None) -> Any:
        if self._fixed is not None:
            return self._fixed
        name = check_container(name or self.default_container)
        if name not in self._containers:
            self._containers[name] = self.service.get_container_client(name)
        return self._containers[name]

    def ensure_containers(self, names: list[str]) -> None:
        """Create missing containers as PRIVATE (no public access). Lacking permission to create is logged, not fatal."""
        for name in dict.fromkeys(n for n in names if n):
            try:
                self.container(name).create_container()  # no public_access argument = private
                log.info("created private blob container %s", name)
            except Exception as exc:  # noqa: BLE001 - ResourceExistsError, or no create permission: then it must exist
                if type(exc).__name__ != "ResourceExistsError":
                    log.warning("could not create blob container %s (%s); assuming it exists", name, type(exc).__name__)

    # ---- calls ----
    def _call(self, what: str, fn: Callable[[], Any]) -> Any:
        from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError

        kwargs: dict[str, Any] = {"sleep": self._sleep} if self._sleep else {}
        try:
            return with_retries(
                fn, attempts=self.max_retries, retry_on=(AzureError,), give_up_on=(ResourceNotFoundError, ResourceExistsError), **kwargs
            )
        except ResourceNotFoundError as exc:
            raise StorageNotFoundError("The stored file is missing") from exc
        except ResourceExistsError as exc:
            raise StorageError("A file with this name already exists") from exc
        except AzureError as exc:
            log.warning("Azure Blob %s failed: %s", what, type(exc).__name__)
            raise StorageError(f"File storage is unavailable ({what} failed)") from exc

    def put(
        self, key: str, data: bytes, content_type: str, *, container: str | None = None, metadata: dict[str, str] | None = None
    ) -> None:
        from azure.storage.blob import ContentSettings

        check_key(key)
        client = self.container(container)
        kwargs: dict[str, Any] = {"overwrite": self.overwrite, "content_settings": ContentSettings(content_type=content_type)}
        if metadata:
            kwargs["metadata"] = metadata
        self._call("upload", lambda: client.upload_blob(key, data, **kwargs))

    def get(self, key: str, *, container: str | None = None) -> bytes:
        check_key(key)
        client = self.container(container)
        return bytes(self._call("download", lambda: client.download_blob(key).readall()))

    def delete(self, key: str, *, container: str | None = None) -> None:
        check_key(key)
        client = self.container(container)
        try:
            self._call("delete", lambda: client.delete_blob(key, delete_snapshots="include"))
        except StorageNotFoundError:
            return

    def exists(self, key: str, *, container: str | None = None) -> bool:
        check_key(key)
        client = self.container(container)
        return bool(self._call("exists", lambda: client.get_blob_client(key).exists()))
