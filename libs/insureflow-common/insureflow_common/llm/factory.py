"""Build Foundry chat / embedding clients from Settings. The only place that reads FOUNDRY_* credentials."""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from .auth import build_auth
from .endpoint import EndpointConfigError, ResolvedEndpoint, detect_kind, detect_operation, resolve_endpoint
from .foundry import FoundryChatModel, FoundryEmbedder, FoundryHttp

TokenFactory = Callable[[str], Callable[[], str]]


def chat_api_style(s: Any) -> str:
    style = (s.foundry_api_style or "auto").lower()
    if style == "auto":
        explicit = detect_operation(s.foundry_endpoint)
        return "responses" if explicit == "responses" else "chat_completions"
    if style not in ("chat_completions", "responses"):
        raise EndpointConfigError("FOUNDRY_API_STYLE must be auto, chat_completions or responses")
    return str(style)


def resolve_chat_endpoint(s: Any) -> ResolvedEndpoint:
    return resolve_endpoint(
        s.foundry_endpoint,
        operation=chat_api_style(s),  # type: ignore[arg-type]
        deployment=s.foundry_model_deployment,
        api_version=s.foundry_api_version,
        kind=s.foundry_endpoint_type,
        request_model=s.foundry_request_model,
    )


def _embedding_base(s: Any) -> str:
    """FOUNDRY_EMBEDDING_ENDPOINT, else the origin of FOUNDRY_ENDPOINT (same Foundry resource, different deployment)."""
    if s.foundry_embedding_endpoint.strip():
        return str(s.foundry_embedding_endpoint.strip())
    chat = s.foundry_endpoint.strip()
    if chat and detect_kind(chat) == "managed_online":
        raise EndpointConfigError(
            "FOUNDRY_ENDPOINT is a managed online endpoint that serves only the chat model; set FOUNDRY_EMBEDDING_ENDPOINT "
            "to the Foundry resource that hosts the embedding deployment"
        )
    p = urlsplit(chat)
    return f"{p.scheme}://{p.netloc}"


def resolve_embedding_endpoint(s: Any) -> ResolvedEndpoint:
    explicit_endpoint = bool(s.foundry_embedding_endpoint.strip())
    version = s.foundry_embedding_api_version or s.foundry_api_version
    if not explicit_endpoint and not s.foundry_embedding_api_version:
        # Reusing the chat endpoint's resource: take the chat Target URI's api-version if FOUNDRY_API_VERSION is empty.
        from urllib.parse import parse_qsl

        version = version or dict(parse_qsl(urlsplit(s.foundry_endpoint).query)).get("api-version", "")
    return resolve_endpoint(
        _embedding_base(s),
        operation="embeddings",
        deployment=s.foundry_embedding_deployment,
        api_version=version,
        kind=s.foundry_embedding_endpoint_type,
    )


def _secret(value: Any) -> str:
    return str(value.get_secret_value() if hasattr(value, "get_secret_value") else value or "")


def build_foundry_chat_model(
    s: Any, *, client: httpx.Client | None = None, token_provider_factory: TokenFactory | None = None
) -> FoundryChatModel:
    endpoint = resolve_chat_endpoint(s)
    auth = build_auth(s.foundry_auth_type, _secret(s.foundry_api_key), endpoint.kind, token_provider_factory=token_provider_factory)
    http = FoundryHttp(endpoint, auth, timeout=s.foundry_timeout_seconds, max_retries=s.foundry_max_retries, client=client)
    return FoundryChatModel(
        http,
        api_style=endpoint.operation,
        max_output_tokens=s.foundry_max_output_tokens,
        reasoning_effort=s.foundry_reasoning_effort,
    )


def build_foundry_embedder(
    s: Any, *, client: httpx.Client | None = None, token_provider_factory: TokenFactory | None = None
) -> FoundryEmbedder:
    endpoint = resolve_embedding_endpoint(s)
    key = _secret(s.foundry_embedding_api_key) or _secret(s.foundry_api_key)
    auth = build_auth(s.foundry_embedding_auth_type, key, endpoint.kind, token_provider_factory=token_provider_factory)
    http = FoundryHttp(endpoint, auth, timeout=s.azure_timeout_seconds, max_retries=s.azure_max_retries, client=client)
    return FoundryEmbedder(http, s.foundry_embedding_deployment, s.embedding_dimensions, s.embedding_batch_size)
