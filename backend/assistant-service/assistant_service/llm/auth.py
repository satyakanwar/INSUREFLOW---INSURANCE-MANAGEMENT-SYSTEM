"""Authentication headers for Foundry endpoints. Keys never leave this module except inside the outgoing request header.

FOUNDRY_AUTH_TYPE:
- auto    : key configured -> the header the endpoint kind expects (api-key, or Bearer for managed online endpoints);
            no key -> Microsoft Entra ID (DefaultAzureCredential: managed identity on Azure, `az login` locally).
- api_key : `api-key: <key>`
- bearer  : `Authorization: Bearer <key>`
- entra   : `Authorization: Bearer <Entra token>` for the scope of the endpoint kind (role "Cognitive Services OpenAI User"
            / "Azure AI User" on the Foundry resource, or "AzureML Data Scientist" on a managed online endpoint).
"""

from collections.abc import Callable
from typing import Any

from .endpoint import ENTRA_SCOPE, KEY_HEADER, EndpointConfigError

AUTH_TYPES = ("auto", "api_key", "bearer", "entra")


class AuthHeaders:
    """Callable returning fresh headers per request (Entra tokens are refreshed by the credential's cache)."""

    def __init__(self, mode: str, key: str = "", token_provider: Callable[[], str] | None = None) -> None:
        self.mode = mode
        self._key = key
        self._token_provider = token_provider

    def __call__(self) -> dict[str, str]:
        if self.mode == "api_key":
            return {"api-key": self._key}
        if self.mode == "bearer":
            return {"Authorization": f"Bearer {self._key}"}
        assert self._token_provider is not None
        return {"Authorization": f"Bearer {self._token_provider()}"}

    def __repr__(self) -> str:  # never print the key
        return f"AuthHeaders(mode={self.mode!r})"


def entra_token_provider(scope: str) -> Callable[[], str]:  # pragma: no cover - needs Azure
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider

    provider: Callable[[], str] = get_bearer_token_provider(DefaultAzureCredential(), scope)
    return provider


def build_auth(
    auth_type: str, key: str, kind: str, *, token_provider_factory: Callable[[str], Callable[[], str]] | None = None
) -> AuthHeaders:
    auth_type = (auth_type or "auto").lower()
    if auth_type not in AUTH_TYPES:
        raise EndpointConfigError(f"FOUNDRY_AUTH_TYPE must be one of: {', '.join(AUTH_TYPES)}")
    if auth_type == "auto":
        auth_type = ("api_key" if KEY_HEADER.get(kind) == "api-key" else "bearer") if key else "entra"
    if auth_type in ("api_key", "bearer"):
        if not key:
            raise EndpointConfigError(f"FOUNDRY_AUTH_TYPE={auth_type} needs FOUNDRY_API_KEY (put it in the service .env only)")
        return AuthHeaders(auth_type, key=key)
    factory: Any = token_provider_factory or entra_token_provider
    return AuthHeaders("entra", token_provider=factory(ENTRA_SCOPE[kind]))
