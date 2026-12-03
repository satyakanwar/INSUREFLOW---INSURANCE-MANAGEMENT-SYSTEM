import httpx
import pytest

from insureflow_common.errors import AppError, DependencyUnavailableError, NotFoundError
from insureflow_common.http import ServiceClient


def client(handler: object, retries: int = 1) -> ServiceClient:
    return ServiceClient("doc", "http://doc", lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)), retries=retries)  # type: ignore[arg-type]


def test_get_bytes_returns_body_with_token_and_retries_5xx() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.headers["authorization"])
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=b"%PDF-1.4 data")

    assert client(handler).get_bytes("/api/v1/documents/1/content") == b"%PDF-1.4 data"
    assert calls == ["Bearer tok", "Bearer tok"]


def test_get_bytes_errors() -> None:
    with pytest.raises(NotFoundError):
        client(lambda r: httpx.Response(404, json={"error": {"code": "DOCUMENT_NOT_FOUND", "message": "nope"}})).get_bytes("/x")
    with pytest.raises(AppError) as exc:
        client(lambda r: httpx.Response(200, content=b"x" * 100)).get_bytes("/x", max_bytes=10)
    assert exc.value.code == "FILE_TOO_LARGE"
    with pytest.raises(DependencyUnavailableError):
        client(lambda r: httpx.Response(500), retries=0).get_bytes("/x")
