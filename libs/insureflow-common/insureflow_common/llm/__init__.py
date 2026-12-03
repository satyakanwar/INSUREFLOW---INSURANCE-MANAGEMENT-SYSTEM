"""Provider-neutral LLM layer shared by services (ADR-018, ADR-019): `ChatModel`, `Embedder`, Microsoft Foundry adapters.

Services depend only on `ChatModel.complete(system, messages)` and `Embedder.embed(texts)`. `factory.py` builds Foundry
clients from any settings object that has the FOUNDRY_* attributes (see `settings.FoundryChatSettings`).
"""

from .base import ChatModel, Completion, EmbeddingError, LlmError
from .endpoint import EndpointConfigError, ResolvedEndpoint, resolve_endpoint

__all__ = ["ChatModel", "Completion", "EmbeddingError", "EndpointConfigError", "LlmError", "ResolvedEndpoint", "resolve_endpoint"]
