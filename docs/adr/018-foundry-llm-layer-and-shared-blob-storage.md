# ADR-018: Microsoft Foundry LLM layer (gpt-oss-20b) and shared Azure Blob Storage adapters

Status: Accepted (2026-12-02). Extends ADR-016 and ADR-017; nothing in them is removed.

## Context
The product owner selected OpenAI **gpt-oss-20b on Microsoft Foundry** as the generation model for the knowledge-base
assistant and the help widget, with a separate Foundry embedding deployment (they plan `text-embedding-3-large`).
Foundry exposes a deployed model through different endpoint shapes depending on how it is deployed: the Azure OpenAI
deployment path, the OpenAI v1 path, the Azure AI model inference path (`/models`), or a managed compute / serverless
endpoint (`*.inference.ml.azure.com`, `*.models.ai.azure.com`, vLLM, OpenAI-compatible). Auth is an `api-key` header,
a Bearer key, or Microsoft Entra ID. gpt-oss is a reasoning model; the Responses API is preferred on vLLM endpoints but
Chat Completions also works. The existing adapters use the `AzureOpenAI` SDK, which only fits the first shape.

Separately, document-service had an untested single-container Azure adapter and assistant-service had its own; the
team wants customer, claim and generated policy documents in separate private containers, configurable by environment.

Decisions confirmed with the product owner on 2026-12-02: keep **Azure AI Search** as the vector store (no pgvector);
customer KYC/medical/claim documents are **stored** in Blob Storage but **not indexed** for RAG (customer-specific Q&A
stays a separate isolated workflow); keep the **database work queue** for indexing (ADR-017), not RabbitMQ.

## Decision
- New provider-neutral package `assistant_service/llm/`:
  - `ChatModel.complete(system, messages) -> Completion` and `Embedder.embed(texts)` are the only interfaces the RAG
    pipeline uses. The earlier Azure OpenAI and Claude adapters implement the same interface.
  - `FoundryChatModel` / `FoundryEmbedder` call Foundry over plain HTTPS (httpx). `endpoint.py` turns `FOUNDRY_ENDPOINT`
    (the deployment's Target URI or base URL) into the request URL for each endpoint kind; `FOUNDRY_ENDPOINT_TYPE`,
    `FOUNDRY_API_STYLE`, `FOUNDRY_API_VERSION` and `FOUNDRY_AUTH_TYPE` override detection. Missing pieces (e.g. an
    api-version the endpoint needs) stop start-up with a message naming the setting.
  - Timeouts; retries with exponential backoff and Retry-After only for timeouts, connection errors and HTTP
    408/429/5xx; a rejected optional parameter (reasoning effort, `max_completion_tokens`, temperature) is dropped once and
    remembered. Reasoning output is never read. Logs carry status, error code, latency and token counts only.
  - `LLM_PROVIDER` (alias `ASSISTANT_PROVIDER`) and `EMBEDDING_PROVIDER`; `auto` prefers Foundry when configured.
  - `python -m assistant_service.llm.probe` checks the real deployments with one tiny call each.
- Grounding is tightened: a model answer without a valid `[S#]` citation is replaced by the quoted best excerpt;
  citations carry document version. STAFF documents can be limited to staff roles (BR-KB-13), checked in the database
  on every question. Word `.docx` files are accepted and keep page numbers where Word recorded page breaks.
- `insureflow_common.storage` holds `LocalFileStorage` and `AzureBlobStorage` (private containers, managed identity or a
  connection string for local tests, retries, no public URLs). document-service selects it with `STORAGE_PROVIDER`
  (`STORAGE_BACKEND` still accepted), routes each category to its own container and records the container on each row;
  rows from before keep working (NULL = legacy container / local folder). assistant-service's `blobstore` wraps the same
  adapters (container `AZURE_STORAGE_CONTAINER_RAG`, default `rag-knowledge-base`).

## Consequences
+ Works with whichever endpoint shape the gpt-oss-20b deployment exposes; switching model or provider is configuration.
+ The standard test suite needs no network or credentials (mocked HTTP transports and fake Azure clients).
+ One storage implementation for both services; customer documents are split into private containers by purpose.
- Two code paths remain for Azure OpenAI (old SDK adapter and the Foundry adapter) until the old one is retired.
- Changing to `text-embedding-3-large` (3072 dimensions, or a reduced size) needs a new search index name and a re-index
  (`POST /api/v1/assistant/documents/reindex-all` or `python -m assistant_service.reindex_all`).
- Managed compute deployments are billed per GPU hour while deployed; check pricing in the Foundry portal.
- Live Azure behaviour is verified only by `tests/test_azure_live.py` and the probe, run by the owner with real settings.
