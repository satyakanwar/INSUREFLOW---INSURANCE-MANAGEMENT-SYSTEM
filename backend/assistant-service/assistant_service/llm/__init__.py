"""Provider-neutral LLM layer (ADR-018).

The RAG pipeline (retrieval, authorisation, grounding, citations) depends only on `ChatModel.complete(system, messages)`
and `Embedder.embed(texts)`. Which provider answers is configuration:

- `microsoft_foundry` (default target): any Microsoft Foundry deployment, e.g. OpenAI gpt-oss-20b, reached over plain HTTPS
  (httpx). The endpoint shape (Azure OpenAI deployment path, OpenAI v1 path, Azure AI model inference, or a managed online
  endpoint), API style (Chat Completions or Responses), API version and authentication are all settings; see endpoint.py.
- `azure_openai` and `anthropic`: the earlier SDK adapters (rag.py / generator.py), kept unchanged.
"""

from .base import ChatModel, Completion, LlmError
from .endpoint import EndpointConfigError, ResolvedEndpoint, resolve_endpoint

__all__ = ["ChatModel", "Completion", "EndpointConfigError", "LlmError", "ResolvedEndpoint", "resolve_endpoint"]
