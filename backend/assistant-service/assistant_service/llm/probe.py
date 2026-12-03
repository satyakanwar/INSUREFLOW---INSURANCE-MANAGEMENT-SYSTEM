"""Check the Microsoft Foundry settings against the real deployments with one tiny call each. Prints no secrets.

    cd backend\\assistant-service
    ..\\..\\.venv\\Scripts\\python -m assistant_service.llm.probe            # chat model + embeddings (if configured)
    ..\\..\\.venv\\Scripts\\python -m assistant_service.llm.probe --chat     # chat model only

It reads backend/assistant-service/.env like the service does, shows the URL it will call (without the key), the endpoint
type, API style and auth mode, then sends one short request. Use it after creating or changing a deployment.
"""

import argparse
import logging
import sys
import time

from ..config import Settings
from .endpoint import EndpointConfigError
from .factory import build_foundry_chat_model, build_foundry_embedder, resolve_embedding_endpoint


def _chat(s: Settings) -> bool:
    print("\n[chat model]")
    if not s.foundry_configured:
        print("  FOUNDRY_ENDPOINT / FOUNDRY_MODEL_DEPLOYMENT not set - skipped")
        return False
    try:
        model = build_foundry_chat_model(s)
    except EndpointConfigError as exc:
        print(f"  configuration problem: {exc}")
        return False
    ep = model.http.endpoint
    print(f"  url        : {ep.safe_url}")
    print(f"  api-version: {'yes' if 'api-version=' in ep.url else 'not sent'}")
    print(f"  type/style : {ep.kind} / {model.api_style}   auth: {model.http.auth.mode}   model field: {ep.model or '(none)'}")
    started = time.perf_counter()
    result = model.complete("Answer in one short sentence.", [{"role": "user", "content": "Reply with the word OK."}])
    ms = int((time.perf_counter() - started) * 1000)
    if result.failed or result.declined:
        print(f"  FAILED after {ms} ms - see the log line above for the HTTP status and the hint")
        return False
    print(f"  OK in {ms} ms, tokens in/out: {result.input_tokens}/{result.output_tokens}, answer length {len(result.text)} chars")
    return True


def _embeddings(s: Settings) -> bool:
    print("\n[embedding model]")
    if s.resolve_embedding_provider() != "microsoft_foundry":
        print("  FOUNDRY_EMBEDDING_DEPLOYMENT not set (or EMBEDDING_PROVIDER is not microsoft_foundry) - skipped")
        return True
    try:
        ep = resolve_embedding_endpoint(s)
        embedder = build_foundry_embedder(s)
    except EndpointConfigError as exc:
        print(f"  configuration problem: {exc}")
        return False
    print(f"  url        : {ep.safe_url}   type: {ep.kind}   auth: {embedder.http.auth.mode}")
    from ..embeddings import EmbeddingError

    try:
        vec = embedder.embed(["waiting period for pre-existing diseases"])[0]
    except EmbeddingError as exc:
        print(f"  FAILED: {exc}")
        return False
    print(f"  OK: {len(vec)} dimensions (EMBEDDING_DIMENSIONS={s.embedding_dimensions}, model id {s.embedding_model_id!r})")
    return True


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - needs a real deployment
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chat", action="store_true", help="only test the chat model")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="  log: %(message)s")
    s = Settings()
    print(f"LLM_PROVIDER={s.assistant_provider} -> {s.resolve_provider()}")
    print(f"EMBEDDING_PROVIDER={s.embedding_provider} -> {s.resolve_embedding_provider()}")
    ok = _chat(s)
    if not args.chat:
        ok = _embeddings(s) and ok
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
