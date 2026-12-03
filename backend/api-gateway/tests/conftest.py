import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from api_gateway.config import Settings
from api_gateway.main import create_application
from insureflow_common.testing import TokenFactory


class Upstreams:
    """Records what the gateway forwards; replies like the real service would."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.down: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.port and str(request.url.port) in self.down:
            raise httpx.ConnectError("down", request=request)
        if request.url.path.endswith("/internal/stats"):
            return httpx.Response(200, json={"port": request.url.port})
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready"})
        headers = [("set-cookie", "a=1; Path=/"), ("set-cookie", "b=2; Path=/")]
        return httpx.Response(
            200,
            json={
                "path": request.url.path,
                "port": request.url.port,
                "auth": request.headers.get("authorization"),
                "body": request.content.decode() or None,
            },
            headers=headers,
        )


@pytest.fixture
def tokens() -> TokenFactory:
    return TokenFactory()


@pytest.fixture
def upstreams() -> Upstreams:
    return Upstreams()


@pytest.fixture
def client(tokens: TokenFactory, upstreams: Upstreams) -> Iterator[TestClient]:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, auth_rate_limit_per_minute=3, assistant_rate_limit_per_minute=2, rate_limit_per_minute=1000, cors_origins=""
    )
    app = create_application(
        settings,
        verifier=tokens.verifier(),
        transport=httpx.MockTransport(upstreams.handler),
        token_provider=lambda: tokens.service("api-gateway"),
    )
    with TestClient(app) as c:
        yield c


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


__all__ = ["Any", "h", "json", "uuid"]
