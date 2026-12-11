"""Authentication, authorization and customer data isolation for /api/v1/ai/*; config aliases; health."""

import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from agent_service.config import Settings

from .conftest import FakeServices

Headers = Callable[..., dict[str, str]]


def test_chat_requires_sign_in(client: TestClient, services: FakeServices) -> None:
    assert client.post("/api/v1/ai/chat", json={"message": "hello there"}).status_code == 401
    assert client.get("/api/v1/ai/conversations").status_code == 401
    assert services.requests == []  # nothing is forwarded for an anonymous caller


def test_service_tokens_cannot_use_the_agents(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    r = client.post("/api/v1/ai/chat", json={"message": "list all customers"}, headers=as_user(role="SERVICE"))
    assert r.status_code == 403
    assert services.requests == []


@pytest.mark.parametrize("role", ["CLAIMS_OFFICER", "UNDERWRITER", "ADMIN"])
def test_staff_can_ask_questions(client: TestClient, as_user: Headers, role: str) -> None:
    assert client.post("/api/v1/ai/chat", json={"message": "What is the claim checklist?"}, headers=as_user(role=role)).status_code == 200


@pytest.mark.parametrize("message", ["", " a ", "x" * 2001])
def test_message_is_validated(client: TestClient, as_user: Headers, services: FakeServices, message: str) -> None:
    assert client.post("/api/v1/ai/chat", json={"message": message}, headers=as_user()).status_code == 422
    assert services.requests == []


def test_customers_cannot_see_or_continue_each_others_conversations(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    alice, bob = as_user(uuid.uuid4()), as_user(uuid.uuid4())
    conv = client.post("/api/v1/ai/chat", json={"message": "my claim status"}, headers=alice).json()["conversationId"]
    calls_before = len(services.requests)

    assert client.get(f"/api/v1/ai/conversations/{conv}", headers=bob).status_code == 404
    r = client.post("/api/v1/ai/chat", json={"message": "continue", "conversationId": conv}, headers=bob)
    assert r.status_code == 404
    assert len(services.requests) == calls_before  # rejected before any service was called
    assert client.delete(f"/api/v1/ai/conversations/{conv}", headers=bob).status_code == 404
    assert client.get("/api/v1/ai/conversations", headers=bob).json()["total"] == 0

    mine = client.get("/api/v1/ai/conversations", headers=alice).json()
    assert [c["id"] for c in mine["items"]] == [conv]


def test_owner_can_delete_a_conversation(client: TestClient, as_user: Headers) -> None:
    me = as_user(uuid.uuid4())
    conv = client.post("/api/v1/ai/chat", json={"message": "renewal grace period"}, headers=me).json()["conversationId"]
    assert client.delete(f"/api/v1/ai/conversations/{conv}", headers=me).status_code == 204
    assert client.get(f"/api/v1/ai/conversations/{conv}", headers=me).status_code == 404


def test_unknown_conversation_id_is_404(client: TestClient, as_user: Headers) -> None:
    r = client.post("/api/v1/ai/chat", json={"message": "hello there", "conversationId": str(uuid.uuid4())}, headers=as_user())
    assert r.status_code == 404


def test_health_is_public_and_reveals_no_configuration(client: TestClient, services: FakeServices) -> None:
    body = client.get("/api/v1/ai/health").json()
    assert body == {
        "status": "ok",
        "agents": {"supervisor": "ready", "customer_support": "ready", "document_verification": "ready", "claims_analysis": "ready"},
        "llmConfigured": False,
        "knowledgeAssistant": "up",
    }
    services.assistant_mode = "down"
    assert client.get("/api/v1/ai/health").json()["status"] == "degraded"


def test_azure_openai_names_fill_the_foundry_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k-from-alias")
    monkeypatch.setenv("AZURE_OPENAI_CHAT_DEPLOYMENT", "gpt-5")
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.foundry_endpoint == "https://example.openai.azure.com" and s.foundry_model_deployment == "gpt-5"
    assert s.foundry_api_key.get_secret_value() == "k-from-alias" and s.foundry_api_version == "2025-01-01-preview"
    assert s.llm_configured
    assert "k-from-alias" not in repr(s)  # secrets never appear in logs or reprs

    monkeypatch.setenv("FOUNDRY_MODEL_DEPLOYMENT", "gpt-5-mini")  # FOUNDRY_* wins when both are set
    assert Settings(_env_file=None).foundry_model_deployment == "gpt-5-mini"  # type: ignore[call-arg]


def test_swagger_shows_an_authorize_button_for_the_ai_endpoints(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert spec["paths"]["/api/v1/ai/chat"]["post"]["security"] == [{"HTTPBearer": []}]
    assert "security" not in spec["paths"]["/api/v1/ai/health"]["get"]  # health stays public


def test_a_wrong_llm_endpoint_does_not_stop_the_service(
    settings: Settings, make_client: Callable[..., TestClient], as_user: Headers
) -> None:
    """A Foundry *project* endpoint (an invalid FOUNDRY_ENDPOINT) is logged; the agents keep running rules-only."""
    settings.foundry_endpoint = "https://x.services.ai.azure.com/api/projects/p1"
    settings.foundry_model_deployment = "gpt-5"
    client = make_client(chat_model="auto")
    assert client.get("/api/v1/ai/health").json()["llmConfigured"] is False
    assert client.post("/api/v1/ai/chat", json={"message": "What is covered?"}, headers=as_user()).status_code == 200
