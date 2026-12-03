"""Turn the configured Foundry endpoint into the exact request URL, without assuming one endpoint format.

Microsoft Foundry exposes a deployed model through different endpoint shapes depending on how it was deployed. The portal's
deployment page shows the "Target URI"; paste it (or the resource's base URL) into FOUNDRY_ENDPOINT. Supported kinds:

Kinds (FOUNDRY_ENDPOINT_TYPE=auto detects them from the URL):

- azure_openai    : https://<res>.openai.azure.com | .cognitiveservices.azure.com | .services.ai.azure.com
                    -> {base}/openai/deployments/{deployment}/{op}?api-version=...   (Responses API: {base}/openai/responses)
                    deployment in the path (no "model" in the body, except /responses); api-version REQUIRED.
- openai_v1       : https://<res>.openai.azure.com/openai/v1 (or .services.ai.azure.com/openai/v1)
                    -> {base}/openai/v1/{op}; "model" = deployment name; api-version optional.
- model_inference : https://<res>.services.ai.azure.com/models (Azure AI model inference API)
                    -> {base}/models/{op}?api-version=...; "model" = deployment name; api-version REQUIRED.
- managed_online  : https://<endpoint>.<region>.inference.ml.azure.com (managed compute, vLLM) or
                    https://<name>.<region>.models.ai.azure.com (serverless API)
                    -> {base}/v1/{op}; "model" optional (FOUNDRY_REQUEST_MODEL); api-version not used; key sent as Bearer.

A full Target URI that already ends in /chat/completions, /responses or /embeddings is used as-is (its api-version query
is kept unless FOUNDRY_API_VERSION overrides it). Nothing here contains or logs credentials.
"""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

Operation = Literal["chat_completions", "responses", "embeddings"]
Kind = Literal["azure_openai", "openai_v1", "model_inference", "managed_online"]
KINDS: tuple[str, ...] = ("azure_openai", "openai_v1", "model_inference", "managed_online")

_OP_SUFFIX: dict[str, str] = {"chat_completions": "chat/completions", "responses": "responses", "embeddings": "embeddings"}
_RESOURCE_HOSTS = (".openai.azure.com", ".cognitiveservices.azure.com", ".services.ai.azure.com")
_MANAGED_HOSTS = (".inference.ml.azure.com", ".models.ai.azure.com")
# Default authentication per kind when a key is configured (Foundry shows which one on the deployment page).
KEY_HEADER: dict[str, str] = {"azure_openai": "api-key", "openai_v1": "api-key", "model_inference": "api-key", "managed_online": "bearer"}
ENTRA_SCOPE: dict[str, str] = {
    "azure_openai": "https://cognitiveservices.azure.com/.default",
    "openai_v1": "https://cognitiveservices.azure.com/.default",
    "model_inference": "https://cognitiveservices.azure.com/.default",
    "managed_online": "https://ml.azure.com/.default",
}


class EndpointConfigError(ValueError):
    """The endpoint settings are incomplete or inconsistent. The message names the setting to fix."""


@dataclass(frozen=True)
class ResolvedEndpoint:
    url: str  # full request URL including api-version when used; never contains credentials
    kind: str
    operation: str
    model: str | None  # value for the request body's "model" field, or None to omit it

    @property
    def safe_url(self) -> str:
        """For logs: scheme, host and path only."""
        p = urlsplit(self.url)
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def detect_operation(endpoint: str) -> Operation | None:
    """If FOUNDRY_ENDPOINT is a full Target URI, which operation it points at."""
    path = urlsplit(endpoint.strip()).path.rstrip("/")
    for op, suffix in _OP_SUFFIX.items():
        if path.endswith("/" + suffix):
            return op  # type: ignore[return-value]
    return None


def detect_kind(endpoint: str) -> Kind:
    p = urlsplit(endpoint.strip())
    host, path = p.netloc.lower(), p.path.rstrip("/")
    if not p.scheme or not host:
        raise EndpointConfigError("FOUNDRY_ENDPOINT must be a full https:// URL")
    if "/api/projects/" in path:
        raise EndpointConfigError(
            "FOUNDRY_ENDPOINT is a Foundry *project* endpoint (…/api/projects/…). Use the deployment's Target URI or the "
            "resource endpoint shown under the model deployment (Models + endpoints → your deployment)."
        )
    if "/openai/deployments/" in path:
        return "azure_openai"
    if "/openai/v1" in path:
        return "openai_v1"
    if path == "/models" or path.startswith("/models/"):
        return "model_inference"
    if host.endswith(_MANAGED_HOSTS):
        return "managed_online"
    if host.endswith(_RESOURCE_HOSTS):
        return "azure_openai"
    raise EndpointConfigError(f"Cannot tell the endpoint type of host {host!r}. Set FOUNDRY_ENDPOINT_TYPE to one of: {', '.join(KINDS)}")


def _with_api_version(url: str, api_version: str, *, required: bool, kind: str) -> str:
    p = urlsplit(url)
    query = dict(parse_qsl(p.query))
    if api_version:
        query["api-version"] = api_version
    if required and not query.get("api-version"):
        raise EndpointConfigError(
            f"This endpoint type ({kind}) needs an API version. Copy it from the Target URI on the deployment page "
            "(the ?api-version=… part) into FOUNDRY_API_VERSION (or FOUNDRY_EMBEDDING_API_VERSION)."
        )
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(query), ""))


def _base(endpoint: str) -> tuple[str, str]:
    p = urlsplit(endpoint.strip())
    return f"{p.scheme}://{p.netloc}", p.path.rstrip("/")


def resolve_endpoint(
    endpoint: str,
    *,
    operation: Operation,
    deployment: str,
    api_version: str = "",
    kind: str = "auto",
    request_model: str = "",
) -> ResolvedEndpoint:
    """Build the request URL for `operation` against `endpoint`. Raises EndpointConfigError with a fix-it message."""
    endpoint = (endpoint or "").strip()
    if not endpoint:
        raise EndpointConfigError("FOUNDRY_ENDPOINT is not set")
    if not endpoint.lower().startswith("https://") and not endpoint.lower().startswith("http://localhost"):
        raise EndpointConfigError("FOUNDRY_ENDPOINT must start with https://")
    resolved_kind: str = detect_kind(endpoint) if kind in ("", "auto") else kind
    if resolved_kind not in KINDS:
        raise EndpointConfigError(f"FOUNDRY_ENDPOINT_TYPE must be auto or one of: {', '.join(KINDS)}")
    suffix = _OP_SUFFIX[operation]
    explicit = detect_operation(endpoint)
    origin, path = _base(endpoint)

    if explicit is not None:
        if explicit != operation:
            raise EndpointConfigError(
                f"The configured Target URI points at /{_OP_SUFFIX[explicit]} but this call needs /{suffix}. "
                "Use the matching URI (chat model: FOUNDRY_ENDPOINT, embedding model: FOUNDRY_EMBEDDING_ENDPOINT)."
            )
        query = urlsplit(endpoint).query
        url = origin + path + (f"?{query}" if query else "")
    elif resolved_kind == "azure_openai":
        root = path.split("/openai", 1)[0]
        if not deployment:
            raise EndpointConfigError("The deployment name is not set (FOUNDRY_MODEL_DEPLOYMENT / FOUNDRY_EMBEDDING_DEPLOYMENT)")
        url = f"{origin}{root}/openai/responses" if operation == "responses" else f"{origin}{root}/openai/deployments/{deployment}/{suffix}"
    elif resolved_kind == "openai_v1":
        root = path.split("/openai", 1)[0]
        url = f"{origin}{root}/openai/v1/{suffix}"
    elif resolved_kind == "model_inference":
        if operation == "responses":
            raise EndpointConfigError(
                "The Azure AI model inference endpoint (/models) has no Responses API; use FOUNDRY_API_STYLE=chat_completions"
            )
        root = path.split("/models", 1)[0]
        url = f"{origin}{root}/models/{suffix}"
    else:  # managed_online
        root = path[: -len("/v1")] if path.endswith("/v1") else path
        url = f"{origin}{root}/v1/{suffix}"

    # `model` in the body: deployment-path URLs carry the deployment in the path; every other kind names it in the body.
    model: str | None
    if request_model:
        model = request_model
    elif resolved_kind == "azure_openai":
        model = deployment if operation == "responses" else None
    elif resolved_kind == "managed_online":
        model = None  # a single model is served; vLLM rejects a name that differs from its own (set FOUNDRY_REQUEST_MODEL if needed)
    else:
        model = deployment or None

    required = resolved_kind in ("azure_openai", "model_inference")
    url = _with_api_version(url, api_version if resolved_kind != "managed_online" else "", required=required, kind=resolved_kind)
    return ResolvedEndpoint(url=url, kind=resolved_kind, operation=operation, model=model)
