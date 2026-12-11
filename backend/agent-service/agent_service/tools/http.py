"""Calls to other InsureFlow services on behalf of the signed-in user.

Every tool call forwards the user's own bearer token, so the called service applies its normal authentication,
ownership and RBAC rules: an agent can never see more than the user could see in the portal. Agents never touch
another service's database and never run SQL.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from insureflow_common.errors import AppError, ForbiddenError, NotFoundError, RateLimitedError, UnauthorizedError

log = logging.getLogger("agent.tools")


class ToolUnavailableError(Exception):
    """The service could not be reached, timed out, or failed (5xx / invalid response). Agents fall back safely."""


@dataclass
class StepLog:
    """Tool calls made while handling one request; stored on the AgentRun (names, status and timings only)."""

    steps: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, status: str, started: float, detail: str | None = None) -> None:
        step: dict[str, Any] = {"tool": name, "status": status, "ms": int((time.monotonic() - started) * 1000)}
        if detail:
            step["detail"] = detail[:200]
        self.steps.append(step)


class UserTokenCaller:
    """One HTTP client per target service. `transport` is for tests (httpx.MockTransport)."""

    def __init__(self, name: str, base_url: str, timeout: float, transport: httpx.BaseTransport | None = None) -> None:
        self.name = name
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    def call(
        self,
        method: str,
        path: str,
        token: str,
        steps: StepLog,
        *,
        tool: str,
        json: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        started = time.monotonic()
        try:
            resp = self.client.request(method, path, json=json, params=params, headers={"authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            steps.add(tool, "unavailable", started, type(exc).__name__)
            log.warning("%s %s %s unreachable: %s", self.name, method, path, exc)
            raise ToolUnavailableError(f"{self.name} is unavailable") from exc
        if resp.status_code >= 500:
            steps.add(tool, "unavailable", started, f"HTTP {resp.status_code}")
            log.warning("%s %s %s returned %s", self.name, method, path, resp.status_code)
            raise ToolUnavailableError(f"{self.name} returned an error")
        if resp.status_code >= 400:
            steps.add(tool, "rejected", started, f"HTTP {resp.status_code}")
            raise _client_error(resp)
        try:
            body = resp.json() if resp.content else None
        except ValueError as exc:
            steps.add(tool, "invalid", started, "response is not JSON")
            raise ToolUnavailableError(f"{self.name} returned an invalid response") from exc
        steps.add(tool, "ok", started)
        return body

    def get_bytes(self, path: str, token: str, steps: StepLog, *, tool: str, max_bytes: int) -> bytes:
        """Download a file (e.g. a document's content). Stops reading past max_bytes; the caller reports TOO_LARGE."""
        started = time.monotonic()
        try:
            with self.client.stream("GET", path, headers={"authorization": f"Bearer {token}", "accept": "*/*"}) as resp:
                if resp.status_code >= 500:
                    steps.add(tool, "unavailable", started, f"HTTP {resp.status_code}")
                    raise ToolUnavailableError(f"{self.name} returned an error")
                if resp.status_code >= 400:
                    resp.read()
                    steps.add(tool, "rejected", started, f"HTTP {resp.status_code}")
                    raise _client_error(resp)
                data = bytearray()
                for chunk in resp.iter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        break  # one chunk over the limit is enough to report TOO_LARGE
        except httpx.HTTPError as exc:
            steps.add(tool, "unavailable", started, type(exc).__name__)
            raise ToolUnavailableError(f"{self.name} is unavailable") from exc
        steps.add(tool, "ok", started)
        return bytes(data)


def _client_error(resp: httpx.Response) -> AppError:
    """Pass the called service's 4xx on unchanged in meaning (the user is not allowed, the record does not exist ...)."""
    try:
        err = resp.json().get("error", {})
        message, code = str(err.get("message") or ""), str(err.get("code") or "")
    except (ValueError, AttributeError):
        message, code = "", ""
    if resp.status_code == 401:
        return UnauthorizedError(message or "Sign in again")
    if resp.status_code == 403:
        return ForbiddenError(message or "Not allowed")
    if resp.status_code == 404:
        return NotFoundError(message or "Not found")
    if resp.status_code == 429:
        return RateLimitedError(message or "Too many requests; try again shortly")
    return AppError(message or "The request was rejected", code=code or "REJECTED", status_code=resp.status_code)
