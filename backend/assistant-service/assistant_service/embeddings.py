"""Embeddings for the knowledge base: a Foundry (or Azure OpenAI) embedding deployment, configured separately from the chat model.

Rules (BR-KB-05):
- The SAME deployment and dimensions embed both document chunks and user queries. Its identity
  ("<deployment>:<dimensions>", Settings.embedding_model_id) is stored on every document and every search record.
- Every returned vector is checked against EMBEDDING_DIMENSIONS, which must equal the index's vector field size.
- Changing the deployment or dimensions requires a re-index (see RAG_IMPLEMENTATION.md, "Changing the embedding model").
"""

import logging
from typing import Any, Protocol

log = logging.getLogger("assistant.embeddings")


class EmbeddingError(Exception):
    """Embedding failed. The message is safe to show to staff."""


class Embedder(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class AzureOpenAIEmbedder:
    """Batched embeddings. Retries with exponential backoff are done by the OpenAI client (max_retries)."""

    def __init__(self, client: Any, deployment: str, dimensions: int, batch_size: int = 16, send_dimensions: bool = True) -> None:
        if not deployment:
            raise ValueError("AZURE_OPENAI_EMBEDDING_DEPLOYMENT is not set")
        self.client = client
        self.deployment = deployment
        self.dimensions = dimensions
        self.batch_size = max(1, batch_size)
        # text-embedding-3-* accept a `dimensions` argument; older models (ada-002) reject it and are fixed at 1536.
        self.send_dimensions = send_dimensions
        self.model_id = f"{deployment}:{dimensions}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        import openai

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = [t.replace("\n", " ").strip() or " " for t in texts[start : start + self.batch_size]]
            kwargs: dict[str, Any] = {"model": self.deployment, "input": batch}
            if self.send_dimensions:
                kwargs["dimensions"] = self.dimensions
            try:
                response = self.client.embeddings.create(**kwargs)
            except openai.AuthenticationError as exc:
                raise EmbeddingError("The embedding service rejected the credentials") from exc
            except openai.NotFoundError as exc:
                raise EmbeddingError("The embedding deployment was not found (check AZURE_OPENAI_EMBEDDING_DEPLOYMENT)") from exc
            except openai.BadRequestError as exc:
                raise EmbeddingError("The embedding service rejected the request (check EMBEDDING_DIMENSIONS for this model)") from exc
            except openai.APIError as exc:
                log.warning("Embedding request failed: %s", type(exc).__name__)
                raise EmbeddingError("The embedding service is unavailable") from exc
            data = sorted(response.data, key=lambda d: d.index)
            if len(data) != len(batch):
                raise EmbeddingError("The embedding service returned the wrong number of vectors")
            for d in data:
                vec = list(d.embedding)
                if len(vec) != self.dimensions:
                    raise EmbeddingError(
                        f"Embedding has {len(vec)} dimensions but EMBEDDING_DIMENSIONS is {self.dimensions}; "
                        "fix the setting (and the index) before indexing"
                    )
                vectors.append(vec)
        return vectors


def build_embedder(s: Any) -> Embedder:
    """EMBEDDING_PROVIDER: Microsoft Foundry (httpx, llm/foundry.py) or the older Azure OpenAI SDK adapter below."""
    provider = s.resolve_embedding_provider()
    if provider == "microsoft_foundry":
        from .llm.factory import build_foundry_embedder

        return build_foundry_embedder(s)
    if provider == "azure_openai":
        return _build_azure_openai_embedder(s)
    raise EmbeddingError("No embedding deployment is configured (FOUNDRY_EMBEDDING_DEPLOYMENT)")


def _build_azure_openai_embedder(s: Any) -> AzureOpenAIEmbedder:  # pragma: no cover - needs Azure
    from openai import AzureOpenAI

    common: dict[str, Any] = {
        "azure_endpoint": s.azure_openai_endpoint,
        "api_version": s.azure_openai_api_version,
        "timeout": s.azure_timeout_seconds,
        "max_retries": s.azure_max_retries,
    }
    if s.azure_openai_api_key:
        client = AzureOpenAI(api_key=s.azure_openai_api_key, **common)
    else:
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider

        token = get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
        client = AzureOpenAI(azure_ad_token_provider=token, **common)
    return AzureOpenAIEmbedder(client, s.azure_openai_embedding_deployment, s.embedding_dimensions, s.embedding_batch_size)
