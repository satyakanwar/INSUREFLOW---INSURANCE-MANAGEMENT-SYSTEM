"""Microsoft Foundry LLM layer (ADR-018): endpoint resolution, auth, request bodies, parsing, retries, failures, secrecy.

Everything runs against httpx.MockTransport: no network, no Azure credentials."""

import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from assistant_service.config import Settings
from assistant_service.embeddings import EmbeddingError
from assistant_service.llm.auth import build_auth
from assistant_service.llm.endpoint import EndpointConfigError, resolve_endpoint
from assistant_service.llm.factory import (
    build_foundry_chat_model,
    build_foundry_embedder,
    resolve_chat_endpoint,
    resolve_embedding_endpoint,
)
from assistant_service.llm.foundry import FoundryChatModel, FoundryHttp

KEY = "sk-test-SECRET-KEY-123456"
RESOURCE = "https://insureflow-ai.services.ai.azure.com"
TARGET_URI = (
    "https://insureflow-ai.cognitiveservices.azure.com/openai/deployments/gpt-oss-20b/chat/completions?api-version=2025-01-01-preview"
)
MANAGED = "https://gptoss-endpoint.centralindia.inference.ml.azure.com"


def settings(**kw: Any) -> Settings:
    base: dict[str, Any] = {"_env_file": None, "app_env": "test", "anthropic_api_key": "", "foundry_api_key": KEY}
    base.update(kw)
    return Settings(**base)


class Recorder:
    """httpx transport that records requests and replies from a script of responses (status, json[, headers])."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        status, body, *rest = item
        return httpx.Response(status, json=body, headers=rest[0] if rest else None)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def body(self, i: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[i].content)


def chat_ok(text: str = "Pre-existing diseases are covered after 36 months [S1].", **extra: Any) -> tuple[int, dict[str, Any]]:
    message = {"role": "assistant", "content": text, "reasoning_content": "SECRET CHAIN OF THOUGHT"}
    return 200, {
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 9},
        **extra,
    }


def chat_model(rec: Recorder, s: Settings | None = None, sleeps: list[float] | None = None) -> FoundryChatModel:
    model = build_foundry_chat_model(s or settings(foundry_endpoint=TARGET_URI), client=rec.client())
    model.http.sleep = sleeps.append if sleeps is not None else (lambda _: None)  # type: ignore[assignment]
    return model


MESSAGES = [{"role": "user", "content": "What is the waiting period?"}]


# ---------------------------------------------------------------- endpoint resolution (requirement: inspect, don't assume)


@pytest.mark.parametrize(
    ("endpoint", "op", "version", "kind", "url", "model"),
    [
        (TARGET_URI, "chat_completions", "", "azure_openai", TARGET_URI, None),
        (
            RESOURCE,
            "chat_completions",
            "2024-10-21",
            "azure_openai",
            f"{RESOURCE}/openai/deployments/gpt-oss-20b/chat/completions?api-version=2024-10-21",
            None,
        ),
        (
            RESOURCE,
            "responses",
            "2025-04-01-preview",
            "azure_openai",
            f"{RESOURCE}/openai/responses?api-version=2025-04-01-preview",
            "gpt-oss-20b",
        ),
        (f"{RESOURCE}/openai/v1", "chat_completions", "", "openai_v1", f"{RESOURCE}/openai/v1/chat/completions", "gpt-oss-20b"),
        (
            f"{RESOURCE}/models",
            "chat_completions",
            "2024-05-01-preview",
            "model_inference",
            f"{RESOURCE}/models/chat/completions?api-version=2024-05-01-preview",
            "gpt-oss-20b",
        ),
        (MANAGED, "chat_completions", "ignored", "managed_online", f"{MANAGED}/v1/chat/completions", None),
        (f"{MANAGED}/v1/responses", "responses", "", "managed_online", f"{MANAGED}/v1/responses", None),
    ],
)
def test_endpoint_shapes_are_resolved(endpoint: str, op: Any, version: str, kind: str, url: str, model: str | None) -> None:
    r = resolve_endpoint(endpoint, operation=op, deployment="gpt-oss-20b", api_version=version)
    assert (r.kind, r.url, r.model) == (kind, url, model)


def test_api_version_override_replaces_the_target_uri_value() -> None:
    r = resolve_endpoint(TARGET_URI, operation="chat_completions", deployment="gpt-oss-20b", api_version="2024-10-21")
    assert r.url.endswith("?api-version=2024-10-21") and r.safe_url.endswith("/chat/completions")


@pytest.mark.parametrize(
    ("endpoint", "op", "kwargs", "message"),
    [
        (RESOURCE, "chat_completions", {}, "needs an API version"),
        (f"{RESOURCE}/api/projects/insureflow", "chat_completions", {}, "project"),
        (TARGET_URI, "embeddings", {}, "points at /chat/completions"),
        ("https://example.com", "chat_completions", {}, "FOUNDRY_ENDPOINT_TYPE"),
        ("http://insecure.openai.azure.com", "chat_completions", {}, "https"),
        ("", "chat_completions", {}, "not set"),
        (f"{RESOURCE}/models", "responses", {"api_version": "x"}, "no Responses API"),
        (RESOURCE, "chat_completions", {"api_version": "x", "kind": "weird"}, "FOUNDRY_ENDPOINT_TYPE"),
    ],
)
def test_bad_endpoint_settings_fail_with_a_fix_it_message(endpoint: str, op: Any, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(EndpointConfigError, match=message):
        resolve_endpoint(endpoint, operation=op, deployment="gpt-oss-20b", **kwargs)


def test_explicit_endpoint_type_overrides_detection() -> None:
    r = resolve_endpoint("https://my-proxy.example.com", operation="chat_completions", deployment="gpt-oss-20b", kind="managed_online")
    assert r.url == "https://my-proxy.example.com/v1/chat/completions"


# ---------------------------------------------------------------- configuration


def test_llm_provider_auto_prefers_foundry_and_env_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings(foundry_endpoint=TARGET_URI).resolve_provider() == "microsoft_foundry"
    assert settings(foundry_endpoint="").resolve_provider() == "extractive"
    monkeypatch.setenv("LLM_PROVIDER", "extractive")
    assert Settings(_env_file=None, foundry_endpoint=TARGET_URI).resolve_provider() == "extractive"  # type: ignore[call-arg]


def test_startup_check_reports_missing_api_version() -> None:
    with pytest.raises(RuntimeError, match="FOUNDRY_API_VERSION"):
        settings(assistant_provider="microsoft_foundry", foundry_endpoint=RESOURCE).assert_llm_config()
    settings(assistant_provider="microsoft_foundry", foundry_endpoint=TARGET_URI).assert_llm_config()  # complete: no error


def test_startup_check_requires_endpoint_when_foundry_is_selected() -> None:
    with pytest.raises(RuntimeError, match="FOUNDRY_ENDPOINT"):
        settings(assistant_provider="microsoft_foundry", foundry_endpoint="").assert_llm_config()


def test_api_key_is_a_secret_and_never_printed() -> None:
    s = settings(foundry_endpoint=TARGET_URI)
    assert KEY not in repr(s) and KEY not in str(s.model_dump())
    model = build_foundry_chat_model(s, client=Recorder(chat_ok()).client())
    assert KEY not in repr(model) and KEY not in repr(model.http.auth)


# ---------------------------------------------------------------- authentication


def test_auth_header_follows_the_endpoint_kind() -> None:
    assert build_auth("auto", KEY, "azure_openai")() == {"api-key": KEY}
    assert build_auth("auto", KEY, "managed_online")() == {"Authorization": f"Bearer {KEY}"}
    assert build_auth("bearer", KEY, "azure_openai")() == {"Authorization": f"Bearer {KEY}"}


def test_no_key_uses_entra_id_with_the_right_scope() -> None:
    scopes: list[str] = []

    def factory(scope: str) -> Callable[[], str]:
        scopes.append(scope)
        return lambda: "entra-token"

    assert build_auth("auto", "", "azure_openai", token_provider_factory=factory)() == {"Authorization": "Bearer entra-token"}
    build_auth("entra", KEY, "managed_online", token_provider_factory=factory)
    assert scopes == ["https://cognitiveservices.azure.com/.default", "https://ml.azure.com/.default"]


def test_key_auth_without_key_is_a_config_error() -> None:
    with pytest.raises(EndpointConfigError, match="FOUNDRY_API_KEY"):
        build_auth("api_key", "", "azure_openai")


# ---------------------------------------------------------------- successful responses


def test_chat_completions_request_and_reasoning_is_discarded() -> None:
    rec = Recorder(chat_ok())
    result = chat_model(rec).complete("SYSTEM RULES", MESSAGES)
    assert result.text == "Pre-existing diseases are covered after 36 months [S1]." and not result.failed
    assert (result.input_tokens, result.output_tokens) == (50, 9)
    assert "SECRET CHAIN" not in result.text
    req = rec.requests[0]
    assert str(req.url) == TARGET_URI and req.headers["api-key"] == KEY and "authorization" not in req.headers
    body = rec.body()
    assert body["messages"][0] == {"role": "system", "content": "SYSTEM RULES"} and body["messages"][1:] == MESSAGES
    assert body["max_completion_tokens"] == 2048 and body["reasoning_effort"] == "low" and "model" not in body


def test_responses_api_request_and_parsing() -> None:
    reply = {
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "SECRET CHAIN OF THOUGHT"}]},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Covered after 36 months [S1]."}]},
        ],
        "usage": {"input_tokens": 40, "output_tokens": 7},
    }
    rec = Recorder((200, reply))
    s = settings(foundry_endpoint=RESOURCE, foundry_api_style="responses", foundry_api_version="2025-04-01-preview")
    result = chat_model(rec, s).complete("SYSTEM", MESSAGES)
    assert result.text == "Covered after 36 months [S1]." and result.output_tokens == 7
    body = rec.body()
    assert body["model"] == "gpt-oss-20b" and body["instructions"] == "SYSTEM" and body["input"] == MESSAGES
    assert body["max_output_tokens"] == 2048 and body["reasoning"] == {"effort": "low"}
    assert str(rec.requests[0].url) == f"{RESOURCE}/openai/responses?api-version=2025-04-01-preview"


def test_managed_online_endpoint_uses_bearer_and_max_tokens() -> None:
    rec = Recorder(chat_ok())
    chat_model(rec, settings(foundry_endpoint=MANAGED, foundry_reasoning_effort="")).complete("S", MESSAGES)
    req = rec.requests[0]
    assert str(req.url) == f"{MANAGED}/v1/chat/completions" and req.headers["authorization"] == f"Bearer {KEY}"
    body = rec.body()
    assert body["max_tokens"] == 2048 and "reasoning_effort" not in body and "model" not in body


def test_content_parts_list_is_joined() -> None:
    rec = Recorder(
        (
            200,
            {
                "choices": [
                    {"finish_reason": "stop", "message": {"content": [{"type": "text", "text": "A "}, {"type": "text", "text": "B"}]}}
                ]
            },
        )
    )
    assert chat_model(rec).complete("S", MESSAGES).text == "A B"


# ---------------------------------------------------------------- failures, timeouts, retries


def test_transient_errors_are_retried_with_retry_after() -> None:
    rec = Recorder((429, {"error": {"code": "429"}}, {"retry-after": "2"}), (503, {}), chat_ok())
    sleeps: list[float] = []
    result = chat_model(rec, sleeps=sleeps).complete("S", MESSAGES)
    assert not result.failed and len(rec.requests) == 3
    assert sleeps[0] == 2.0 and len(sleeps) == 2


def test_retries_are_bounded_then_the_call_fails_softly() -> None:
    rec = Recorder((503, {"error": {"code": "ServiceUnavailable"}}))
    result = chat_model(rec, settings(foundry_endpoint=TARGET_URI, foundry_max_retries=2)).complete("S", MESSAGES)
    assert result.failed and result.text == "" and len(rec.requests) == 3


def test_timeout_is_retried_then_reported_as_failure() -> None:
    rec = Recorder(httpx.ReadTimeout("slow"))
    result = chat_model(rec, settings(foundry_endpoint=TARGET_URI, foundry_max_retries=1)).complete("S", MESSAGES)
    assert result.failed and len(rec.requests) == 2


def test_timeout_setting_is_passed_to_httpx() -> None:
    rec = Recorder(chat_ok())
    chat_model(rec, settings(foundry_endpoint=TARGET_URI, foundry_timeout_seconds=7)).complete("S", MESSAGES)
    assert rec.requests[0].extensions["timeout"]["read"] == 7


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(status: int) -> None:
    rec = Recorder((status, {"error": {"code": "Bad", "message": "nope"}}))
    assert chat_model(rec).complete("S", MESSAGES).failed and len(rec.requests) == 1


def test_connection_error_fails_softly() -> None:
    rec = Recorder(httpx.ConnectError("dns"))
    assert chat_model(rec, settings(foundry_endpoint=TARGET_URI, foundry_max_retries=0)).complete("S", MESSAGES).failed


def test_content_filter_is_declined() -> None:
    rec = Recorder((400, {"error": {"code": "content_filter", "message": "filtered"}}))
    assert chat_model(rec).complete("S", MESSAGES).declined
    rec = Recorder((200, {"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]}))
    assert chat_model(rec).complete("S", MESSAGES).declined


def test_unsupported_optional_parameters_are_dropped_once() -> None:
    rec = Recorder(
        (400, {"error": {"code": "BadRequest", "message": "Unrecognized request argument supplied: reasoning_effort"}}),
        (400, {"error": {"message": "Unsupported parameter: 'max_completion_tokens'"}}),
        chat_ok(),
    )
    model = chat_model(rec)
    assert not model.complete("S", MESSAGES).failed
    assert "reasoning_effort" not in rec.body() and rec.body()["max_tokens"] == 2048
    model.complete("S", MESSAGES)  # remembered for later calls: one request only
    assert len(rec.requests) == 4


def test_token_limit_during_reasoning_is_a_failure(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder((200, {"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "..."}}]}))
    with caplog.at_level(logging.WARNING):
        assert chat_model(rec).complete("S", MESSAGES).failed
    assert "FOUNDRY_MAX_OUTPUT_TOKENS" in caplog.text


def test_logs_never_contain_key_prompt_or_answer(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder((401, {"error": {"code": "401", "message": f"bad key {KEY}"}}))
    with caplog.at_level(logging.DEBUG):
        chat_model(rec).complete("SYSTEM PROMPT TEXT", [{"role": "user", "content": "my diabetes question"}])
        chat_model(Recorder(chat_ok("THE ANSWER"))).complete("SYSTEM PROMPT TEXT", MESSAGES)
    for secret in (KEY, "SYSTEM PROMPT TEXT", "diabetes", "THE ANSWER", "SECRET CHAIN"):
        assert secret not in caplog.text
    assert "HTTP 401" in caplog.text


def test_non_json_success_is_a_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>gateway</html>")

    s = settings(foundry_endpoint=TARGET_URI)
    model = build_foundry_chat_model(s, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert model.complete("S", MESSAGES).failed


def test_http_layer_raises_typed_errors_for_direct_users() -> None:
    from assistant_service.llm.base import LlmError

    endpoint = resolve_chat_endpoint(settings(foundry_endpoint=TARGET_URI))
    http = FoundryHttp(endpoint, build_auth("api_key", KEY, "azure_openai"), max_retries=0, client=Recorder((404, {})).client())
    with pytest.raises(LlmError) as info:
        http.post({})
    assert info.value.status == 404 and "FOUNDRY_ENDPOINT" in str(info.value)


# ---------------------------------------------------------------- embeddings


def emb_ok(n: int, dims: int) -> tuple[int, dict[str, Any]]:
    data = [{"index": i, "embedding": [0.1 * i] * dims} for i in range(n)]
    return 200, {"data": list(reversed(data)), "usage": {"prompt_tokens": n}}


def test_embedding_endpoint_is_derived_from_the_chat_resource() -> None:
    s = settings(foundry_endpoint=TARGET_URI, foundry_embedding_deployment="text-embedding-3-large", embedding_dimensions=3072)
    r = resolve_embedding_endpoint(s)
    assert r.url == (
        "https://insureflow-ai.cognitiveservices.azure.com/openai/deployments/text-embedding-3-large/embeddings"
        "?api-version=2025-01-01-preview"
    )
    assert s.resolve_embedding_provider() == "microsoft_foundry" and s.embedding_model_id == "text-embedding-3-large:3072"


def test_managed_chat_endpoint_needs_a_separate_embedding_endpoint() -> None:
    s = settings(foundry_endpoint=MANAGED, foundry_embedding_deployment="text-embedding-3-large")
    with pytest.raises(EndpointConfigError, match="FOUNDRY_EMBEDDING_ENDPOINT"):
        resolve_embedding_endpoint(s)
    s = settings(
        foundry_endpoint=MANAGED,
        foundry_embedding_endpoint=RESOURCE,
        foundry_embedding_deployment="text-embedding-3-large",
        foundry_embedding_api_version="2024-10-21",
        foundry_embedding_api_key="emb-key",
    )
    rec = Recorder(emb_ok(1, 3072))
    build_foundry_embedder(s.model_copy(update={"embedding_dimensions": 3072}), client=rec.client()).embed(["x"])
    assert rec.requests[0].headers["api-key"] == "emb-key"


def test_embeddings_are_batched_sorted_and_sized() -> None:
    s = settings(
        foundry_endpoint=TARGET_URI, foundry_embedding_deployment="text-embedding-3-large", embedding_dimensions=8, embedding_batch_size=2
    )
    rec = Recorder(emb_ok(2, 8), emb_ok(1, 8))
    vectors = build_foundry_embedder(s, client=rec.client()).embed(["a\nb", "c", "d"])
    assert len(vectors) == 3 and vectors[0][0] == 0.0 and vectors[1][0] == pytest.approx(0.1)
    assert rec.body(0) == {"input": ["a b", "c"], "dimensions": 8} and len(rec.requests) == 2


def test_embedding_dimension_mismatch_is_rejected() -> None:
    s = settings(foundry_endpoint=TARGET_URI, foundry_embedding_deployment="text-embedding-3-large", embedding_dimensions=3072)
    with pytest.raises(EmbeddingError, match="EMBEDDING_DIMENSIONS"):
        build_foundry_embedder(s, client=Recorder(emb_ok(1, 1536)).client()).embed(["x"])


@pytest.mark.parametrize(
    ("status", "message"), [(401, "credentials"), (404, "not found"), (400, "EMBEDDING_DIMENSIONS"), (500, "unavailable")]
)
def test_embedding_failures_are_safe_messages(status: int, message: str) -> None:
    s = settings(foundry_endpoint=TARGET_URI, foundry_embedding_deployment="te3l", foundry_max_retries=0, azure_max_retries=0)
    with pytest.raises(EmbeddingError, match=message) as info:
        build_foundry_embedder(s, client=Recorder((status, {"error": {"message": KEY}})).client()).embed(["x"])
    assert KEY not in str(info.value)


def test_build_embedder_routes_to_foundry() -> None:
    from assistant_service.embeddings import build_embedder
    from assistant_service.llm.foundry import FoundryEmbedder

    s = settings(foundry_endpoint=TARGET_URI, foundry_embedding_deployment="text-embedding-3-large")
    assert isinstance(build_embedder(s), FoundryEmbedder)
    with pytest.raises(EmbeddingError):
        build_embedder(settings(foundry_endpoint=""))


def test_probe_reports_without_leaking_the_key(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    from assistant_service.llm import probe

    rec = Recorder(chat_ok("OK"))
    real = probe.build_foundry_chat_model
    monkeypatch.setattr(probe, "build_foundry_chat_model", lambda s: real(s, client=rec.client()))
    assert probe._chat(settings(foundry_endpoint=TARGET_URI)) is True
    out = capsys.readouterr().out
    assert "azure_openai / chat_completions" in out and "api_key" in out and KEY not in out and "OK in" in out
    assert probe._chat(settings(foundry_endpoint="https://x.services.ai.azure.com")) is False  # missing api-version
    assert "FOUNDRY_API_VERSION" in capsys.readouterr().out
