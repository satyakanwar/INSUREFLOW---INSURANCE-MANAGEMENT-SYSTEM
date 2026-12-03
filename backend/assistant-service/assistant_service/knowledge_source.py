"""Where the help articles come from: the bundled folder, or Markdown blobs in an Azure Blob Storage container.

Upload the bundled articles to the container (one-off, or after editing them):
    python -m assistant_service.knowledge_source upload
"""

import argparse
import contextlib
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import Settings
from .retrieval import Chunk, chunk_markdown, load_articles

log = logging.getLogger("assistant.knowledge")

ArticleLoader = Callable[[], list[Chunk]]


class KnowledgeSourceError(RuntimeError):
    """The article source could not be read (network, auth, missing container)."""


def local_loader(directory: str | Path) -> ArticleLoader:
    return lambda: load_articles(directory)


def blob_container(settings: Settings) -> Any:
    try:
        from azure.storage.blob import BlobServiceClient
    except ImportError as exc:  # pragma: no cover - dependency is in requirements.txt
        raise RuntimeError("Install azure-storage-blob and azure-identity to use KNOWLEDGE_SOURCE=azure_blob") from exc
    if settings.azure_storage_connection_string.get_secret_value():
        service = BlobServiceClient.from_connection_string(settings.azure_storage_connection_string.get_secret_value())
    elif settings.azure_storage_account_url:
        from azure.identity import DefaultAzureCredential

        service = BlobServiceClient(settings.azure_storage_account_url, credential=DefaultAzureCredential())
    else:
        raise RuntimeError("KNOWLEDGE_SOURCE=azure_blob needs AZURE_STORAGE_ACCOUNT_URL or AZURE_STORAGE_CONNECTION_STRING")
    return service.get_container_client(settings.knowledge_container)


def blob_loader(container: Any, prefix: str = "") -> ArticleLoader:
    """Reads every `*.md` blob under `prefix`; the file name (without .md) becomes the article id."""

    def load() -> list[Chunk]:
        from azure.core.exceptions import AzureError

        chunks: list[Chunk] = []
        try:
            for props in container.list_blobs(name_starts_with=prefix or None):
                name: str = props.name
                if not name.lower().endswith(".md"):
                    continue
                text = container.download_blob(name, encoding="utf-8").readall()
                chunks.extend(chunk_markdown(Path(name).stem, text))
        except AzureError as exc:
            raise KnowledgeSourceError(f"Azure Blob Storage: {type(exc).__name__}") from exc
        return chunks

    return load


def build_loader(settings: Settings) -> ArticleLoader:
    if settings.knowledge_source == "azure_blob":
        return blob_loader(blob_container(settings), settings.knowledge_prefix)
    return local_loader(settings.knowledge_dir)


def upload_bundled_articles(settings: Settings, container: Any | None = None) -> list[str]:
    """Copies the bundled articles into the container (overwriting same-named blobs). Creates the container if needed."""
    from azure.core.exceptions import ResourceExistsError
    from azure.storage.blob import ContentSettings

    container = container or blob_container(settings)
    with contextlib.suppress(ResourceExistsError):
        container.create_container()
    uploaded = []
    for path in sorted(Path(settings.knowledge_dir).glob("*.md")):
        name = f"{settings.knowledge_prefix}{path.name}"
        container.upload_blob(
            name, path.read_bytes(), overwrite=True, content_settings=ContentSettings(content_type="text/markdown; charset=utf-8")
        )
        uploaded.append(name)
    return uploaded


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage the assistant's help articles in Azure Blob Storage.")
    parser.add_argument("command", choices=["upload"], help="upload: copy the bundled articles into KNOWLEDGE_CONTAINER")
    parser.parse_args()
    settings = Settings()
    names = upload_bundled_articles(settings)
    print(f"Uploaded {len(names)} articles to container '{settings.knowledge_container}': {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
