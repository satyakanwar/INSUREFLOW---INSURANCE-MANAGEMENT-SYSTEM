"""Service-to-service HTTP: timeouts, retries for idempotent GETs, service tokens, error mapping."""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from .context import get_correlation_id
from .errors import AppError, DependencyUnavailableError, NotFoundError

log = logging.getLogger("insureflow.http")

DEFAULT_TIMEOUT = httpx.Timeout(5.0, connect=3.0)


class ServiceTokenProvider:
    """Fetches and caches a short-lived service JWT from Auth using client credentials."""

    def __init__(self, auth_url: str, client_id: str, client_secret: str, client: httpx.Client | None = None) -> None:
        self.auth_url = auth_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self._client = client
        self._token: str | None = None
        self._expires = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:
            if self._token and time.monotonic() < self._expires - 60:
                return self._token
            if not self.client_id or not self.client_secret:
                raise DependencyUnavailableError("Service credentials are not configured (SERVICE_CLIENT_ID/SECRET)")
            client = self._client or httpx.Client(timeout=DEFAULT_TIMEOUT)
            try:
                resp = client.post(
                    f"{self.auth_url}/api/v1/auth/service-token",
                    json={"clientId": self.client_id, "clientSecret": self.client_secret},
                )
            except httpx.HTTPError as exc:
                raise DependencyUnavailableError("Auth service unavailable") from exc
            if resp.status_code != 200:
                raise DependencyUnavailableError(f"Could not obtain service token ({resp.status_code})")
            data = resp.json()
            self._token = data["accessToken"]
            self._expires = time.monotonic() + int(data.get("expiresIn", 300))
            return self._token


class ServiceClient:
    def __init__(
        self,
        name: str,
        base_url: str,
        token_provider: Callable[[], str] | None = None,
        client: httpx.Client | None = None,
        retries: int = 2,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.token_provider = token_provider
        self.client = client or httpx.Client(timeout=DEFAULT_TIMEOUT)
        self.retries = retries

    def _headers(self) -> dict[str, str]:
        headers = {"accept": "application/json"}
        cid = get_correlation_id()
        if cid:
            headers["x-correlation-id"] = cid
        if self.token_provider:
            headers["authorization"] = f"Bearer {self.token_provider()}"
        return headers

    def _raise_for(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        code = err.get("code") or "UPSTREAM_ERROR"
        message = err.get("message") or f"{self.name} returned {resp.status_code}"
        if resp.status_code == 404:
            raise NotFoundError(message, code=code)
        if resp.status_code >= 500:
            raise DependencyUnavailableError(f"{self.name} failed: {message}")
        raise AppError(message, code=code, status_code=resp.status_code, details=err.get("details"))

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        attempts = self.retries + 1 if method.upper() == "GET" else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                resp = self.client.request(method, url, headers=self._headers(), **kwargs)
                if resp.status_code >= 500 and attempt < attempts - 1:
                    time.sleep(0.2 * (2**attempt))
                    continue
                self._raise_for(resp)
                return resp.json() if resp.content else None
            except httpx.HTTPError as exc:
                last_exc = exc
                log.warning("%s %s %s failed (attempt %s): %s", self.name, method, path, attempt + 1, exc)
                if attempt < attempts - 1:
                    time.sleep(0.2 * (2**attempt))
        raise DependencyUnavailableError(f"{self.name} is unavailable") from last_exc

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, json: Any = None) -> Any:
        return self.request("POST", path, json=json)

    def get_bytes(self, path: str, max_bytes: int | None = None) -> bytes:
        """GET a binary body (e.g. a document's content). Retries like GET; refuses bodies above max_bytes."""
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                headers = {**self._headers(), "accept": "*/*"}
                with self.client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code >= 500 and attempt < self.retries:
                        time.sleep(0.2 * (2**attempt))
                        continue
                    if resp.status_code >= 400:
                        resp.read()
                        self._raise_for(resp)
                    chunks, total = [], 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if max_bytes is not None and total > max_bytes:
                            raise AppError(f"{self.name} returned a file larger than allowed", code="FILE_TOO_LARGE", status_code=413)
                        chunks.append(chunk)
                    return b"".join(chunks)
            except httpx.HTTPError as exc:
                last_exc = exc
                log.warning("%s GET %s failed (attempt %s): %s", self.name, path, attempt + 1, exc)
                if attempt < self.retries:
                    time.sleep(0.2 * (2**attempt))
        raise DependencyUnavailableError(f"{self.name} is unavailable") from last_exc
