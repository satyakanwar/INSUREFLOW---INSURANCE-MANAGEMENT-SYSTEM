"""Microsoft Foundry adapters over plain HTTPS (httpx): chat (Chat Completions or Responses API) and embeddings.

No vendor SDK is used, because Foundry deployments differ in URL shape and auth (see endpoint.py) and not all of them are
compatible with the Azure OpenAI SDK. Behaviour:

- Timeout per request (FOUNDRY_TIMEOUT_SECONDS) and up to FOUNDRY_MAX_RETRIES retries with exponential backoff + jitter for
  transient failures only: connection errors, timeouts, HTTP 408/429/500/502/503/504 (Retry-After is honoured, capped).
- 4xx errors are not retried. A 400 that rejects an optional parameter this deployment doesn't support (reasoning effort,
  max_completion_tokens) is retried once without it, and the adapter remembers that for later calls.
- Reasoning output (gpt-oss `reasoning_content` / `reasoning`, Responses `reasoning` items) is never read, returned or logged.
- Logs carry status codes, error codes, latency and token counts only: never prompts, answers, keys or response bodies.
"""

import logging
import random
import time
from collections.abc import Callable
from typing import Any

import httpx

from .auth import AuthHeaders
from .base import Completion, LlmError
from .endpoint import ResolvedEndpoint

log = logging.getLogger("assistant.llm.foundry")

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 20.0


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class ContentFilteredError(LlmError):
    """The provider's content filter blocked the prompt or the answer."""


def _error_info(response: httpx.Response) -> tuple[str, str]:
    """(code, message) from an OpenAI-style error body. Used for decisions; only the code is logged."""
    try:
        body = response.json()
    except ValueError:
        return "", ""
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        code = str(err.get("code") or err.get("type") or "")
        inner = _dict(err.get("innererror"))
        if inner.get("code") == "ResponsibleAIPolicyViolation":
            code = "content_filter"
        return code, str(err.get("message") or "")
    if isinstance(body, dict) and "detail" in body:  # vLLM / FastAPI style
        return "", str(body.get("detail"))
    return "", ""


def _retry_after(response: httpx.Response) -> float | None:
    for header in ("retry-after-ms", "retry-after"):
        value = response.headers.get(header)
        if not value:
            continue
        try:
            seconds = float(value) / (1000.0 if header == "retry-after-ms" else 1.0)
        except ValueError:
            continue
        return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))
    return None


class FoundryHttp:
    """POST JSON to one resolved endpoint with auth, timeout and retries."""

    def __init__(
        self,
        endpoint: ResolvedEndpoint,
        auth: AuthHeaders,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        base_delay: float = 0.5,
        max_delay: float = 8.0,
    ) -> None:
        self.endpoint = endpoint
        self.auth = auth
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.client = client or httpx.Client(timeout=timeout)
        self.sleep = sleep
        self.base_delay = base_delay
        self.max_delay = max_delay

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        attempts = self.max_retries + 1
        for n in range(attempts):
            wait: float | None = None
            try:
                response = self.client.post(
                    self.endpoint.url,
                    json=body,
                    headers={**self.auth(), "Content-Type": "application/json", "Accept": "application/json"},
                    timeout=self.timeout,
                )
            except httpx.TimeoutException as exc:
                error = LlmError(f"Request to the model endpoint timed out after {self.timeout:.0f}s", transient=True)
                error.__cause__ = exc
            except httpx.TransportError as exc:
                error = LlmError(f"Could not reach the model endpoint ({type(exc).__name__})", transient=True)
                error.__cause__ = exc
            else:
                if response.status_code < 300:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise LlmError("The model endpoint returned a non-JSON response", status=response.status_code) from exc
                    if not isinstance(data, dict):
                        raise LlmError("The model endpoint returned an unexpected response", status=response.status_code)
                    return data
                code, message = _error_info(response)
                if code == "content_filter":
                    raise ContentFilteredError("Blocked by the content filter", status=response.status_code)
                transient = response.status_code in RETRYABLE_STATUS
                error = LlmError(_describe(response.status_code, code), status=response.status_code, transient=transient, detail=message)
                wait = _retry_after(response) if transient else None
            if not error.transient or n == attempts - 1:
                raise error
            jitter = 0.5 + random.random() / 2  # noqa: S311  # nosec B311 - backoff jitter, not cryptography
            delay = wait if wait is not None else min(self.max_delay, self.base_delay * (2**n)) * jitter
            log.info(
                "model endpoint: transient failure (%s), retry %d/%d in %.2fs", error.status or "network", n + 1, self.max_retries, delay
            )
            self.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover


def _describe(status: int, code: str) -> str:
    hint = {
        401: "credentials rejected (check FOUNDRY_API_KEY / FOUNDRY_AUTH_TYPE, or the Entra role assignment)",
        403: "access denied (check the role assignment or network rules on the Foundry resource)",
        404: "not found (check FOUNDRY_ENDPOINT, the deployment name and FOUNDRY_API_VERSION)",
        429: "rate limited / quota exceeded",
    }.get(status, "request failed")
    return f"Model endpoint returned HTTP {status}{f' ({code})' if code else ''}: {hint}"


def _text_parts(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # [{"type": "text", "text": "..."}]
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") in ("text", "output_text"))
    return ""


class FoundryChatModel:
    """ChatModel for a Foundry deployment such as gpt-oss-20b. `api_style`: chat_completions | responses."""

    name = "microsoft_foundry"

    def __init__(
        self,
        http: FoundryHttp,
        *,
        api_style: str = "chat_completions",
        max_output_tokens: int = 2048,
        reasoning_effort: str = "low",
        temperature: float | None = None,
    ) -> None:
        if api_style not in ("chat_completions", "responses"):
            raise ValueError("FOUNDRY_API_STYLE must be chat_completions or responses")
        self.http = http
        self.api_style = api_style
        self.max_output_tokens = max_output_tokens
        self.reasoning_effort = reasoning_effort.strip().lower()
        self.temperature = temperature
        # Chat Completions: Azure OpenAI deployments want max_completion_tokens; vLLM / model inference accept max_tokens.
        self.tokens_param = "max_completion_tokens" if http.endpoint.kind in ("azure_openai", "openai_v1") else "max_tokens"

    # ---- request bodies ----
    def _body(self, system: str, messages: list[dict[str, str]]) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.http.endpoint.model:
            body["model"] = self.http.endpoint.model
        if self.api_style == "responses":
            body["instructions"] = system
            body["input"] = [{"role": m["role"], "content": m["content"]} for m in messages]
            body["max_output_tokens"] = self.max_output_tokens
            if self.reasoning_effort:
                body["reasoning"] = {"effort": self.reasoning_effort}
        else:
            body["messages"] = [{"role": "system", "content": system}, *messages]
            body[self.tokens_param] = self.max_output_tokens
            if self.reasoning_effort:
                body["reasoning_effort"] = self.reasoning_effort
        if self.temperature is not None:
            body["temperature"] = self.temperature
        return body

    def _adapt_after_400(self, error: LlmError) -> bool:
        """Drop an optional parameter the deployment rejected. True = worth one more try."""
        detail = error.detail.lower()
        if self.reasoning_effort and "reasoning" in detail:
            log.warning("model endpoint rejected the reasoning-effort parameter; continuing without it")
            self.reasoning_effort = ""
            return True
        if self.api_style == "chat_completions" and self.tokens_param == "max_completion_tokens" and "max_completion_tokens" in detail:
            log.warning("model endpoint rejected max_completion_tokens; using max_tokens")
            self.tokens_param = "max_tokens"
            return True
        if self.temperature is not None and "temperature" in detail:
            log.warning("model endpoint rejected temperature; continuing without it")
            self.temperature = None
            return True
        return False

    # ---- call ----
    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        started = time.perf_counter()
        data: dict[str, Any] | None = None
        for _ in range(3):
            try:
                data = self.http.post(self._body(system, messages))
                break
            except ContentFilteredError:
                log.info("model endpoint: content filter blocked the request")
                return Completion("", self.name, declined=True)
            except LlmError as exc:
                if exc.status == 400 and self._adapt_after_400(exc):
                    continue
                log.warning("model endpoint failed: %s", exc)
                return Completion("", self.name, failed=True)
        if data is None:
            return Completion("", self.name, failed=True)
        result = self._parse_responses(data) if self.api_style == "responses" else self._parse_chat(data)
        log.info(
            "model endpoint: ok=%s latency_ms=%d input_tokens=%s output_tokens=%s",
            not result.failed,
            int((time.perf_counter() - started) * 1000),
            result.input_tokens,
            result.output_tokens,
        )
        return result

    def _parse_chat(self, data: dict[str, Any]) -> Completion:
        usage = _dict(data.get("usage"))
        tin, tout = usage.get("prompt_tokens"), usage.get("completion_tokens")
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return Completion("", self.name, failed=True, input_tokens=tin, output_tokens=tout)
        choice = choices[0]
        if choice.get("finish_reason") == "content_filter":
            return Completion("", self.name, declined=True, input_tokens=tin, output_tokens=tout)
        message = _dict(choice.get("message"))
        text = _text_parts(message.get("content")).strip()  # reasoning_content / reasoning are deliberately ignored
        if not text and choice.get("finish_reason") == "length":
            log.warning(
                "model endpoint: output token limit reached before an answer (raise FOUNDRY_MAX_OUTPUT_TOKENS or lower reasoning effort)"
            )
        return Completion(text, self.name, failed=not text, input_tokens=tin, output_tokens=tout)

    def _parse_responses(self, data: dict[str, Any]) -> Completion:
        usage = _dict(data.get("usage"))
        tin, tout = usage.get("input_tokens"), usage.get("output_tokens")
        details = _dict(data.get("incomplete_details"))
        if details.get("reason") == "content_filter":
            return Completion("", self.name, declined=True, input_tokens=tin, output_tokens=tout)
        parts: list[str] = []
        for item in data.get("output") or []:
            if isinstance(item, dict) and item.get("type") == "message":  # "reasoning" items are skipped
                parts.append(_text_parts(item.get("content")))
        text = "".join(parts).strip()
        if not text and isinstance(data.get("output_text"), str):
            text = data["output_text"].strip()
        if not text and details.get("reason") == "max_output_tokens":
            log.warning(
                "model endpoint: output token limit reached before an answer (raise FOUNDRY_MAX_OUTPUT_TOKENS or lower reasoning effort)"
            )
        return Completion(text, self.name, failed=not text, input_tokens=tin, output_tokens=tout)

    def __repr__(self) -> str:
        return f"FoundryChatModel(url={self.http.endpoint.safe_url!r}, style={self.api_style!r}, auth={self.http.auth.mode!r})"


class FoundryEmbedder:
    """Embedder for a Foundry embedding deployment (e.g. text-embedding-3-small/-large). Same model for chunks and queries."""

    def __init__(self, http: FoundryHttp, deployment: str, dimensions: int, batch_size: int = 16, send_dimensions: bool = True) -> None:
        if not deployment:
            raise ValueError("FOUNDRY_EMBEDDING_DEPLOYMENT is not set")
        self.http = http
        self.deployment = deployment
        self.dimensions = dimensions
        self.batch_size = max(1, batch_size)
        self.send_dimensions = send_dimensions  # text-embedding-3-* accept it; ada-002 does not
        self.model_id = f"{deployment}:{dimensions}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        from ..embeddings import EmbeddingError

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = [t.replace("\n", " ").strip() or " " for t in texts[start : start + self.batch_size]]
            body: dict[str, Any] = {"input": batch}
            if self.http.endpoint.model:
                body["model"] = self.http.endpoint.model
            if self.send_dimensions:
                body["dimensions"] = self.dimensions
            try:
                data = self.http.post(body)
            except LlmError as exc:
                if exc.status in (401, 403):
                    raise EmbeddingError("The embedding service rejected the credentials") from exc
                if exc.status == 404:
                    raise EmbeddingError("The embedding deployment was not found (check FOUNDRY_EMBEDDING_DEPLOYMENT / endpoint)") from exc
                if exc.status == 400:
                    raise EmbeddingError("The embedding service rejected the request (check EMBEDDING_DIMENSIONS for this model)") from exc
                log.warning("embedding request failed: %s", exc)
                raise EmbeddingError("The embedding service is unavailable") from exc
            items = data.get("data")
            if not isinstance(items, list) or len(items) != len(batch):
                raise EmbeddingError("The embedding service returned the wrong number of vectors")
            for item in sorted(items, key=lambda d: d.get("index", 0)):
                vec = [float(x) for x in item.get("embedding") or []]
                if len(vec) != self.dimensions:
                    raise EmbeddingError(
                        f"Embedding has {len(vec)} dimensions but EMBEDDING_DIMENSIONS is {self.dimensions}; "
                        "fix the setting (and the index) before indexing"
                    )
                vectors.append(vec)
        return vectors
